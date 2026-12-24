# Guía completa de la plataforma

Arquitectura, componentes, preparación, referencia de comandos, workflows y estimaciones operativas de la plataforma MLOps en EKS.

[Resumen del proyecto](../README.es.md) · [Índice de documentación](README.md) · [English](platform-guide.md)

El repositorio contiene una implementación de referencia en desarrollo. El
[backlog](project/backlog.md) conserva la evidencia: entrenamiento, evaluación, registro,
backup/restore de PostgreSQL y Chaos aprobaron en kind; el servicio de modelos necesita una nueva
prueba exitosa (#52). El primer despliegue completo en AWS sigue pendiente y tiene bloqueos de arranque
conocidos (#84–#91).

| Tu objetivo | Empieza por | Resultado |
|---|---|---|
| Comprobar un cambio | [GitHub Actions](#empieza-aquí-github-actions) | Resultados de CI sin crear infraestructura AWS |
| Entrenar un modelo localmente | [Desarrollo Python](#opción-a-desarrollo-python-opcional-sin-clúster-local) | Datos locales, artefactos del modelo y predicciones |
| Preparar un entorno AWS | [Preparación del despliegue AWS](#opción-b-preparación-del-despliegue-aws) | Configuración revisada y un plan de despliegue explícito |

## Tabla de Contenidos

- [Qué es esto?](#qué-es-esto)
- [Qué obtienes](#qué-obtienes)
- [Requisitos](#requisitos)
- [Dependencias Clave](#dependencias-clave)
- [Inicio Rápido](#inicio-rápido)
- [Estructura del Proyecto](#estructura-del-proyecto)
- [Uso](#uso)
- [Documentación](#documentación)
- [Estimados de Tiempo y Costo de Despliegue](#estimados-de-tiempo-y-costo-de-despliegue)
- [Resiliencia y Chaos Engineering](#resiliencia-y-chaos-engineering)
- [Contribuir](#contribuir)
- [Licencia](#licencia)

## Qué es esto?

La plataforma conecta las siguientes etapas del ciclo de vida de ML en Kubernetes:

```
┌─────────────────────────────────────────────────────────────────────┐
│                         Tu Workflow de ML                           │
├─────────────────────────────────────────────────────────────────────┤
│                                                                     │
│   Entrenar ──► Registrar en MLflow ──► Deploy en KServe ──► Monitorear
│       │                │                     │                 │    │
│       ▼                ▼                     ▼                 ▼    │
│   ┌─────────┐    ┌───────────┐        ┌───────────┐    ┌─────────┐ │
│   │  Argo   │    │  MLflow   │        │  KServe   │    │ Grafana │ │
│   │Workflows│    │  Registry │        │  Serving  │    │Evidently│ │
│   └─────────┘    └───────────┘        └───────────┘    └─────────┘ │
│                                                                     │
├─────────────────────────────────────────────────────────────────────┤
│                    Amazon EKS (Terraform)                           │
│         VPC │ EKS │ S3 │ ECR │ Glue │ KMS │ IAM                    │
└─────────────────────────────────────────────────────────────────────┘
```

## Qué obtienes

| Componente                | Propósito                                            |
| ------------------------- | ---------------------------------------------------- |
| **Módulos Terraform**     | VPC, EKS, S3, ECR, Glue, identidades de workloads y roles de publicación ECR |
| **Plataforma ML**         | Modelos listos para usar, pipelines de training, CLI |
| **Imagen `mlops-platform`** | Una sola imagen para todos los pasos del pipeline (`step split/train/evaluate/register`) y para el servidor del modelo (`step serve`) |
| **Argo Workflows v4**     | Pipeline de entrenamiento con gate de promoción contra el modelo `@champion` |
| **MLflow 3.18.0**         | Experimentos y registro de modelos con aliases (imagen propia con drivers de PostgreSQL y S3) |
| **Kubeflow Pipelines**    | UI/SDK de pipelines opcional (KFP 2.17.2)            |
| **KServe 0.21**           | Servir el modelo `@champion` declarado en Git (modo Standard, sin Knative); el despliegue hace rollout del alias y rollback si falla |
| **Prometheus + Grafana**  | Métricas, dashboards y monitoreo de costos           |
| **Evidently**             | Detectar data drift automáticamente                  |
| **NVIDIA GPU (opcional)** | Node groups GPU + GPU Operator para workloads CUDA   |
| **Istio mTLS**            | Políticas mTLS; las brechas de cobertura están en el backlog   |
| **Gatekeeper/OPA**        | Políticas de admisión declaradas; la instalación del controlador está pendiente (#79) |
| **Multi-ambiente**        | Configs para dev, staging, prod                      |
| **CI/CD**                 | GitHub Actions; configs inactivas de GitLab, CircleCI y Jenkins en `ci-cd/future/` |
| **Prueba E2E**            | Entrenamiento, registro, backup/restore de PostgreSQL, Chaos con Litmus y servicio de modelos en kind, solo en GitHub Actions; consulta el estado anterior |
| **Reglas para agentes IA** | Instrucciones compartidas en `AGENTS.md` y `.agents/`; entradas mínimas por herramienta |

La distribución prevista es Terraform → recursos AWS, Flux → infraestructura del clúster y
ArgoCD → aplicaciones. Las bases de aplicaciones y sus overlays son la fuente de verdad.
Quedan duplicaciones de propiedad en EBS CSI (#67), Namespaces y NetworkPolicies (#90);
estos límites describen el diseño previsto, no una comprobación de que todos los recursos ya lo cumplen.

## Requisitos

| Tarea | Requisitos |
|---|---|
| Explorar el proyecto y ejecutar CI | Acceso a GitHub; el runner instala las herramientas necesarias |
| Generar un plan inicial en AWS | Environment de GitHub, rol OIDC de planificación, `AWS_PLAN_ROLE_ARN` y `AWS_REGION`; ver [Terraform en CI](terraform-ci.md) |
| Trabajar con Python (opcional) | Git, Python 3.11–3.14 y Poetry; instalar las dependencias del componente |
| Operar un entorno AWS existente | AWS CLI v2, sesión AWS autorizada, Terraform, kubectl, Kustomize, Helm y Make en el equipo de ejecución |
| Ejecutar pruebas de integración de infraestructura | Go compatible con los módulos de pruebas y CI, más acceso AWS; Terratest crea recursos reales |

Para reproducir una comprobación, usa las versiones fijadas en [CI](../.github/workflows/ci.yml),
los Dockerfiles y los lockfiles. El procedimiento del backend S3 requiere Terraform 1.11 o posterior
para `use_lockfile`, como declaran las raíces de los entornos. GitHub Actions usa OIDC;
los comandos del operador requieren un perfil/sesión AWS autorizado y acceso de red al API de EKS.

## Dependencias Clave

| Paquete            | Versión     | Notas                                                      |
| ------------------ | ----------- | ---------------------------------------------------------- |
| MLflow             | 3.18.0      | Misma versión en el cliente (`poetry.lock`) y en la imagen del servidor |
| scikit-learn       | >= 1.4.2      | Entrenamiento (preprocesamiento + modelo guardados como un solo pipeline) |
| pandas / pyarrow   | 2.x / >= 14 | CSV y Parquet, rutas locales o `s3://`                     |
| Great Expectations | 1.x         | Extra opcional `validation`                                |
| Evidently          | 0.7.x       | Extra opcional `monitoring`                                |
| Feast              | 0.67.x      | Extra opcional `features`                                  |
| Argo Workflows     | v4.0.13     | Orquestación del pipeline                                  |
| Kubeflow Pipelines | 2.17.2      | Opcional                                                   |

Estas versiones describen la configuración del repositorio; el lockfile registra las versiones exactas de las dependencias Python.

> Lista completa de dependencias y extras en [`ml-platform/pyproject.toml`](../ml-platform/pyproject.toml). `poetry install -E dev` instala
> todo lo necesario para los tests; la imagen de contenedor instala solo las dependencias core.

## Inicio Rápido

### Empieza aquí: GitHub Actions

1. Abre un pull request hacia una rama cubierta por [CI Pipeline](../.github/workflows/ci.yml).
   Su job de Terraform comprueba dev, staging, prod y account sin credenciales AWS.
2. Ejecuta **Actions → E2E (kind) → Run workflow** para comprobar entrenamiento, evaluación, registro,
   backup/restore, Chaos y servicio de modelos. Las imágenes y el clúster temporal corren en el runner.
   Revisa los resultados y la evidencia retenida; que exista una prueba no demuestra que haya aprobado.
3. Cuando necesites planificar en AWS, sigue [Terraform en CI](terraform-ci.md) para configurar el rol
   OIDC y el environment de GitHub. Ejecuta **Terraform Initial Plan** desde `main`, empezando por `dev`.
   Consulta datos de descubrimiento en AWS y calcula el plan con estado temporal vacío; no despliega
   recursos ni compara un despliegue existente contra su estado remoto.

Los workflows de imágenes y E2E tienen filtros por ruta. Un cambio documental puede no iniciarlos;
usa su disparador manual cuando se necesite una ejecución de integración. No necesitas un clúster local.

### Opción A: desarrollo Python (opcional, sin clúster local)

Con Git, un intérprete Python compatible y Poetry instalados:

```bash
git clone https://github.com/JoseJulianMosqueraFuli/E2E-EKS-GitOps.git
cd E2E-EKS-GitOps/ml-platform
poetry install -E dev
poetry run python -m src.cli --help
```

Sigue el [inicio rápido local](quick-start-guide.md) para generar datos, configurar MLflow localmente,
entrenar por pasos, evaluar, registrar y predecir con el pipeline completo guardado en MLflow. Incluye resultados esperados para comprobar el flujo sin una cuenta AWS. El
[README del componente ML](../ml-platform/README.md) explica los extras y las etapas de las imágenes.

### Opción B: preparación del despliegue AWS

El repositorio todavía no tiene un despliegue completo verificado con un solo comando. Resuelve los
bloqueos del [backlog](project/backlog.md) antes del primer apply; el
[contrato de ejecución](architecture/platform-runtime-config.md) define la secuencia y los valores
que intercambian las capas.

| Preparación | Referencia / trabajo pendiente |
|---|---|
| Configurar estado remoto, variables del entorno y capacidad | HIGH-001, #92; [contrato de ejecución](architecture/platform-runtime-config.md#bootstrap-sequence) |
| Revisar compatibilidad de add-ons, propiedad de EBS CSI y salida de nodos | #66/#67, HIGH-003 |
| Proveer cuenta/región, roles IRSA, buckets y secretos de base de datos/gateway | #48–#51; [configuración de plataforma](../gitops/platform/README.md) |
| Publicar imágenes dev en ECR mediante OIDC | #55/#91. Verificar en dev la primera publicación y el [reintento con etiquetas inmutables](architecture/platform-runtime-config.md#retrying-a-dev-ecr-publication). |
| Resolver bloqueos de rama, Ingress, registro del clúster, almacenamiento, CRDs, S3 y políticas | #84–#90; [instalación GitOps](../gitops/SETUP.md) |

Cuenta y región se configuran en `gitops/platform/aws.env`, ignorado por Git, a partir de las salidas
Terraform; los valores de Flux van en `gitops/platform/flux.env`, también ignorado. Mantén credenciales
y estado fuera de Git. Una instalación ArgoCD actualmente suministra una cuenta/región a sus aplicaciones.

Usa `make backend-preview ENV=dev` para revisar el backend S3 sin conectarte a AWS.
La [activación](architecture/platform-runtime-config.md#terraform-state) requiere una sesión de AWS
autorizada y los valores esperados de `AWS_ACCOUNT_ID` y `AWS_REGION`. El operador crea el bucket de
estado y revisa el `backend.hcl` generado antes de inicializar un despliegue nuevo.

```bash
bash scripts/bootstrap-terraform-backend.sh dev "$AWS_REGION" --execute
make init ENV=dev
make plan ENV=dev
```

Comprueba que `aws_region` de Terraform coincida con la región elegida. Si ya hay estado, revisa su
migración por separado. Sigue la [configuración de OIDC en dev](architecture/platform-runtime-config.md#prepare-ecr-publication-through-oidc)
antes de publicar imágenes. Tras un apply aprobado, configura kubeconfig
para el clúster desplegado y sigue la secuencia de bootstrap GitOps. Instala cada aplicación a través
de su propietario; los comandos auxiliares `mlops-*` de abajo no sustituyen el bootstrap de controladores
ni justifican aplicar el mismo recurso dos veces.

#### Ventana de prueba en dev

Dev se usa en ventanas cortas. La fundación (KMS, S3, ECR y el rol publicador) se crea una vez y se
conserva; el clúster, la VPC y el catálogo de Glue se crean y se eliminan en cada ventana con la variable
`cluster_enabled` ([decisión](architecture/platform-runtime-config.md#decision-persistent-dev-foundation-2026-11-12)).
Ejecuta `make test-dev-window` para probar los reintentos de ECR, la espera de Flux y la ventana sin conexión.
Usa `make window-foundation window-up window-down EXECUTE=0` para ver los pasos previstos.
`window-report` siempre consulta Terraform y AWS. Los siguientes comandos reales quedan a cargo del operador.

```bash
make window-foundation EXECUTE=1   # una vez, antes de publicar la imagen
make window-up EXECUTE=1           # clúster, aws.env/flux.env desde los outputs y bootstrap GitOps
make window-down EXECUTE=1         # apps y PVC, clúster y VPC, log group y reporte de sobrantes
make window-report                 # solo lectura: lo que sigue facturando
```

Cada fase queda en un log con hora UTC, para medir la ventana. Usa `make window-down`, no
`terraform destroy`: este último también borra la fundación y exige vaciar antes los buckets
versionados y los repos ECR.

## Estructura del Proyecto

Los manifiestos canónicos de cada aplicación están en `gitops/applications/apps/<app>/base/`, con sus
overlays en `overlays/{dev,staging,production}/`. Terraform usa `infra/environments/{dev,staging,prod}/`.
La [arquitectura detallada](architecture/implementation.md) explica las responsabilidades de Terraform, Flux y ArgoCD.

```
.
├── infra/                    # Infraestructura Terraform
│   ├── modules/              # Módulos de infraestructura e identidad de workloads
│   └── environments/         # Base de cuenta + dev, staging, prod
├── k8s/                      # Manifiestos Kubernetes
│   ├── mlops-stack/          # MLflow, KServe, monitoreo (overlays)
│   └── security/             # Istio mTLS, políticas Gatekeeper
├── gitops/                   # Fuente de verdad GitOps (ArgoCD + Flux)
│   ├── applications/         # Aplicaciones ArgoCD
│   │   ├── apps/             # mlflow, kubeflow, kserve, monitoring, gpu-operator
│   │   ├── environments/     # Overlays por ambiente (dev/staging/production)
│   │   └── projects/         # Proyectos ArgoCD + ApplicationSet
│   ├── charts/               # Helm charts (mlflow, kserve, kubeflow-pipelines, monitoring-stack)
│   ├── infrastructure/       # Infraestructura del cluster gestionada por Flux
│   │   ├── addons/           # Addons EKS (ALB, EBS CSI, Autoscaler)
│   │   ├── clusters/         # Bootstrap por cluster
│   │   ├── controllers/      # Controladores Flux + ArgoCD
│   │   ├── networking/       # Ingress, Istio, Network Policies
│   │   ├── security/         # RBAC, IRSA, Pod Security
│   │   └── sources/          # Fuentes Git y Helm
│   ├── platform/             # Plantillas de configuración AWS/Flux
│   ├── scripts/              # Automatización (install, promote, validate)
│   └── tests/                # Tests property-based (Hypothesis)
├── ml-platform/              # Código ML y pipelines
│   ├── src/                  # Modelos, procesamiento de datos, CLI (incluye comandos `step`)
│   ├── tests/                # Tests unitarios e integración
│   ├── Dockerfile            # Imagen `mlops-platform` (etapas builder / test / runtime)
│   ├── Dockerfile.mlflow-server  # Servidor MLflow con drivers de PostgreSQL y S3
│   └── pyproject.toml        # Paquete Python con extras opcionales
├── ci-cd/future/             # Configs inactivas de GitLab CI, CircleCI y Jenkins
├── scripts/                  # Scripts de automatización
│   └── e2e/                  # Prueba de humo en kind (corre en GitHub Actions)
├── .github/workflows/        # CI, build de imagen, E2E en kind, promoción entre ambientes
├── .agents/                  # Reglas y servidores MCP para agentes IA (fuente de verdad)
└── docs/                     # Documentación
    ├── architecture/         # Arquitectura de la plataforma
    ├── project/              # Pendientes y hallazgos críticos
    ├── reports/              # Reportes históricos
    └── proposals/            # Propuestas de evolución
```

## Uso

### Infraestructura

Ejecuta Make desde la raíz del repositorio. `ENV` vale `dev` por defecto; indícalo en las operaciones.

| Comando                | Descripción              |
| ---------------------- | ------------------------ |
| `make validate-terraform ENV=dev` | Inicializar sin backend y validar; no requiere credenciales AWS |
| `make test-terraform-plan ENV=dev` | Alias de validación; no genera un plan |
| `make backend-preview ENV=dev` | Previsualizar el backend sin conectarse a AWS |
| `make init ENV=dev`    | Inicializar Terraform con el archivo `backend.hcl` revisado |
| `make plan ENV=dev`    | Ver cambios planificados |
| `make apply ENV=dev`   | Aplicar cambios          |
| `make destroy ENV=dev` | Destruir infraestructura |

### Stack MLOps

Estos comandos llaman a [setup-mlops-stack.sh](../scripts/setup-mlops-stack.sh) contra el contexto actual
de kubeconfig. La instalación combina aplicación directa de manifiestos y Helm; no realiza el bootstrap
GitOps completo. Algunas rutas y esperas usan dev fijo o nombres sin prefijo. `ENV` no selecciona todos
los overlays, por lo que debes inspeccionar el script antes de usarlo para otro entorno.

| Comando                | Descripción                 |
| ---------------------- | --------------------------- |
| `make mlops-core`      | Instalar MLflow + Monitoreo |
| `make mlops-full`      | Instalar MLflow + Kubeflow + Monitoreo |
| `make mlops-install MLOPS_TOOLS=mlflow,kubeflow,kserve,monitoring` | Seleccionar herramientas explícitamente, incluyendo KServe |
| `make mlops-status`    | Ver estado                  |
| `make mlops-uninstall` | Eliminar los namespaces mlflow, kubeflow, kserve y monitoring y su contenido |

### CLI de la Plataforma ML

Ejecuta desde `ml-platform/` dentro del entorno Poetry. El
[inicio rápido](quick-start-guide.md) usa comandos `step` y predicciones desde el registro.
El comando separado `validate` requiere además el extra `validation`.

Los comandos `step` son la interfaz de las tareas Argo en la imagen compartida `mlops-platform`:

| Comando | Entrada / resultado |
|---|---|
| `step validate-data` | Validar datos crudos y escribir el dataset validado |
| `step split` | Dividir CSV/Parquet en entrenamiento/prueba y escribir las rutas de salida |
| `step train` | Ajustar preprocesamiento y modelo juntos; escribir `model-uri.txt` y `run-id.txt` |
| `step evaluate` | Evaluar datos reservados; escribir `model-approved.txt` y métricas |
| `step register` | Registrar el candidato aprobado y mover `@champion`; escribir archivos de versiones |
| `step serve` | Cargar el alias registrado y exponer `/ping` e `/invocations` |

```bash
poetry run python -m src.cli step --help
poetry run python -m src.cli step train --help
poetry run python -m src.cli step evaluate --help
```

Configura `MLFLOW_TRACKING_URI` con el backend previsto antes de ejecutar pasos. Las entradas y salidas
aceptan rutas locales o URI `s3://`; S3 requiere su endpoint e identidad de workload.
La evaluación exige alcanzar `--min-score` y mejorar frente a `@champion` según `--min-improvement`.
La plantilla Argo registra solo candidatos aprobados. Ejecutar `step register` aisladamente no aplica
ese gate. El servidor carga el alias al iniciar; la plantilla de despliegue hace rollout del predictor,
comprueba su versión y predicciones, y restaura el alias anterior si falla.
Consulta las [salidas de los pasos](../ml-platform/README.md#pipeline-steps-srccli-step) y la
[guía de KServe](../k8s/mlops-stack/kserve/README.md).

### Workflows de CI

| Workflow                    | Qué hace                                                               |
| --------------------------- | ---------------------------------------------------------------------- |
| [ci.yml](../.github/workflows/ci.yml)                    | Validación de Terraform para dev/staging/prod/account, Kubernetes, Python y Helm + seguridad |
| [terraform-plan.yml](../.github/workflows/terraform-plan.yml)        | Planes iniciales AWS manuales mediante OIDC de lectura; sin apply |
| [ml-platform-image.yml](../.github/workflows/ml-platform-image.yml)     | Tests dentro de la imagen; publica `mlops-platform` en GHCR (amd64, tags `sha-`) |
| [e2e-kind.yml](../.github/workflows/e2e-kind.yml) | Construye imágenes y comprueba entrenamiento, backup/restore, Chaos y servicio de modelos en kind |
| [publish-ecr.yml](../.github/workflows/publish-ecr.yml) | Publicación manual dev en ECR mediante OIDC; escribe imágenes en AWS |
| [environment-promotion.yml](../.github/workflows/environment-promotion.yml) | Valida origen/destino y abre un PR de promoción de rama; promover el mismo digest ECR sigue en #65 |

Consulta [Terraform en CI](terraform-ci.md) para OIDC, permisos, referencias de facturación y los
límites de un plan con estado vacío. La planificación Terraform se ejecuta íntegramente en GitHub Actions.

### Acceder a Servicios

En un clúster saludable instalado con los **overlays dev canónicos**, verifica el contexto y los
servicios; ejecuta después cada port-forward en una terminal distinta:

```bash
kubectl config current-context
kubectl -n mlflow get services
kubectl -n monitoring get services
kubectl -n mlflow port-forward svc/dev-mlflow-server 5000:5000
kubectl -n monitoring port-forward svc/dev-grafana 3000:3000
```

MLflow queda en `http://localhost:5000`; Grafana, en `http://localhost:3000`. Usa las credenciales Grafana
configuradas mediante la integración de secretos. Otros overlays y releases Helm pueden tener nombres
distintos: consulta primero el Service desplegado. Los atajos Make usan nombres sin prefijo y no
corresponden a estos overlays dev. El acceso a Kubeflow depende de la instalación elegida; consulta su
[guía del componente](../k8s/mlops-stack/kubeflow-README.md) y los Services desplegados.

## Documentación

> **Índice completo: [Centro de documentación](README.md)** — arquitectura, pendientes, reportes, propuestas y guías.

| Documento                                                             | Descripción                           |
| --------------------------------------------------------------------- | ------------------------------------- |
| [Guía de Inicio Rápido](quick-start-guide.md)                    | Configuración paso a paso             |
| [Guía de Plataforma ML](ml-platform-guide.md)                    | Detalles de la plataforma ML          |
| [Monitoreo de Modelos](model-monitoring-guide.md)                | Configuración de detección de drift   |
| [Seguridad](security-best-practices.md)                          | Guías de seguridad (mTLS, Gatekeeper) |
| [GPU Operator Setup](../gitops/applications/apps/gpu-operator/README.md) | NVIDIA GPU opcional en EKS            |

## Estimados de Tiempo y Costo de Despliegue

La [prueba dev planificada](project/backlog.md#prueba-en-aws-planificada--2026-11-15) registra los
supuestos de presupuesto más recientes del repositorio y una ventana de tres horas, desde despliegue
hasta limpieza. Son cifras de planificación fechadas, no una ejecución AWS completada ni una cotización
vigente. La [guía de costos](cost-estimation.md) amplía el análisis a varios entornos y GPU opcionales.

Recalcula según `AWS_REGION`, capacidad de nodos, zonas de disponibilidad y duración antes de asignar
presupuesto. Incluye EKS, EC2, EBS, NAT, endpoints de interfaz, balanceadores, IPv4 públicas, logs,
escaneo de imágenes y transferencia. El tamaño dev por defecto no demuestra que quepa el stack completo;
revisa los requisitos de capacidad del backlog.

Reserva tiempo para creación Terraform, reconciliación de controladores, descarga de imágenes,
comprobaciones de entrenamiento/servicio y limpieza. Un apply exitoso no demuestra que las aplicaciones
estén listas. Antes de una prueba desechable, define qué datos preservar, cuándo iniciar la limpieza
y cómo comprobar recursos que sobreviven a `terraform destroy`, como el estado o los grupos de logs
creados fuera de Terraform (#94).

## Resiliencia y Chaos Engineering

Litmus proporciona experimentos de eliminación de pods, estrés de recursos, drenaje de nodos y desalojo por zona.
El primer objetivo es MLflow en dev: comprobar disponibilidad, iniciar una sonda, eliminar un pod,
comprobar el resultado y la recuperación, y registrar una nueva ejecución de MLflow.

El workflow de zona usa taints para desalojar pods; no reproduce la pérdida de red o almacenamiento de AWS.
La partición de red permanece detenida hasta demostrar el aislamiento (#59). Los permisos efectivos
y la recuperación tras abortos aún necesitan validación en EKS (#60).

El [runbook de Chaos](../gitops/applications/apps/chaos/README.md) contiene requisitos, comandos,
criterios de éxito y limpieza. El [plan de adopción](proposals/chaos-engineering.md) desarrolla las fases siguientes.

## Contribuir

Sigue la [guía de contribución](contributing.md) y usa GitHub Actions para las comprobaciones correspondientes.
Los comandos opcionales de desarrollo de abajo conservan la referencia completa. `make test` ejecuta Terratest:
usa AWS real y se reserva para pruebas de infraestructura planificadas, no para una contribución ordinaria.

### Cómo Contribuir

1. Haz fork del repositorio
2. Crea tu rama: `git checkout -b feature/mi-feature`
3. Realiza tus cambios
4. Revisa las comprobaciones de GitHub Actions; opcionalmente, `make validate-all` en el equipo de desarrollo
5. Commit: `git commit -m 'feat(ml): add model support'`
6. Push: `git push origin feature/mi-feature`
7. Abre un Pull Request

### Configuración de Desarrollo

```bash
# Clonar tu fork
git clone https://github.com/TU_USUARIO/E2E-EKS-GitOps.git
cd E2E-EKS-GitOps

# Instalar dependencias de desarrollo con Poetry
cd ml-platform
pip install poetry
poetry install -E dev

# Ejecutar tests
poetry run pytest tests/ -v
```

### Estilo de Código

- Terraform: Usar `terraform fmt`
- Python: Black (100 columnas), isort, flake8 y mypy; consulta las comprobaciones y limitaciones en [contribuir](contributing.md)
- Kubernetes: Usar `kubectl apply --dry-run=client`

### Reportar Issues

- Usar GitHub Issues
- Incluir pasos para reproducir
- Agregar logs o screenshots relevantes

## Licencia

Este proyecto está bajo la Licencia MIT - ver [LICENSE](../LICENSE) para detalles.

---

Construido por [Jose Julian Mosquera](https://github.com/JoseJulianMosqueraFuli)

_Última revisión contra el repositorio: 2026-11-12_
