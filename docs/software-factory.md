# Fábrica de software y visibilidad operativa

[Índice](README.md) · [Modelo de mantenimiento](../products/README.md) · [Backlog](project/backlog.md)

Hay dos entradas. Una persona describe un cambio en un issue y recibe un PR en borrador
con controles de calidad. Para investigar un incidente, el observador reúne evidencia
del software y del equipo y prepara una explicación. El operador decide qué comunicar,
si debe solicitar mantenimiento y si corresponde abrir otro issue.

## Investigar una señal

Empieza con `make demo-factory` desde la raíz. El [ejercicio de la bomba](../products/README.md)
prueba el entrenamiento y la predicción por HTTP en el equipo local. Deja la evidencia
en `ml-platform/.cache/products/demo-factory.json`. Si prefieres conservar el predictor
en ejecución, sigue la sección de entrenamiento persistente. Tras ejecutar
`make inspect-demo`, este comando reconstruye el informe de esa lectura sin enviar datos.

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
| Argo CD y KServe | Con un contexto explícito se consultan `model-serving-dev` en `argocd` y `pump-leak` en `models`. Se comparan revisiones Git. KServe muestra la versión anotada en el despliegue. |
| Inspección | Señal y versión devueltas por el endpoint para un ciclo fechado. Las muestras históricas se identifican como simulación. |

