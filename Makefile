# Makefile for MLOps Platform

.PHONY: help backend-preview init plan apply destroy test test-terraform-plan terraform-initial-plan test-unit test-integration clean \
        mlops-install mlops-uninstall mlops-status mlops-mlflow-only mlops-monitoring-only mlops-core mlops-full \
        setup-github \
        platform-config terraform-fmt-check validate-terraform validate-kubernetes validate-platform-config validate-python validate-all \
        dev-setup dev-format dev-lint agents-sync agents-check \
        quickstart-dev quickstart-prod \
        logs-mlflow logs-kserve logs-kubeflow \
        port-forward-mlflow port-forward-grafana port-forward-kubeflow \
        backup-mlflow restore-mlflow docs

# Default environment
ENV ?= dev
REGION ?= us-east-1
CI_PROVIDER ?= github
MLOPS_TOOLS ?= mlflow,kubeflow,monitoring
ML_PYTHON ?= poetry run python
GITOPS_PYTHON ?= poetry run python
NAME ?= pump-leak
run-model serve-model: export NAME := $(NAME)

help: ## Show this help message
	@echo 'Usage: make [target] [ENV=environment]'
	@echo ''
	@echo 'Infrastructure Targets:'
	@echo '  backend-preview      Preview the S3 backend without AWS or file writes'
	@awk 'BEGIN {FS = ":.*?## "} /^[a-zA-Z_-]+:.*?## / {printf "  %-20s %s\n", $$1, $$2}' $(MAKEFILE_LIST) | grep -E "(init|plan|apply|destroy|test|clean)"
	@echo ''
	@echo 'MLOps Targets:'
	@awk 'BEGIN {FS = ":.*?## "} /^[a-zA-Z_-]+:.*?## / {printf "  %-20s %s\n", $$1, $$2}' $(MAKEFILE_LIST) | grep -E "mlops-"
	@echo "  demo-factory, run-model, serve-model, test-products, inspect-demo, observe  Local model and evidence"
	@echo "  test-factory, factory-cycle  Check the software factory and rehearse a maintenance issue locally"
	@echo "  factory-preflight            Check GitHub activation with read-only requests"
	@echo "  factory-metrics              Measure recent GitHub factory activity"
	@echo ''
	@echo 'CI/CD Targets:'
	@awk 'BEGIN {FS = ":.*?## "} /^[a-zA-Z_-]+:.*?## / {printf "  %-20s %s\n", $$1, $$2}' $(MAKEFILE_LIST) | grep -E "(setup-|validate-)"
	@echo ''
	@echo 'Variables:'
	@echo '  ENV=$(ENV)              Target environment'
	@echo '  CI_PROVIDER=$(CI_PROVIDER)      CI/CD provider (github; inactive providers are in ci-cd/future/)'
	@echo '  MLOPS_TOOLS=$(MLOPS_TOOLS)  MLOps tools to deploy'

# Infrastructure Targets
backend-preview:
	@bash scripts/bootstrap-terraform-backend.sh "$(ENV)"

init: ## Initialize Terraform
	@test -s infra/environments/$(ENV)/backend.hcl || { echo "Missing backend.hcl. Review make backend-preview ENV=$(ENV) first." >&2; exit 1; }
	terraform -chdir=infra/environments/$(ENV) init -input=false -backend-config=backend.hcl

plan: ## Plan Terraform changes
	cd infra/environments/$(ENV) && terraform plan

terraform-initial-plan: ## Generate an initial AWS plan from empty state in GitHub Actions only
	bash scripts/terraform-initial-plan.sh "$(ENV)"

apply: ## Apply Terraform changes
	cd infra/environments/$(ENV) && terraform apply

destroy: ## Destroy Terraform resources
	cd infra/environments/$(ENV) && terraform destroy

test: ## Run infrastructure tests (requires AWS credentials)
	@echo "WARNING: These tests run terraform apply against REAL AWS. Ensure you have cleanup configured."
	cd infra/modules/vpc/test && go test -v -timeout 30m
	cd infra/modules/eks/test && go test -v -timeout 45m
	cd infra/modules/s3/test && go test -v -timeout 20m
	cd infra/modules/ecr/test && go test -v -timeout 15m
	cd infra/modules/glue/test && go test -v -timeout 25m

