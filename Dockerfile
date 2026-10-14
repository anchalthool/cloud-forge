# syntax=docker/dockerfile:1
FROM python:3.12-slim

ARG TERRAFORM_VERSION=1.12.2
ARG TARGETARCH=amd64

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update \
 && apt-get install -y --no-install-recommends curl unzip ca-certificates \
 && rm -rf /var/lib/apt/lists/*

# Terraform, with checksum verification
RUN set -eux; \
    base="https://releases.hashicorp.com/terraform/${TERRAFORM_VERSION}"; \
    zip="terraform_${TERRAFORM_VERSION}_linux_${TARGETARCH}.zip"; \
    curl -fsSLO "${base}/${zip}"; \
    curl -fsSL "${base}/terraform_${TERRAFORM_VERSION}_SHA256SUMS" | grep " ${zip}\$" | sha256sum -c -; \
    unzip "${zip}" -d /usr/local/bin; \
    rm "${zip}"; \
    terraform version

WORKDIR /app

# Checkov in its own venv so its pins can't conflict with the app's
COPY requirements-tools.txt .
RUN python -m venv /opt/checkov \
 && /opt/checkov/bin/pip install -r requirements-tools.txt \
 && ln -s /opt/checkov/bin/checkov /usr/local/bin/checkov

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .

RUN useradd --create-home --uid 10001 cloudforge \
 && mkdir -p /app/data && chown -R cloudforge /app/data
USER cloudforge

VOLUME ["/app/data"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s CMD curl -fsS http://localhost:8000/health || exit 1

# Single worker on purpose: plan/deploy jobs run in-process (see README, "Limitations").
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
