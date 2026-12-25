FROM python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2 AS build
WORKDIR /build
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential default-libmysqlclient-dev pkg-config \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir --require-hashes -r requirements.txt \
    && /opt/venv/bin/pip check

FROM python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends \
    default-mysql-client libmariadb3 libgomp1 fonts-unifont \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 bills \
    && mkdir -p /app/var/chroma /app/var/backups \
    && chown -R bills:bills /app/var
COPY --from=build /opt/venv /opt/venv
COPY manage.py .
COPY config/ config/
COPY ledger/ ledger/
COPY static/ static/
COPY templates/ templates/
COPY docker/ /app/docker/
USER bills
EXPOSE 8000
CMD ["sh", "/app/docker/start.sh"]
