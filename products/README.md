# Mantenimiento de una bomba hidráulica

El primer producto de la [fábrica](../docs/software-factory.md) responde a una pregunta
concreta. ¿El último ciclo de carga de 60 segundos muestra indicios de fuga interna en
la bomba? Una señal positiva abre una revisión de mantenimiento. La persona responsable
contrasta la evidencia con el historial del activo antes de comunicar un diagnóstico.

El modelo clasifica el ciclo terminado. Queda por medir cuánto aviso daría antes de una
parada, si reduciría pérdidas de producción y si funciona con equipos de fabricación de chips.
Los [datos y su preparación](pump-leak/DATA.md) proceden de un banco hidráulico experimental.

## Ensayo completo sin infraestructura

Desde la raíz, usa Python 3.11–3.14 y las dependencias de [ML](../ml-platform/README.md).
Si ya tienes el entorno, puedes omitir la instalación.

```bash
(cd ml-platform && poetry install -E dev)
make demo-factory
```

Si usas un entorno existente sin Poetry, exporta `ML_PYTHON` con la ruta absoluta a su
ejecutable de Python antes de usar Make en cada terminal.

El ensayo entrena y evalúa el producto, registra el campeón en un MLflow temporal y
levanta el predictor en un puerto libre de `127.0.0.1`. Envía dos ciclos históricos por
HTTP. Comprueba el nombre, la versión y las dos señales, primero 0 y luego 1. El
observador prepara un borrador para revisión humana sin llamar a un proveedor de IA
ni enviar mensajes. El proceso cierra el servidor y elimina el registro temporal.

Abre `ml-platform/.cache/products/demo-factory.json` para consultar la última prueba
correcta. Incluye las métricas, la huella del dataset, las dos lecturas y los informes.
Cada lectura está marcada como simulación. La hora indica cuándo se reprodujo el ciclo.
El estado de KServe queda sin comprobar en el ensayo local.

## Mantener el modelo disponible para otras consultas

```bash
make run-model NAME=pump-leak
make observe
make serve-model NAME=pump-leak
```

El entrenamiento persistente usa SQLite y artefactos bajo
`ml-platform/.cache/products/`. El servidor local carga
`pump-leak@champion` al arrancar. Reinícialo si cambia el alias.

En una segunda terminal, desde la raíz, comprueba los dos casos reservados y el informe.

```bash
curl -i --fail http://127.0.0.1:8080/invocations \
  -H 'Content-Type: application/json' \
  --data "{\"dataframe_records\": $(cat products/pump-leak/requests.json)}"
make inspect-demo
```

La respuesta esperada es `{"predictions": [0, 1]}`, con `X-Model-Name: pump-leak` y la
versión en `X-Model-Version`. El primer ciclo corresponde a una bomba sin fuga y el
segundo a una con fuga. La salida binaria agrupa las fugas débiles y graves.
`make inspect-demo` consulta el segundo ciclo y registra que se trata de una simulación.
Detén el servidor con Ctrl+C al terminar. El informe se puede reconstruir sin red.

```bash
python3 -m scripts.factory.observe --reading ml-platform/.cache/products/demo.json
```

## Qué se valida antes de publicar una versión local

La [especificación](pump-leak/model.yaml) selecciona la regresión logística y las cinco
medias del ciclo, caudal, presión, potencia, temperatura y vibración. La preparación
rechaza columnas omitidas o inesperadas. El entrenamiento ajusta la normalización
solo con los primeros 1.762 ciclos. Se evalúan los 441 posteriores, sin barajarlos.

| Indicador | Umbral | Resultado de referencia |
|---|---:|---:|
| F1 ponderado | ≥ 0,90 | 1,00 |
| Sensibilidad para fugas | ≥ 0,90 | 245 de 245 detectadas |
| Precisión para fugas | ≥ 0,90 | 245 de 245 avisos correctos |

La clase mayoritaria obtuvo un F1 ponderado de 0,2735. El candidato debe superar esa
referencia, cumplir los tres umbrales, igualar o superar al campeón en F1 y procesar
dos solicitudes independientes antes de mover el alias. Las cargas repetidas y las
fugas inducidas facilitan la separación. Para validar en planta se necesitan ciclos de
otros equipos, fechas de intervención y alarmas contrastadas con mantenimiento.

`make test-products` comprueba la API y la versión servida en un registro temporal.
La [prueba de rechazo](tests/test_pump_leak.py) exige una mejora de 0,01 al repetir
el entrenamiento. El nuevo candidato falla y el campeón anterior permanece registrado.

## Inspeccionar una lectura

Para un piloto autorizado, prepara un JSON con **un objeto** con las cinco medias
en las [unidades especificadas](pump-leak/DATA.md). Usa el identificador interno del activo
y la hora real del fin del ciclo con zona horaria. Conserva los archivos fuera de Git.

```bash
(cd ml-platform && poetry run python -m src.cli step inspect-pump \
  --asset "$ASSET_ID" --observed-at "$CYCLE_END" --input "$CYCLE_JSON" \
  --output .cache/products/inspection.json) &&
python3 -m scripts.factory.observe --reading ml-platform/.cache/products/inspection.json
```

Comprueba la fecha del informe. Un fallo de conexión, un nombre de modelo inesperado o
una lectura incompleta interrumpen el comando. El resultado anterior puede seguir en
disco. La decisión de intervenir y el envío de cualquier mensaje requieren revisión humana.