test-terraform-plan: validate-terraform ## Compatibility alias for validation only; does not generate a plan

test-unit: ## Run unit tests only (faster)
	@echo "Running unit tests..."
	cd ml-platform && MPLBACKEND=Agg $(ML_PYTHON) -m pytest tests/ -v

.PHONY: demo-factory run-model serve-model test-products observe inspect-demo factory-preflight test-factory factory-cycle factory-metrics
demo-factory:
	@cd ml-platform && PYTHONPATH=.. GIT_COMMIT=$$(git rev-parse HEAD) MLFLOW_ENABLE_TELEMETRY=false \
		$(ML_PYTHON) -m scripts.factory.demo

run-model:
	@cd ml-platform && GIT_COMMIT=$$(git rev-parse HEAD) $(ML_PYTHON) -m src.cli step run-product \
		--spec "../products/$$NAME/model.yaml" --work-dir .cache/products

serve-model:
	@cd ml-platform && export MLFLOW_TRACKING_URI="sqlite:///$$PWD/.cache/products/mlflow.db" && \
		MLFLOW_REGISTRY_URI="$$MLFLOW_TRACKING_URI" $(ML_PYTHON) -m src.cli step serve \
		--model-name "$$NAME" --host 127.0.0.1 --port 8080

test-products:
	cd ml-platform && $(ML_PYTHON) -m pytest ../products/tests -q

observe:
	@python3 -m scripts.factory.observe

factory-preflight:
	@python3 -m scripts.factory.preflight --repo "$$(git remote get-url origin)"

factory-metrics:
	@python3 -m scripts.factory.metrics --repo "$$(git remote get-url origin)"

test-factory:
	@cd gitops && $(GITOPS_PYTHON) -I ../scripts/factory/check_gates.py --root ..
	@cd gitops && $(GITOPS_PYTHON) -m pytest tests/test_factory_*.py -q

factory-cycle: test-factory test-products
	@cd ml-platform && PYTHONPATH=.. GIT_COMMIT=$$(git rev-parse HEAD) MLFLOW_ENABLE_TELEMETRY=false \
		$(ML_PYTHON) -m scripts.factory.cycle

inspect-demo:
	@cd ml-platform && $(ML_PYTHON) -m src.cli step inspect-pump --asset DEMO-01 \
		--input ../products/pump-leak/requests.json --demo-index 1 --output .cache/products/demo.json
	@python3 -m scripts.factory.observe --reading ml-platform/.cache/products/demo.json

test-integration: ## Run integration tests
	@echo "Running integration tests..."
	@echo "Integration tests require AWS/EKS cluster. Skipping in local mode."

clean: ## Clean temporary files
	find . -name "*.tfplan" -delete
	find . -name "__pycache__" -type d -exec rm -rf {} +
	find . -name "*.pyc" -delete

# MLOps Stack Targets
mlops-install: ## Install MLOps stack
	@echo "Installing MLOps stack with tools: $(MLOPS_TOOLS)"
	ENVIRONMENT=$(ENV) CI_PROVIDER=$(CI_PROVIDER) MLOPS_TOOLS=$(MLOPS_TOOLS) ./scripts/setup-mlops-stack.sh install

mlops-uninstall: ## Uninstall MLOps stack
	@echo "Uninstalling MLOps stack..."
	./scripts/setup-mlops-stack.sh uninstall

mlops-status: ## Check MLOps stack status
	@echo "Checking MLOps stack status..."
	./scripts/setup-mlops-stack.sh status

mlops-mlflow-only: ## Install only MLflow
	MLOPS_TOOLS=mlflow $(MAKE) mlops-install

mlops-monitoring-only: ## Install only monitoring stack
	MLOPS_TOOLS=monitoring $(MAKE) mlops-install

mlops-core: ## Install core MLOps tools (MLflow + Monitoring)
	MLOPS_TOOLS=mlflow,monitoring $(MAKE) mlops-install

