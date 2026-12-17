# Detección de fuga interna en una bomba hidráulica

El modelo estima si hubo fuga interna en la bomba durante un ciclo de carga de 60 segundos.
Necesita las lecturas del ciclo completo. Con ellas se puede diagnosticar el ciclo recién
terminado. Estimar cuándo aparecerá una avería futura requiere otra evaluación.

## Fuente y atribución

Nikolai Helwig, Eliseo Pignanelli y Andreas Schütze (2015),
[Condition monitoring of hydraulic systems](https://archive.ics.uci.edu/dataset/447/condition+monitoring+of+hydraulic+systems),
UCI Machine Learning Repository, [DOI 10.24432/C5CW21](https://doi.org/10.24432/C5CW21).
El equipo de ZeMA registró 2.205 ciclos en un banco de pruebas hidráulico y varió las
condiciones de la bomba, el enfriador, la válvula y el acumulador.
El [artículo del experimento](https://doi.org/10.1109/I2MTC.2015.7151267) describe el sistema.

Los datos originales y las adaptaciones [cycles.csv](cycles.csv) y
[requests.json](requests.json) se distribuyen bajo [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
Las transformaciones consisten en promediar las lecturas, agrupar dos grados de fuga
y reservar dos ciclos para probar el servicio.

## Variables y separación de los datos

Cada fila contiene la media aritmética de las lecturas de cinco sensores físicos en el mismo
ciclo, redondeada a seis decimales. La fila de cada archivo corresponde al mismo ciclo en
`profile.txt`. Se conserva el orden original.

| Campo | Sensor | Magnitud y unidad | Lecturas por ciclo |
|---|---|---|---:|
| `flow_mean_l_min` | FS1 | Caudal en L/min | 600 |
| `pressure_mean_bar` | PS1 | Presión en bar | 6.000 |
| `motor_power_mean_w` | EPS1 | Potencia del motor en W | 6.000 |
| `temperature_mean_c` | TS1 | Temperatura en °C | 60 |
| `vibration_mean_mm_s` | VS1 | Vibración en mm/s | 60 |

La tercera columna de `profile.txt` determina la etiqueta `pump_leak`. El valor original
`0` se conserva como ausencia de fuga. Los valores `1` (fuga débil) y `2` (fuga grave)
se agrupan en la clase positiva `1`. Ninguna etiqueta, número de ciclo o medida virtual
de eficiencia se utiliza como entrada.

Los números de ciclo empiezan en 1. Las solicitudes de ejemplo proceden de los ciclos
2.181 (sin fuga) y 2.094 (fuga grave), en ese orden y sin la etiqueta. Ambos quedan fuera
del entrenamiento y de la evaluación.

| Conjunto | Ciclos originales | Sin fuga | Con fuga | Total |
|---|---|---:|---:|---:|
| Entrenamiento | 1 a 1.762 | 1.024 | 738 | 1.762 |
| Prueba | 1.763 a 2.205, salvo los dos ejemplos | 196 | 245 | 441 |

La separación cronológica mantiene las observaciones posteriores fuera del ajuste del
escalador y del modelo. Todos los ciclos proceden del mismo banco, con cargas repetidas
y condiciones de fallo controladas. Los ciclos contiguos pueden parecerse entre sí.
El rendimiento en una bomba de planta requiere una evaluación propia con sus sensores,
su régimen de carga y sus registros de mantenimiento.

## Reproducir los archivos

Descarga el ZIP desde la [ficha de UCI](https://archive.ics.uci.edu/dataset/447/condition+monitoring+of+hydraulic+systems)
y guárdalo como `/tmp/hydraulic-447.zip`. Desde la raíz del repositorio, con Python 3.11 o
posterior, ejecuta los siguientes comandos para comprobar la reproducción sin reemplazar
los archivos versionados.

```bash
out="$(mktemp -d)"
python3 products/pump-leak/prepare.py /tmp/hydraulic-447.zip --output-dir "$out"
cmp products/pump-leak/cycles.csv "$out/cycles.csv"
cmp products/pump-leak/requests.json "$out/requests.json"
```

[prepare.py](prepare.py) compara el SHA-256 del ZIP con el valor versionado en
[source.sha256](source.sha256). Si difieren, se detiene antes de leer los sensores o escribir
los archivos. Ante una nueva versión del conjunto de datos, revisa su procedencia y sus
cambios antes de actualizar la huella y regenerar el producto.

El script solo usa la biblioteca estándar de Python. Al omitir `--output-dir`, regenera
los dos archivos en `products/pump-leak/`.
