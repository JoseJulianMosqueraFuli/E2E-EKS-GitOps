FROM python:3.14.11-slim-bookworm AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN python -m pip install --no-cache-dir "setuptools==80.10.2"

FROM base AS builder

ARG POETRY_VERSION=2.5.1

RUN python -m venv /opt/poetry \
    && /opt/poetry/bin/pip install "poetry==${POETRY_VERSION}" \
    && python -m venv /opt/venv \
    && /opt/venv/bin/python -m pip install --no-cache-dir "setuptools==80.10.2"

ENV VIRTUAL_ENV=/opt/venv \
    PATH=/opt/venv/bin:$PATH \
    POETRY_NO_INTERACTION=1

WORKDIR /build
COPY pyproject.toml poetry.lock README.md ./
RUN /opt/poetry/bin/poetry check --lock \
    && /opt/poetry/bin/poetry install --only main --no-root

FROM builder AS test

RUN /opt/poetry/bin/poetry install --no-root -E dev
COPY src ./src
COPY tests ./tests
COPY feature_repo/feature_store.yaml feature_repo/feature_definitions.py ./feature_repo/
RUN python -m pytest tests -q -p no:cacheprovider

FROM base AS runtime

ARG GIT_COMMIT=unknown
ARG IMAGE_REF=mlops-platform

RUN apt-get update && apt-get upgrade -y && apt-get install -y --no-install-recommends postgresql-client-15 \
    && rm -rf /var/lib/apt/lists/*

RUN useradd --uid 8737 --gid 0 --home-dir /tmp --no-create-home --shell /usr/sbin/nologin mlops

COPY --from=builder /opt/venv /opt/venv
RUN python -m pip uninstall -y pip \
    && /opt/venv/bin/python -m pip uninstall -y pip
COPY src /app/src

ENV PATH=/opt/venv/bin:$PATH \
    PYTHONPATH=/app \
    HOME=/tmp \
    MPLCONFIGDIR=/tmp \
    GIT_COMMIT=${GIT_COMMIT} \
    IMAGE_REF=${IMAGE_REF}

RUN python -m src.cli step --help > /dev/null

WORKDIR /tmp
USER 8737

ENTRYPOINT ["python", "-m", "src.cli"]
CMD ["--help"]
