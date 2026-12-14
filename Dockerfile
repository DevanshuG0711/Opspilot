# OpsPilot: one image for the api, the worker and the watcher; the command picks the role.
#   docker build -t opspilot:local .        (compose.yaml does this for you)
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app
WORKDIR /app

# Dependencies first, read from pyproject.toml (the one list we keep). This slow layer is
# rebuilt only when pyproject.toml changes, not on every code change.
COPY pyproject.toml .
RUN python -c "import tomllib; d = tomllib.load(open('pyproject.toml', 'rb')); print('\n'.join(d['project']['dependencies']))" > /tmp/requirements.txt \
    && pip install -r /tmp/requirements.txt

COPY app ./app
COPY scripts ./scripts
COPY data ./data

# Not root: the code (owned by root) cannot be changed by the running app, even if it is attacked.
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin opspilot
USER 10001

EXPOSE 8000
CMD ["python", "scripts/api.py", "--host", "0.0.0.0"]
