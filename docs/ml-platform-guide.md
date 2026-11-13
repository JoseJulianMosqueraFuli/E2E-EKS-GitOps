# Guía de desarrollo ML

[Índice de documentación](README.md) · [Inicio rápido local](quick-start-guide.md) · [Dependencias e imágenes](../ml-platform/README.md)

Esta guía explica el código de `ml-platform/`, sus contratos y cómo ampliarlo. Para una primera
 ejecucción, sigue el [inicio rápido](quick-start-guide.md): crea datos, entrena, evalúa y predice con
un registro MLflow local. Todos los comandos de esta guía parten de `ml-platform/`.

El flujo de entrenamiento validado en kind usa `src.cli step`. El despliegue completo en AWS y
la verificación E2E del serving conservan pendientes en el [backlog](project/backlog.md), en particular #52.
La presencia de una clase o un manifiesto no significa que su integración esté validada en EKS.

## Contenido

- [Arquitectura del código](#arquitectura-del-código)
- [Modelos disponibles](#modelos-disponibles)
- [Entrenamiento y promoción](#entrenamiento-y-promoción)
- [Inferencia](#inferencia)
- [Validación de datos](#validación-de-datos)
- [Transformación y selección de variables](#transformación-y-selección-de-variables)
- [Configuración](#configuración)
- [CLI y pruebas](#pruebas)
- [Integración con la plataforma](#integración-con-la-plataforma)

## Arquitectura del código

| Ruta | Responsabilidad |
|---|---|
| [`src/cli.py`](../ml-platform/src/cli.py) | Comandos Click y subcomandos `step`; interpreta argumentos y llama al código Python. |
| [`src/models/`](../ml-platform/src/models/) | Interfaz base, clasificadores, regresores y métricas. |
| [`src/data/`](../ml-platform/src/data/) | Carga de archivos, Great Expectations y transformaciones de variables. |
| [`src/pipelines/steps.py`](../ml-platform/src/pipelines/steps.py) | División, entrenamiento, evaluación y registro usados por Argo. |
| [`src/pipelines/validation.py`](../ml-platform/src/pipelines/validation.py) | Validación de datos y comprobación de predicciones del servicio. |
| [`src/pipelines/serving.py`](../ml-platform/src/pipelines/serving.py) | Resolución del alias y servidor HTTP de inferencia. |
| [`src/pipelines/training_pipeline.py`](../ml-platform/src/pipelines/training_pipeline.py) | API de entrenamiento en un proceso, con artefactos locales separados. |
| [`src/pipelines/inference_pipeline.py`](../ml-platform/src/pipelines/inference_pipeline.py) | API de inferencia individual y por lotes para esos artefactos. |
| [`src/features/`](../ml-platform/src/features/) y [`feature_repo/`](../ml-platform/feature_repo/) | Integración con Feast y configuración del repositorio de features. |
| [`src/monitoring/`](../ml-platform/src/monitoring/) | Detección de drift y servicio de monitoreo. |
| [`src/utils/`](../ml-platform/src/utils/) | Configuración y logs. |
| [`tests/`](../ml-platform/tests/) | Pruebas de modelos, datos, pipelines, serving y features. |

El paquete Python se llama `src`: los imports son `from src...`. Poetry instala las dependencias
sin instalar el proyecto como paquete (`package-mode = false`); usa
`poetry run python -m src.cli`, desde `ml-platform/`.

## Modelos disponibles

| Tarea | Algoritmos incluidos | Métrica del gate de `step evaluate` |
|---|---|---|
| Clasificación | `random_forest`, `logistic_regression` | `f1_score` ponderado |
| Regresión | `random_forest`, `linear_regression`, `ridge`, `lasso` | `r2` |

Las clases también contemplan `xgboost` si está instalado. XGBoost no forma parte de las dependencias
core ni de los extras declarados: no asumas que está disponible en la imagen del pipeline.

`ClassificationModel` ofrece `predict_with_confidence` y `get_feature_importance` cuando el estimador
lo permite. `RegressionModel` ofrece `cross_validate`, `predict_with_intervals` y métricas de error.
Los intervalos dependen del algoritmo; no sustituyen una evaluación de calibración.
Consulta las implementaciones y [tests de modelos](../ml-platform/tests/test_models.py) antes de
incorporarlos a una aplicación.

Para adaptar el inicio rápido a regresión, genera datos con `--task-type regression` y pasa esa
misma opción a `step split`, `step train` y `step evaluate`. Usa otro `--model-name` y selecciona
un `--min-score` apropiado para R². `step register` no recibe el tipo de tarea.

## Entrenamiento y promoción

Argo ejecuta un paso por contenedor usando la imagen `mlops-platform`. La secuencia principal es:

1. `validate-data` comprueba el dataset y escribe la copia validada.
2. `split` reserva train/test antes de ajustar el preprocesamiento.
3. `train` ajusta un pipeline único de scikit-learn y lo registra como artefacto de un run MLflow.
4. `evaluate` calcula métricas en test y las compara con los umbrales y con el alias `@champion`, si existe.
5. `register` crea una versión y cambia `@champion` cuando el workflow permite continuar.
6. La plantilla de despliegue solicita el rollout, verifica versión y predicciones, y restaura el alias anterior si falla.

El [catálogo de pasos](../ml-platform/README.md#pipeline-steps-srccli-step) detalla los archivos de salida.
El [inicio rápido](quick-start-guide.md) contiene una secuencia local completa con SQLite, directorios
explícitos y una comprobación de aprobación antes de registrar.

### Contratos que debes conservar

- Los datasets usan CSV o Parquet, con rutas locales o URIs `s3://`.
- `--target` identifica la etiqueta; su valor por defecto es `target`.
- `train` guarda preprocesamiento y modelo juntos, con firma y ejemplo de entrada. La inferencia recibe las columnas originales.
- `--params` es un objeto JSON de hiperparámetros, por ejemplo `'{"n_estimators": 100, "random_state": 42}'`.
- `--outputs-dir` contiene los parámetros intercambiados por Argo. En local elige una carpeta por ejecución.
- `--min-score` limita la métrica del candidato; `--min-improvement` compara candidato y champion sobre el mismo test.

`evaluate` puede finalizar sin error y escribir `false` en `model-approved.txt`. `register` no lee ese
archivo ni repite la evaluación. El consumidor debe aplicar el gate: lo hace la condición de Argo y
el bloque condicional del inicio rápido. No ejecutes el registro incondicionalmente después de evaluar.

### API de entrenamiento en un proceso

`TrainingPipeline` conserva una API distinta para experimentación y compatibilidad. Valida datos,
divide train/validación/test, ajusta las transformaciones sobre train y guarda un modelo y un
preprocesador separados. Esta API no realiza por sí sola la promoción de `@champion`.

Su configuración es un diccionario anidado. `TrainingPipeline(config_path=...)` carga un YAML
completo; no mezcla un archivo parcial con los valores por defecto. Cambiar `pipeline.config`
después de construirlo tampoco reconfigura el experimento MLflow que ya se inicializó.
Para trabajo nuevo usa los pasos del pipeline y su contrato explícito de entradas y salidas.

El comando de compatibilidad `src.cli train` todavía asigna `config.__dict__` a esta API, aunque
sus campos internos son dataclasses y el pipeline espera diccionarios. Puede fallar al acceder a
ellos; la ruta documentada para entrenar es `src.cli step train`. La diferencia está en
[`train_cmd`](../ml-platform/src/cli.py) y [`ConfigManager`](../ml-platform/src/utils/config_manager.py).

## Inferencia

### Modelos registrados por los pasos

Carga el modelo por su URI exacta o por el alias del registro. El ejemplo del inicio rápido utiliza:

```python
import mlflow.pyfunc

model = mlflow.pyfunc.load_model("models:/quickstart-classifier@champion")
```

Después llama a `model.predict(features)` con un DataFrame que tenga las columnas y tipos originales,
sin la columna objetivo. El preprocesamiento ya forma parte del modelo. El inicio rápido crea el
DataFrame y guarda las predicciones; para lotes grandes, divide la entrada según la memoria disponible.

`step serve` resuelve `@champion` al arrancar y sirve esa versión mediante `GET /ping` y
`POST /invocations`. Las respuestas incluyen `X-Model-Name` y `X-Model-Version`. Cambiar el alias
no recarga un proceso que ya está en ejecución: la plantilla de despliegue provoca su rollout.
Consulta la [guía de KServe](../k8s/mlops-stack/kserve/README.md) para el contrato HTTP y los manifiestos.

### Artefactos locales de TrainingPipeline

`InferencePipeline` admite `model_path` y `feature_pipeline_path` para los archivos generados por
`TrainingPipeline`. Usa el mismo `run_id` en ambas rutas, tomado del resultado de entrenamiento:
`artifacts/model_<run_id>.joblib` y `artifacts/feature_pipeline_<run_id>.joblib`.
No uses comodines que puedan mezclar ejecuciones.

Esta API ofrece `predict`, `predict_batch`, `health_check` y `get_inference_stats`.
La CLI equivalente acepta `inference --batch` y `--batch-size`; no existe `--batch-inference`.
Para modelos completos creados por `step train`, usa la carga MLflow mostrada arriba y el serving
canónico: la API de artefactos separados tiene otro contrato de preprocesamiento.

## Validación de datos

Hay dos mecanismos diferentes:

| Mecanismo | Dependencias | Comportamiento |
|---|---|---|
| `step validate-data` | Core | Comprueba filas, features y target, nulos, duplicados e infinitos; falla si no se cumple la política. |
| `DataValidator` / `src.cli validate` | Extra `validation` o `dev` | Crea y evalúa suites de Great Expectations y genera resultados de validación. |

El paso del pipeline acepta `--suite default` o `--suite production`. Las tolerancias máximas para
nulos por columna y filas duplicadas son 5 % y 1 %, respectivamente; el target no puede contener
nulos. El resultado validado se escribe bajo un prefijo con su checksum SHA-256.

Para probarlo con los datos de la guía rápida, desde la misma terminal:

```bash
poetry run python -m src.cli step validate-data \
  --input "$MLOPS_DEMO_DIR/sample.csv" \
  --output-prefix "$MLOPS_DEMO_DIR/validated" \
  --outputs-dir "$MLOPS_DEMO_DIR/outputs"
```

Para experimentar con Great Expectations:

```bash
poetry run python -m src.cli validate "$MLOPS_DEMO_DIR/sample.csv" \
  --create-suite --suite-name quickstart-quality
```

`DataValidator.create_expectation_suite` deriva expectativas sobre filas, columnas, nulos,
rangos numéricos y longitudes de texto. Para validar datos nuevos, crea la suite con datos de
referencia y reutilízala; generar una suite sobre cada lote cambia el criterio de comparación.
`src.cli validate` imprime el resultado, pero no convierte un `success: false` en un código de error.
Para automatizaciones que deban bloquear el pipeline, usa `step validate-data` o comprueba `success`
explícitamente desde Python.

## Transformación y selección de variables

[`FeatureEngineer`](../ml-platform/src/data/feature_engineering.py) construye un `ColumnTransformer`:

| Tipo | Opciones |
|---|---|
| Numérico | `standard`, `minmax`, `robust` |
| Categórico | `onehot`, `ordinal`; `label` es un alias basado en `OrdinalEncoder` |
| Selección | `k_best`, `percentile`, `mutual_info`, `rfe`, `rfecv` |

Para trabajar directamente con esta API, prepara `X_train`, `X_test` y `y_train` a partir de una
división previa. Los DataFrames del siguiente ejemplo deben tener las columnas `age`, `income` y `region`:

```python
from src.data.feature_engineering import FeatureEngineer

features = FeatureEngineer()
features.create_preprocessor(
    numeric_features=["age", "income"],
    categorical_features=["region"],
    numeric_strategy="standard",
    categorical_strategy="onehot",
)
train_transformed = features.fit_transform(X_train)
test_transformed = features.transform(X_test)
train_selected = features.select_features(
    train_transformed, y_train, method="k_best", k=2, task_type="classification"
)
test_selected = features.feature_selector.transform(test_transformed)
print(features.get_selected_feature_names())
```

Ajusta el transformador y el selector únicamente con train. Reutiliza los objetos ajustados en
validación, test e inferencia. El pipeline de `step train` integra el preprocesamiento básico;
no expone todas las opciones de esta API como argumentos CLI.

## Configuración

### Pasos del pipeline

Los subcomandos `step` reciben parámetros por CLI y usan variables de entorno para MLflow y AWS.
No cargan `config/config.yaml` ni los overrides de `ConfigManager`.

| Variable | Uso |
|---|---|
| `MLFLOW_TRACKING_URI` | URL raíz del servidor o URI SQLite local, sin sufijo `/api/2.0`. |
| `MLFLOW_REGISTRY_URI` | Registro a consultar; en el inicio rápido coincide con el tracking. |
| `AWS_REGION` | Región de las operaciones AWS; se configura fuera de Git. |
| `AWS_ENDPOINT_URL` | Endpoint alternativo del cliente S3 en las pruebas con gateway. |
| `MLFLOW_S3_ENDPOINT_URL` | Endpoint S3 usado para los artefactos MLflow. |
| `GIT_COMMIT`, `IMAGE_REF` | Metadatos que `step train` registra para rastrear código e imagen. |

Para EKS, los roles y nombres de recursos se resuelven mediante
[`gitops/platform/`](../gitops/platform/README.md). Los defaults de las WorkflowTemplates para la URL de
MLflow tienen un pendiente de nombres de Service (#97); consulta el valor del entorno en el
[contrato de runtime](architecture/platform-runtime-config.md).

### ConfigManager y la API de compatibilidad

`ConfigManager(config_dir="config", environment="dev")` busca `config.yaml`, después
`config.dev.yaml`, y finalmente incorpora variables de entorno y secretos locales. Si no hay
archivos, usa sus dataclasses por defecto. Estas rutas son convenciones del cargador, no un conjunto
de configuraciones listo para desplegar que venga incluido en el repositorio.

```python
from dataclasses import asdict

from src.utils.config_manager import ConfigManager

manager = ConfigManager(environment="dev")
config = manager.load_config()
print(manager.validate_config(config))
print(manager.get_config_summary(config))
config_dict = asdict(config)
```

`asdict` convierte recursivamente las dataclasses; `config.__dict__` no lo hace. Aun así, no intercambies
las configuraciones sin adaptar sus esquemas: `ConfigManager` usa campos planos como
`preprocessing.feature_selection_enabled`, mientras que `TrainingPipeline` espera el bloque anidado
`preprocessing.feature_selection`. Los pasos `step` evitan esta dependencia entre APIs.

No guardes credenciales en YAML versionado. Las configuraciones locales con secretos deben permanecer
fuera de Git; para el clúster usa las referencias de Secrets Manager y External Secrets del entorno.

## Pruebas

Consulta las opciones de la CLI instalada y ejecuta solo las pruebas del área que cambias:

```bash
poetry run python -m src.cli --help
poetry run python -m src.cli step --help
poetry run python -m src.cli step train --help
poetry run pytest tests/test_steps.py tests/test_serving.py -v
```

Para cambios en transformaciones o algoritmos:

```bash
poetry run pytest tests/test_data.py tests/test_models.py -v
```

Para comprobar el proyecto completo o generar cobertura:

```bash
poetry run pytest tests/ -v
poetry run pytest tests/ --cov=src --cov-report=html
```

Instala previamente `poetry install -E dev`. Las pruebas locales de componentes no requieren una
cuenta AWS ni un clúster. La integración de entrenamiento, backup, Chaos y serving se ejecuta en
[GitHub Actions con kind](../.github/workflows/e2e-kind.yml). El estado de sus ejecuciones se mantiene
en el [backlog](project/backlog.md), no se deduce de que los tests unitarios pasen.

## Integración con la plataforma

| Componente | Contrato |
|---|---|
| Argo Workflows | Ejecuta los pasos y condiciona la promoción a la evaluación. |
| MLflow | Conserva runs, métricas, artefactos y versiones; `@champion` identifica el modelo promovido. |
| KServe | Ejecuta `step serve` con la misma imagen `mlops-platform` utilizada para entrenar. |
| Evidently | Calcula drift según la configuración del servicio de monitoreo. |
| Prometheus y Grafana | Recogen métricas y presentan paneles; no sustituyen la evaluación del modelo. |
| Feast | Proporciona features; el repositorio local y el backend productivo tienen alcances distintos (#34). |

Sigue las guías de [Argo Workflows](../k8s/mlops-stack/argo-workflows/README.md),
[KServe](../k8s/mlops-stack/kserve/README.md) y [monitoreo](model-monitoring-guide.md) para ampliar cada
integración. La preparación de infraestructura y sus bloqueos se documentan en la
[guía de la plataforma](platform-guide.es.md) y en el [backlog](project/backlog.md).
