# Fábrica de software y visibilidad operativa

[Índice](README.md) · [Modelo de mantenimiento](../products/README.md) · [Backlog](project/backlog.md)

Hay dos entradas. Una persona describe un cambio en un issue y recibe un PR en borrador
con controles de calidad. Para investigar un incidente, el observador reúne evidencia
del software y del equipo y prepara una explicación. El operador decide qué comunicar,
si debe solicitar mantenimiento y si corresponde abrir otro issue.

## Investigar una señal

Empieza por el [ejercicio de la bomba](../products/README.md). Tras ejecutar
`make inspect-demo`, este comando reconstruye el informe de prueba sin enviar datos.

```bash
python3 -m scripts.factory.observe --reading ml-platform/.cache/products/demo.json
```

Para revisar un cambio real, añade identificadores conocidos del mismo trabajo y el
contexto de Kubernetes que quieras consultar. Estas opciones son independientes del
entrenamiento. El grupo de GitHub requiere los tres argumentos.

```bash
python3 -m scripts.factory.observe \
  --repo "$REPO" --issue "$ISSUE" --pr "$PR" --context "$KUBE_CONTEXT" \
  --reading "$INSPECTION_JSON"
```

| Evidencia | Qué se puede comprobar |
|---|---|
| GitHub | Estado del issue y PR, SHA de cabecera, integración y hasta 100 ejecuciones de Actions para ese SHA. Se usa `GH_TOKEN` si existe. Seleccionar ambos números no demuestra que estén vinculados. |
| MLflow | Último entrenamiento local aceptado, versión, ejecución, SHA de Git, huella del dataset, F1, sensibilidad y precisión. El resumen es una instantánea. |
| Argo CD y KServe | Con un contexto explícito se consultan `model-serving-dev` en `argocd` y `pump-leak` en `models`. Se comparan revisiones Git y, por separado, versiones del modelo. |
| Inspección | Señal y versión devueltas por el endpoint para un ciclo fechado. Las muestras históricas se identifican como simulación. |

Una divergencia de versiones requiere comprobar el despliegue. Un servicio inaccesible
impide evaluar una lectura. Ninguna de estas circunstancias demuestra que la bomba
esté averiada. Si hay indicios de fuga, mantenimiento debe contrastarlos con la telemetría,
los registros de intervenciones y el régimen de carga. Para estimar impacto en producción
también hacen falta datos de paradas, unidades afectadas y capacidad de respaldo.

### Pedir una explicación

La opción `--ask` realiza una llamada de pago a Anthropic. Requiere
`ANTHROPIC_API_KEY` y `FACTORY_MODEL` en el entorno. Envía la pregunta y un resumen
de hechos, faltantes, discrepancias y estado de la señal. Omite los valores de los
sensores, el contenido de los issues y las referencias locales. No escribas datos de
clientes ni secretos en la pregunta.

```bash
python3 -m scripts.factory.observe --reading ml-platform/.cache/products/demo.json \
  --ask "¿Qué sabemos de la señal, qué falta comprobar y qué le podemos decir al cliente?"
```

