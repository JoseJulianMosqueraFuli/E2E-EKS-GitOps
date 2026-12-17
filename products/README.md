# Primer modelo declarativo de abandono de clientes

`churn` usa regresión logística para predecir si un cliente sigue con el servicio (`0`) o lo
abandona (`1`). El ejemplo sirve para comprobar el recorrido desde el entrenamiento hasta
una petición HTTP. Los resultados con datos sintéticos no estiman el rendimiento en clientes reales.

## Entrenar y servir en local

Desde la raíz del repositorio, prepara el entorno de [ML](../ml-platform/README.md) con
Poetry y Python 3.11–3.14. Si ya tienes las dependencias, omite el primer comando.

```bash
(cd ml-platform && poetry install -E dev)
make run-model NAME=churn
make serve-model NAME=churn
```

Si usas un entorno ya instalado sin Poetry, pasa `ML_PYTHON=/ruta/absoluta/al/entorno/bin/python`
a cada comando de Make. El entrenamiento muestra la versión de `churn@champion`, el identificador
de ejecución, el F1 ponderado y las predicciones de ejemplo. MLflow guarda el registro en
`ml-platform/.cache/products/mlflow.db` y los artefactos en `ml-platform/.cache/products/artifacts/`.

Con el servidor en marcha, abre otra terminal en la raíz y envía los dos ejemplos de
[requests.json](churn/requests.json).

```bash
curl -i --fail http://127.0.0.1:8080/invocations \
  -H 'Content-Type: application/json' \
  --data "{\"dataframe_records\": $(cat products/churn/requests.json)}"
```

Comprueba que la respuesta contiene `{"predictions": [0, 1]}`, la cabecera `X-Model-Name`
con el valor `churn` y la versión registrada en `X-Model-Version`. El servidor resuelve
`@champion` al arrancar. Usa Ctrl+C para detenerlo y reinícialo si cambias la versión.

## Qué valida la especificación

[model.yaml](churn/model.yaml) define los archivos, columnas, algoritmo, hiperparámetros y
umbrales. El nombre debe coincidir con el directorio del producto. Los archivos de datos
y ejemplos deben estar dentro de ese directorio.

| Entrada | Interpretación |
|---|---|
| `tenure_months` | Meses desde el alta |
| `monthly_charges` | Cargo mensual |
| `support_tickets_90d` | Incidencias de soporte en los últimos 90 días |
| `contract` | Tipo de contrato, `monthly` o `annual` |

El [CSV sintético](churn/customers.csv) contiene estas cuatro columnas y la etiqueta
`churned`. De sus 400 registros, 208 corresponden a permanencias y 192 a bajas. El proceso
separa 320 filas de entrenamiento y 80 de prueba con estratificación y semilla 42.
Las solicitudes de ejemplo contienen las cuatro entradas sin la etiqueta.

La evaluación exige un F1 ponderado de al menos 0,85, superior al de predecir siempre la
clase mayoritaria. Si existe un campeón, también se evalúa sobre las mismas 80 filas.
Con `min_improvement: 0.0` se acepta un empate con el campeón. La ejecución de referencia
obtuvo un F1 de 0,9499. Antes de registrar otra versión, el candidato debe devolver una
predicción por cada solicitud de ejemplo.

## Probar el rechazo

Ejecuta `make test-products` para verificar el producto en un registro temporal. La
[prueba](tests/test_churn.py) consulta el endpoint, comprueba el rechazo de una solicitud
sin `contract` y eleva el umbral a 1,0 en una copia de la especificación. El segundo
entrenamiento debe fallar y conservar la versión original de `@champion`.

La prueba local deja intactos AWS y los despliegues de Kubernetes. La verificación de
KServe en kind se sigue por separado en el [backlog, tarea 52](../docs/project/backlog.md).
