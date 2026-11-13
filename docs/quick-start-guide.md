# Inicio rápido: entrenar y predecir en local

[Índice de documentación](README.md) · [Guía ML](ml-platform-guide.md) · [Instalación y dependencias](../ml-platform/README.md)

Esta guía ejecuta los mismos pasos de entrenamiento que usa Argo Workflows, con datos sintéticos,
MLflow en SQLite y artefactos locales. Al terminar tendrás un modelo evaluado, registrado como
`quickstart-classifier@champion` y un CSV de predicciones. No requiere AWS, Docker ni Kubernetes.

Para validar la plataforma en un clúster temporal, usa el workflow
[E2E (kind)](../.github/workflows/e2e-kind.yml) en GitHub Actions. El despliegue en EKS tiene
[pendientes de arranque](project/backlog.md) y se prepara por separado.

## 1. Preparar Python

Necesitas Git, Poetry y Python 3.11–3.14; el proyecto usa Python 3.14 en sus imágenes y en CI.
Python 3.15 queda fuera del rango de [pyproject.toml](../ml-platform/pyproject.toml).
Los comandos siguientes usan Bash o Zsh y deben ejecutarse en la misma terminal.

```bash
git clone https://github.com/JoseJulianMosqueraFuli/E2E-EKS-GitOps.git
cd E2E-EKS-GitOps/ml-platform
poetry env use python3.14
poetry install -E dev
poetry run python -m src.cli step --help
```

Si ya clonaste el repositorio, entra directamente en `ml-platform/`. Puedes seleccionar otro
intérprete del rango compatible. `-E dev` instala los extras y las herramientas para ejecutar las
pruebas; la secuencia `step split/train/evaluate/register` solo necesita las dependencias core.

## 2. Aislar datos, registro y artefactos

Crea una carpeta temporal nueva para cada ejecución. Estas variables mantienen el tracking y el
registro en la base local, incluso si antes usabas un servidor MLflow remoto. Conserva el valor de
`MLOPS_DEMO_DIR` si quieres consultar los resultados en otra terminal.

```bash
export MLOPS_DEMO_DIR="$(mktemp -d "${TMPDIR:-/tmp}/mlops-demo.XXXXXX")"
export MLFLOW_TRACKING_URI="sqlite:///$MLOPS_DEMO_DIR/mlflow.db"
export MLFLOW_REGISTRY_URI="$MLFLOW_TRACKING_URI"
export AWS_EC2_METADATA_DISABLED=true
poetry run python - <<'PY'
import os
from pathlib import Path

import mlflow

artifacts = Path(os.environ["MLOPS_DEMO_DIR"]).resolve() / "artifacts"
artifacts.mkdir()
mlflow.create_experiment("quickstart", artifact_location=artifacts.as_uri())
print(f"Resultados en: {artifacts.parent}")
PY
```

`AWS_EC2_METADATA_DISABLED` evita que la carga local busque credenciales de una instancia EC2.
La carpeta temporal contiene la base, los datos y los modelos; el sistema puede eliminarla, así que
copia los resultados que quieras conservar a un lugar persistente.

## 3. Crear datos y entrenar

```bash
poetry run python -m src.cli create-sample "$MLOPS_DEMO_DIR/sample.csv" \
  --n-samples 1000 --n-features 10 --task-type classification

poetry run python -m src.cli step split \
  --input "$MLOPS_DEMO_DIR/sample.csv" \
  --output "$MLOPS_DEMO_DIR/split" \
  --outputs-dir "$MLOPS_DEMO_DIR/outputs"

poetry run python -m src.cli step train \
  --features "$MLOPS_DEMO_DIR/split/train.parquet" \
  --model-name quickstart-classifier \
  --experiment-name quickstart \
  --params '{"n_estimators": 50, "max_depth": 8, "random_state": 42}' \
  --outputs-dir "$MLOPS_DEMO_DIR/outputs"
```

`split` reserva el conjunto de prueba antes de ajustar las transformaciones. `train` guarda el
preprocesamiento y el estimador como un único pipeline de scikit-learn, junto con su firma de entrada.
Su URI exacta queda en `outputs/model-uri.txt`; no necesitas buscar modelos con comodines.

## 4. Evaluar y registrar solo si aprueba

