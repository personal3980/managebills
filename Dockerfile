FROM python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
# Install once and remove compilers in the same layer. A second copy of the
# entire virtual environment would consume additional build storage on EC2.
RUN apt-get update && apt-get install -y --no-install-recommends \
    default-mysql-client libmariadb3 libgomp1 fonts-unifont \
    build-essential default-libmysqlclient-dev pkg-config \
    && python -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir --no-compile --require-hashes -r requirements.txt \
    && apt-get purge -y --auto-remove build-essential default-libmysqlclient-dev pkg-config \
    && rm -rf /var/lib/apt/lists/* \
    && /opt/venv/bin/pip check \
    && /opt/venv/bin/python -c 'import MySQLdb, av, chromadb' \
    && useradd --create-home --uid 10001 bills \
    && mkdir -p /app/var/chroma /app/var/backups \
    && chown -R bills:bills /app/var
COPY manage.py .
COPY config/ config/
COPY ledger/ ledger/
COPY static/ static/
COPY templates/ templates/
COPY docker/ /app/docker/
USER bills
EXPOSE 8000
CMD ["sh", "/app/docker/start.sh"]