mlops-full: ## Install full MLOps stack (MLflow + Kubeflow + Monitoring)
	MLOPS_TOOLS=mlflow,kubeflow,monitoring $(MAKE) mlops-install

# CI/CD Setup Targets
setup-github: ## Setup GitHub Actions
	@echo "GitHub Actions configuration is already present in .github/workflows/"
	@echo "AWS access uses OIDC roles; no long-lived AWS keys are stored in GitHub."
	@echo "Configure variables in the GitHub environments:"
	@echo "  - terraform-plan-<env>: AWS_PLAN_ROLE_ARN, AWS_REGION (docs/terraform-ci.md)"
	@echo "  - <env>: AWS_ROLE_ARN, AWS_REGION (docs/architecture/platform-runtime-config.md)"
	@echo "Inactive GitLab, CircleCI and Jenkins configurations: ci-cd/future/README.md"

# Validation Targets
terraform-fmt-check: ## Check Terraform formatting without changing files
	terraform fmt -check -recursive infra/

validate-terraform: ## Validate Terraform configuration
	@echo "Validating Terraform configuration..."
	terraform -chdir=infra/environments/$(ENV) init -backend=false -input=false -no-color
	terraform -chdir=infra/environments/$(ENV) validate -no-color

platform-config: ## Create gitops/platform/aws.env from the example if it does not exist
	@test -f gitops/platform/aws.env || cp gitops/platform/aws.env.example gitops/platform/aws.env

validate-kubernetes: platform-config ## Validate Kubernetes manifests
	@echo "Validating Kubernetes manifests..."
	python3 gitops/scripts/validate_applications.py

validate-platform-config: platform-config ## Fail if AWS account/region placeholders are left unresolved in rendered overlays
	@for app in argo-workflows mlflow model-serving; do \
		for env in dev staging production; do \
			out=$$(kustomize build gitops/applications/apps/$$app/overlays/$$env) || exit 1; \
			if echo "$$out" | grep -qE 'AWS_ACCOUNT_ID|AWS_REGION|ACCOUNT_ID'; then \
				echo "Unresolved placeholder in $$app/$$env"; exit 1; \
			fi; \
			echo "$$app/$$env OK"; \
		done; \
	done

validate-python: ## Validate Python code
	@echo "Validating Python code..."
	cd ml-platform && poetry run flake8 src/ tests/
	cd ml-platform && poetry run black --check src/ tests/
	cd ml-platform && poetry run isort --check-only src/ tests/

validate-all: validate-terraform validate-kubernetes validate-platform-config validate-python ## Validate all configurations

# Development Targets
dev-setup: ## Setup development environment
	@echo "Setting up development environment..."
	cd ml-platform && poetry install -E dev
	cd gitops && poetry install --with test,dev
	$(eval MLP_VENV := $(shell cd ml-platform && poetry env info --path))
	"$(MLP_VENV)/bin/pre-commit" install
	@if [ ! -f .secrets.baseline ]; then \
		echo "Generating secrets baseline..."; \
		"$(MLP_VENV)/bin/detect-secrets" scan > .secrets.baseline; \
	fi

dev-format: ## Format code
	cd ml-platform && poetry run black src/ tests/
	cd ml-platform && poetry run isort src/ tests/

dev-lint: ## Lint code
	cd ml-platform && poetry run flake8 src/ tests/
	cd ml-platform && poetry run mypy src/

agents-sync: ## Generate Kiro/VS Code/Claude rules and MCP config from .agents/
	python3 scripts/sync-agent-config.py

agents-check: ## Check generated agent config is up to date
	python3 scripts/sync-agent-config.py --check

# Quick Start Targets
quickstart-dev: ## Quick start for development environment
	$(MAKE) init ENV=dev
	$(MAKE) apply ENV=dev
	$(MAKE) mlops-core ENV=dev

quickstart-prod: ## Quick start for production environment
	$(MAKE) init ENV=prod
	$(MAKE) plan ENV=prod
	@echo "Review the plan above, then run: make apply ENV=prod"
	@echo "After infrastructure is ready, run: make mlops-full ENV=prod"

# Monitoring Targets
logs-mlflow: ## View MLflow logs
	kubectl logs -f deployment/mlflow-server -n mlflow