El resultado separa hechos e hipótesis y contiene un borrador para revisión humana.
Si falla el proveedor, se conserva el informe local y el comando termina con error.
El JSON también se puede entregar a otro asistente, como Hermes, revisando antes las
referencias locales. La integración implementada usa [herramientas estructuradas de Claude](https://platform.claude.com/docs/en/agents-and-tools/tool-use/define-tools).
Hermes y K8sGPT quedan como integraciones opcionales, sin instalar ni configurar.

### Observador de Kubernetes

El [Job de desarrollo](../gitops/applications/apps/model-serving/overlays/dev-observer/kustomization.yaml)
se puede comprobar sin clúster. Desde la raíz, con la configuración de ejemplo disponible,
ejecuta lo siguiente.

```bash
make platform-config
kustomize build gitops/applications/apps/model-serving/overlays/dev-observer
```

La cuenta `pump-observer` solo recibe `get` sobre el InferenceService `pump-leak` en
`models`. El Job lee esa condición una vez y escribe el resultado JSON en su salida.
No consulta Argo CD, MLflow local ni proveedores de IA. No recibe claves de terceros.
El código se monta desde un ConfigMap versionado por Kustomize. El Job usa la imagen
compartida y requiere que el namespace, la imagen de dev y el acceso al API existan.

El overlay es opcional y está fuera del ApplicationSet. El servicio actual de dev sigue
siendo `default-model`. El registro SQLite local no se replica a EKS. Antes de activar
el observador hay que publicar el modelo aprobado en el registro del entorno, declarar
su InferenceService en GitOps y verificar una petición real. Staging y producción se
aplazan hasta demostrar ese recorrido en dev.

## Convertir un hallazgo en una orden de trabajo

La [plantilla de issue](../.github/ISSUE_TEMPLATE/factory.yml) solicita cuatro campos.
Esta es una primera tarea de ejemplo para el modelo de mantenimiento.

| Campo | Ejemplo |
|---|---|
| Objetivo | Dar más peso a las fugas omitidas y comparar con la versión actual. |
| Archivos editables | `products/pump-leak/model.yaml` |
| Criterios de aceptación | Evaluar el candidato con pesos de clase balanceados. Mantener el corte cronológico, los umbrales y las solicitudes de referencia. Un candidato que incumple la mejora mínima conserva el campeón anterior. |
| Verificación | `make test-products` |

El propietario revisa el contenido y aplica la etiqueta `factory:build` a un issue
abierto. La [automatización](../.github/workflows/factory-build.yml) acepta hasta tres
archivos exactos. Admite la especificación anterior y módulos Python directos bajo
`ml-platform/src/models/` o `ml-platform/src/data/`. El constructor recibe las reglas,
la especificación, los archivos autorizados y las pruebas de producto. Devuelve cambios
de texto. Nunca se interpretan como comandos las instrucciones del issue o de la IA.

1. El constructor propone hasta doce ediciones. Una ruta fuera de alcance, un enlace
   simbólico o una sustitución ambigua detienen el proceso.
2. Otro runner sin claves del proveedor ni permisos de publicación aplica la propuesta
   y ejecuta `make validate-python`, `make test-unit` y `make test-products`.
3. El publicador reconstruye las mismas ediciones en una copia limpia. Verifica el
   estado, etiqueta y texto del issue y la revisión base antes de publicar un borrador
   con una GitHub App. Si cambió el alcance, vuelve a autorizar el issue.
4. Los [revisores](../.github/workflows/factory-review.yml) comprueban corrección,
   seguridad y cobertura por separado. Leen la especificación y el diff como datos
   desde la revisión base. Un bloqueo o una respuesta inválida hace fallar el check.
5. La persona responsable compara los resultados y decide el merge. Despliegues,
   cambios en AWS, intervenciones en equipos y comunicaciones son decisiones separadas.

## Activación controlada en GitHub

La ejecución con IA está deshabilitada mientras `FACTORY_ENABLED` no sea `true`.
La validación estática de workflows funciona sin clave de IA. Antes de habilitar el
constructor en este repositorio personal, configura los siguientes controles.

- Crea la etiqueta `factory:build`. Configura `FACTORY_MODEL` con un identificador
  de modelo específico compatible con selección forzada de herramientas.
- Protege los entornos `factory-builder`, `factory-reviewers` y `factory-publisher`
  con aprobación humana y límites de coste. Restringe constructor y publicador a la
  rama predeterminada. Para revisores permite únicamente PR internos de la App y
  verifica el YAML antes de liberar secretos. Los workflows de PR se leen del cambio.
- Asigna claves separadas `ANTHROPIC_API_KEY` a constructor y revisores, como secretos
  de sus respectivos entornos. La especificación, el código autorizado, las reglas,
  pruebas y el diff se procesan externamente. Evita información sensible.
- Instala una [GitHub App limitada a este repositorio](https://github.com/actions/create-github-app-token)
  con escritura solo en Contents y Pull requests, sin bypass de protección. Define
  `FACTORY_APP_CLIENT_ID` y `FACTORY_BOT` (usuario con sufijo `[bot]`) como variables
  de repositorio. Guarda `FACTORY_APP_PRIVATE_KEY` únicamente en `factory-publisher`.
  La identidad de la App permite [ejecutar CI sobre el PR](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/trigger-a-workflow).
- En las ramas protegidas exige aprobación humana, [revisión de CODEOWNERS](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/about-code-owners),
  invalidación de aprobaciones obsoletas y los checks de ML, GitOps, seguridad,
  `Workflow integrity` y las tres revisiones de fábrica. Comprueba el nombre de cada
  check en GitHub. El archivo [CODEOWNERS](../.github/CODEOWNERS) por sí solo asigna
  responsables. Evita exigir aprobaciones propias imposibles si solo hay un mantenedor.
- Activa `FACTORY_ENABLED` después de probar esos controles. Los agentes no tienen
  una acción de merge ni credenciales para AWS. Una revisión automática favorable
  tampoco autoriza una publicación.

## Pruebas locales

```bash
make test-products
(cd gitops && poetry run python -I ../scripts/factory/check_gates.py --root ..)
(cd gitops && poetry run python -m pytest tests/test_factory_*.py -q)
```

Estas pruebas simulan las respuestas de los proveedores y comprueban permisos,
huellas, restricciones de edición, informes y fallos del proveedor. El control estático
detecta pasos que ocultan errores y exige escaneos Trivy bloqueantes. No interpreta
todos los scripts externos ni detecta por sí solo que se eliminó un job.