El número de versión solo tiene sentido dentro de su registro. Para comprobar el
despliegue hay que contrastar el alias, la anotación y una respuesta HTTP en el mismo
entorno. El registro local y el de kind son independientes. Un servicio inaccesible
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
referencias locales. La integración implementada usa [salidas estructuradas de Claude](https://platform.claude.com/docs/en/build-with-claude/structured-outputs).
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
Si falta el recurso, se deniega el acceso o la respuesta es inválida, el Job conserva
el informe y termina con error. Revisa `fuentes.kserve` para identificar la causa.
Si la consulta devuelve `Ready=False`, el informe indica `estado_servicio=no_listo`.
En ambos casos `estado_riesgo=sin_lectura` porque el Job carece de datos del activo.
No consulta Argo CD, MLflow local ni proveedores de IA. No recibe claves de terceros.
El código se monta desde un ConfigMap versionado por Kustomize. El Job usa la imagen
compartida y requiere que el namespace, la imagen de dev y el acceso al API existan.

### Ensayo en el clúster temporal de GitHub Actions

El [workflow E2E](../.github/workflows/e2e-kind.yml) ejecuta
[`make e2e-kind-product`](../scripts/e2e/kind-product.sh) después de comprobar que
`default-model` vuelve a v2 tras rechazar v3. Este paso solo corre en GitHub Actions.

1. Una instancia de la imagen compartida lee el producto desde un ConfigMap. El comando
   `step run-product --tracking-uri` usa el MLflow de kind para el seguimiento, los
   artefactos y el registro. La imagen debe incluir el SHA completo en `GIT_COMMIT`.
2. Tras superar la evaluación se crea un [InferenceService independiente](../scripts/e2e/kind/pump-leak/kustomization.yaml)
   con el mismo contrato de servicio de dev y el alias `pump-leak@champion`.
3. El Job de observación comprueba el estado de KServe. Otro pod reproduce los dos
   ciclos históricos. La prueba exige que el SHA coincida con el de Actions, que KServe
   esté listo, que las versiones del registro, el despliegue y ambas respuestas HTTP
   coincidan y que las señales sean 0 y 1, en ese orden.

En el artefacto `serving-kind-evidence`, abre `pump-leak/report.json` tras un éxito.
Si falla, la anotación de Actions identifica la etapa. Revisa `pump-leak/pods.txt`
para consultar el estado de los pods y el motivo de terminación, incluso si no se generó
`training.json`. Los pasos siguientes guardan `observer.json` y `cycles.json`.
No hacen falta credenciales de AWS ni de IA.

La prueba de kind queda fuera del ApplicationSet. Dev sigue declarando `default-model`.
La activación de `pump-leak` en dev y la comprobación de Argo CD están pendientes en
[#106](project/backlog.md#fábrica-de-software-y-mantenimiento). Staging y producción
esperan además la evaluación con datos de planta.

### Triaje del observador con un LLM en kind

Después de verificar el producto, [`make e2e-kind-triage`](../scripts/e2e/kind-triage.sh)
ejecuta un [Job independiente](../scripts/e2e/kind/pump-triage/job.yaml) sin token de
Kubernetes. Descarga [Qwen2.5 1.5B Instruct Q4_K_M](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF)
con revisión fija y comprueba el tamaño y el SHA-256 antes de cargarlo. El servidor
[llama.cpp b13409](https://github.com/ggml-org/llama.cpp/releases/tag/b13409)
usa la CPU del pod y solo escucha en `127.0.0.1`. El runner construye y escanea la
imagen del servidor para este ensayo. Los pesos quedan en un volumen temporal.

El [triaje](../scripts/factory/triage.py) toma el estado de KServe, la coincidencia de
versiones, la señal y, cuando existe, la referencia del ciclo simulado. El LLM recibe
frases construidas con estos valores, sin identificadores de activos ni logs. Propone
qué revisar primero y elige una de dos explicaciones en español para esa categoría.
El código comprueba ambas respuestas y añade el siguiente paso para el operador.
Un resultado contradictorio o incompleto hace fallar el ensayo. Todos los borradores
requieren revisión humana y el observador carece de funciones de envío o de operación.

| Caso de prueba | Resultado esperado |
|---|---|
| Ciclo histórico 2181 sin señal de fuga | Sin alerta para ese ciclo |
| Ciclo histórico 2094 con señal de fuga | Revisar la bomba y confirmar con una lectura reciente |
| Falso negativo simulado sobre el ciclo 2094 | Revisar el modelo, las entradas y la referencia |
| KServe con `Ready=False` simulado | Revisar la plataforma |
| Observador sin lectura del activo | Evidencia insuficiente |
| Versión de la respuesta distinta de la desplegada, simulada | Evidencia insuficiente |

El artefacto `serving-kind-evidence` conserva los resultados en `pump-leak/triage.json`
y la versión del servidor y los pesos en `pump-leak/triage-runtime.json`. El ensayo
comprueba estas seis situaciones concretas. No mide la precisión en planta.

Para consultar una lectura fuera del ensayo, arranca el mismo servidor con el
archivo verificado y ejecuta el observador en otra terminal.

```bash
llama-server --model "$GGUF" --alias qwen-pump --host 127.0.0.1 --port 18943 \
  --threads 2 --ctx-size 2048 --parallel 1 --no-ui --offline
python3 -m scripts.factory.observe --reading "$INSPECTION_JSON" --context "$KUBE_CONTEXT" --triage
```

Usa `--reference 0` o `--reference 1` únicamente para una simulación con etiqueta
conocida. Si el LLM falla, el comando conserva el informe original y devuelve un error.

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
   con una GitHub App. Si cambió el alcance, vuelve a autorizar el issue. El commit se
   crea por API para que GitHub [lo firme](https://docs.github.com/en/authentication/managing-commit-signature-verification/about-commit-signature-verification).
   Si el árbol difiere del verificado o falta la firma, termina sin crear la rama.
4. Los [revisores](../.github/workflows/factory-review.yml) comprueban corrección,
   seguridad y cobertura por separado. Leen la especificación y el diff como datos
   desde la revisión base. Un bloqueo o una respuesta inválida hace fallar el check.
   `Factory verdict` reúne el control de workflows y las tres revisiones en un solo check.
5. La persona responsable compara los resultados y decide el merge. Despliegues,
   cambios en AWS, intervenciones en equipos y comunicaciones son decisiones separadas.

## Activación controlada en GitHub

La ejecución con IA está deshabilitada mientras `FACTORY_ENABLED` no sea `true`.
La validación estática de workflows funciona sin clave de IA. Antes de habilitar el
constructor en este repositorio personal, configura los siguientes controles.

- Crea la etiqueta `factory:build`. Define `FACTORY_MODEL` como variable de repositorio
  con un modelo específico que admita salidas estructuradas, como `claude-opus-5-6`.
  Ese modelo exige retener los datos 30 días. Con retención cero, usa `claude-opus-5-5`.
- Crea los entornos `factory-builder`, `factory-reviewers` y `factory-publisher` con
  aprobación humana antes de activar la fábrica. Si un workflow usa un entorno que no
  existe, GitHub [lo crea sin reglas de protección](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments).
  En los planes Free, Pro y Team, los [aprobadores obligatorios](https://docs.github.com/en/actions/reference/workflows-and-actions/deployments-and-environments)
  solo están disponibles en repositorios públicos. Si hay un único mantenedor, deja
  desactivado `Prevent self-review` para que pueda aprobar sus ejecuciones.
- Restringe constructor y publicador a la rama predeterminada. Si limitas las ramas de
  `factory-reviewers`, permite `refs/pull/*/merge`. Aprueba únicamente PR internos de la
  App y verifica el YAML antes de liberar secretos. Los workflows de PR se leen del cambio.
- Asigna claves separadas `ANTHROPIC_API_KEY` a constructor y revisores, como secretos
  de sus respectivos entornos, con un límite de gasto en la consola de Anthropic. Un ciclo
  hace cuatro llamadas y repite las tres revisiones si el PR recibe cambios o pasa a estar
  listo. Cada llamada envía hasta 100 KB de contexto y genera hasta 16.000 tokens.
- La especificación, el código autorizado, las reglas, pruebas y el diff se procesan
  externamente. Evita información sensible.
- Instala una [GitHub App limitada a este repositorio](https://github.com/actions/create-github-app-token)
  con escritura solo en Contents y Pull requests, sin bypass de protección. Define
  `FACTORY_APP_CLIENT_ID` y `FACTORY_BOT` (usuario con sufijo `[bot]`) como variables
  de repositorio. Guarda `FACTORY_APP_PRIVATE_KEY` únicamente en `factory-publisher`.
  La identidad de la App permite [ejecutar CI sobre el PR](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/trigger-a-workflow).
- En el ruleset `main` conserva el PR obligatorio, el historial lineal y los
  [commits firmados](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/available-rules-for-rulesets).
  Añade los checks obligatorios `ML Platform Tests`, `Kubernetes Validate`, `Security Scan`
  y `Factory verdict`. Integra los PR con `Squash and merge`, el único método de la web
  de GitHub compatible con esas reglas.
- Exige también una aprobación, [revisión de CODEOWNERS](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/about-code-owners)
  e invalidación de aprobaciones obsoletas. A la App le basta con [escritura en Contents](https://docs.github.com/en/rest/authentication/permissions-required-for-github-apps)
  para integrar un PR, y esa aprobación es lo que se lo impide. El archivo
  [CODEOWNERS](../.github/CODEOWNERS) por sí solo asigna responsables.
- Si hay un único mantenedor, define esa aprobación en un segundo ruleset y permite que
  el rol de administrador [lo omita](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/creating-rulesets-for-a-repository)
  con `For pull requests only`. GitHub impide aprobar un PR propio. Los checks y las firmas
  del primer ruleset se siguen exigiendo. No añadas la App a ninguna lista de bypass.
- No exijas por separado `Factory / correctness`, `Factory / security` ni `Factory / tests`.
  GitHub [evalúa la condición del job antes de expandir la matriz](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax),
  así que esos checks no se crean en un PR ajeno a la fábrica y su merge quedaría bloqueado.
  `Factory verdict` se ejecuta en todos los PR y exige las tres revisiones en `factory/*`.
- Define la variable de repositorio `FACTORY_ENABLED` con el valor `true` después de
  probar esos controles. Los agentes no tienen una acción de merge ni credenciales para
  AWS. Una revisión automática favorable tampoco autoriza una publicación.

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