```bash
poetry run python -m src.cli step evaluate \
  --model-uri "$(cat "$MLOPS_DEMO_DIR/outputs/model-uri.txt")" \
  --test-data "$MLOPS_DEMO_DIR/split/test.parquet" \
  --model-name quickstart-classifier \
  --min-score 0.0 \
  --outputs-dir "$MLOPS_DEMO_DIR/outputs"

cat "$MLOPS_DEMO_DIR/outputs/evaluation-metrics.json"

if [ "$(cat "$MLOPS_DEMO_DIR/outputs/model-approved.txt")" = "true" ]; then
  poetry run python -m src.cli step register \
    --model-uri "$(cat "$MLOPS_DEMO_DIR/outputs/model-uri.txt")" \
    --model-name quickstart-classifier \
    --outputs-dir "$MLOPS_DEMO_DIR/outputs"
else
  printf '%s\n' 'Modelo rechazado: revisa evaluation-metrics.json antes de continuar.'
fi
```

`create-sample` genera etiquetas aleatorias, así que este ejemplo comprueba el flujo y usa un umbral
`0.0`; no demuestra calidad predictiva. La métrica principal de clasificación es `f1_score` ponderado.
Para un problema real, usa datos representativos y define un umbral de aceptación adecuado.
`evaluate` escribe la decisión y puede terminar correctamente aunque rechace el modelo.
`register` no comprueba esa decisión: por eso el bloque anterior condiciona explícitamente el registro.
No continúes con la inferencia si no se creó `outputs/model-version.txt`.

## 5. Predecir con el modelo registrado

```bash
poetry run python - <<'PY'
import os
from pathlib import Path

import mlflow.pyfunc
import pandas as pd

work = Path(os.environ["MLOPS_DEMO_DIR"])
model = mlflow.pyfunc.load_model("models:/quickstart-classifier@champion")
features = pd.read_parquet(work / "split/test.parquet").drop(columns=["target"]).head(10)
result = pd.DataFrame({"prediction": model.predict(features)})
result.to_csv(work / "predictions.csv", index=False)
print(result)
print(f"Predicciones guardadas en: {work / 'predictions.csv'}")
PY
```

La entrada conserva los nombres y tipos de las columnas de entrenamiento y excluye `target`.
El modelo registrado ya contiene el preprocesamiento: no debes transformarla una segunda vez.

## 6. Comprobar el resultado

| Resultado | Ubicación dentro de `MLOPS_DEMO_DIR` |
|---|---|
| Tracking y registro MLflow | `mlflow.db` |
| Modelo y artefactos del experimento | `artifacts/` |
| Datos de entrenamiento y prueba | `split/train.parquet`, `split/test.parquet` |
| URI y run usados en el entrenamiento | `outputs/model-uri.txt`, `outputs/run-id.txt` |
| Decisión y métricas de evaluación | `outputs/model-approved.txt`, `outputs/evaluation-metrics.json` |
| Versión registrada y versión anterior | `outputs/model-version.txt`, `outputs/previous-version.txt` |
| Diez predicciones de ejemplo | `predictions.csv` |

La versión anterior queda vacía en el primer registro. Para inspeccionar el experimento en el
navegador, ejecuta desde la misma terminal:

```bash
poetry run mlflow ui --backend-store-uri "$MLFLOW_TRACKING_URI" --host 127.0.0.1 --port 5000
```

Abre `http://127.0.0.1:5000` y busca `quickstart`. Detén la interfaz con `Ctrl+C`.

## Resolver problemas frecuentes

| Síntoma | Comprobación |
|---|---|
| Poetry rechaza la versión de Python | Selecciona un intérprete 3.11–3.14 con `poetry env use`. |
| `No module named src` | Ejecuta los comandos desde `ml-platform/`, con `poetry run`. Los imports son `from src...`. |
| MLflow intenta conectarse a otro servidor | Revisa `MLFLOW_TRACKING_URI` y `MLFLOW_REGISTRY_URI` de esta terminal. |
| Falta `model-uri.txt` | Revisa el error de entrenamiento: el archivo se escribe después de guardar el modelo. |
| No existe el alias `champion` | Comprueba `model-approved.txt` y que el registro haya terminado sin errores. |
| El registro aprueba una ejecución y rechaza otra | Compara las métricas y el modelo previo en `evaluation-metrics.json`; una carpeta nueva empieza con un registro vacío. |

## Continuar

- [Guía ML](ml-platform-guide.md): algoritmos, validación, transformaciones, configuración e inferencia.
- [Catálogo de pasos](../ml-platform/README.md#pipeline-steps-srccli-step): entradas y salidas usadas por Argo.
- [Pruebas ML](ml-platform-guide.md#pruebas): verificación local de los componentes.
- [Argo Workflows](../k8s/mlops-stack/argo-workflows/README.md) y [KServe](../k8s/mlops-stack/kserve/README.md): ejecución en el clúster.
- [Terraform en CI](terraform-ci.md) y [contrato de configuración](architecture/platform-runtime-config.md): preparación del entorno AWS.
