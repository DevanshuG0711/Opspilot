# OpsPilot: one image for the api, the worker and the watcher; the command picks the role.
#   docker build -t opspilot:local .        (compose.yaml does this for you)
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app
WORKDIR /app

# Dependencies first, from the lock file (R4d): exact versions + hashes, so every build installs
# the same packages and a tampered download is refused. Rebuilt only when the lock changes.
# pyproject.toml stays the list we edit; regenerate the lock after changing it (see ci.yml).
COPY requirements.lock .
RUN pip install --require-hashes -r requirements.lock

COPY app ./app
COPY scripts ./scripts
COPY data ./data

# Not root: the code (owned by root) cannot be changed by the running app, even if it is attacked.
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin opspilot
USER 10001

EXPOSE 8000
CMD ["python", "scripts/api.py", "--host", "0.0.0.0"]
