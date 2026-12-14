# The fake services (orders-api, payments-api): "the customer's app" that OpsPilot watches.
# Its own small image: it shares no code with OpsPilot and needs none of its libraries.
#   build context = repo root: docker build -f fake_services/Dockerfile -t opspilot-fake-services:local .
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/srv \
    LOG_DIR=/tmp/logs
WORKDIR /srv

RUN pip install fastapi uvicorn httpx azure-monitor-opentelemetry \
    opentelemetry-instrumentation-fastapi opentelemetry-instrumentation-httpx

COPY fake_services ./fake_services

RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin app
USER 10001

# compose.yaml picks the service: fake_services.orders_api.main:app or payments_api
CMD ["uvicorn", "fake_services.orders_api.main:app", "--host", "0.0.0.0", "--port", "8001"]