logs-kserve: ## View KServe controller logs
	kubectl logs -f deployment/kserve-controller-manager -n kserve --all-containers=true || true

logs-kubeflow: ## View Kubeflow Pipelines logs
	kubectl logs -f deployment/ml-pipeline -n kubeflow --all-containers=true || true

port-forward-mlflow: ## Port forward MLflow UI
	@echo "MLflow UI will be available at http://localhost:5000"
	kubectl port-forward svc/mlflow-server 5000:5000 -n mlflow

port-forward-grafana: ## Port forward Grafana UI
	@echo "Grafana UI will be available at http://localhost:3000 (admin/admin123)"
	kubectl port-forward svc/grafana 3000:3000 -n monitoring

port-forward-kubeflow: ## Port forward Kubeflow UI
	@echo "Kubeflow UI will be available at http://localhost:8080"
	kubectl port-forward svc/ml-pipeline-ui 8080:80 -n kubeflow

# Backup and Restore
backup-mlflow: ## Back up MLflow PostgreSQL to S3 using the deployed CronJob
	ENV=$(ENV) bash scripts/mlflow-backup.sh backup

restore-mlflow: ## Restore BACKUP_KEY from S3 into a separate empty RESTORE_DATABASE
	ENV=$(ENV) BACKUP_KEY="$(BACKUP_KEY)" RESTORE_DATABASE="$(RESTORE_DATABASE)" bash scripts/mlflow-backup.sh restore

# Dev test window (dry-run unless EXECUTE=1)
.PHONY: test-dev-window window-foundation window-up window-down window-report

test-dev-window: platform-config
	cd gitops && $(GITOPS_PYTHON) -m pytest -q \
		tests/test_backend_bootstrap.py tests/test_terraform_initial_plan.py \
		tests/test_aws_window.py tests/test_gitops_bootstrap_scope.py tests/test_publish_ecr.py \
		tests/test_aws_security_baseline.py::test_images_are_scanned_before_they_reach_ecr \
		tests/test_platform_bootstrap.py::test_mlflow_server_matches_the_locked_client

window-foundation: ## Keep only the persistent dev foundation: KMS, S3, ECR, ECR publisher
	bash scripts/aws-window.sh foundation $(if $(filter 1,$(EXECUTE)),--execute)

window-up: ## Create the dev cluster and bootstrap Flux, ArgoCD and the dev applications
	bash scripts/aws-window.sh up $(if $(filter 1,$(EXECUTE)),--execute)

window-down: ## Remove applications and volumes, then the dev cluster and network
	bash scripts/aws-window.sh down $(if $(filter 1,$(EXECUTE)),--execute)

window-report: ## List billable leftovers of the dev test window (read-only)
	bash scripts/aws-window.sh report

# Documentation
docs: ## Generate documentation
	@echo "Generating documentation..."
	@echo "Infrastructure documentation available in docs/"
	@echo "MLOps recommendations available in docs/proposals/enterprise-recommendations.md"

.PHONY: e2e-kind-smoke e2e-kind-backup e2e-kind-chaos e2e-kind-serve e2e-kind-product e2e-kind-triage e2e-kind-bootstrap

e2e-kind-smoke: ## Run the training smoke on the GitHub Actions kind cluster
	bash scripts/e2e/kind-smoke.sh

e2e-kind-backup: ## Verify backup and restore on the GitHub Actions kind cluster
	bash scripts/e2e/kind-backup.sh

e2e-kind-chaos: ## Verify Litmus injection and cleanup on the GitHub Actions kind cluster
	bash scripts/e2e/kind-chaos.sh

e2e-kind-serve: ## Serve the champion with KServe and compare it with the registry on kind
	bash scripts/e2e/kind-serve.sh

e2e-kind-product: ## Verify pump-leak training, inference and observation on the GitHub Actions kind cluster
	bash scripts/e2e/kind-product.sh

e2e-kind-triage:
	bash scripts/e2e/kind-triage.sh

e2e-kind-bootstrap: ## Rehearse the dev Flux layers and ArgoCD applications on the GitHub Actions kind cluster
	bash scripts/e2e/kind-bootstrap.sh
