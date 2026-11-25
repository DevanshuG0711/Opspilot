from app.adapters.llm.factory import build_chat_model

from app.agents.alert_router import build_graph
from app.agents.classifier import make_llm_classifier
from app.core.config import get_settings

settings = get_settings()
model = build_chat_model(settings)
print("provider:", settings.llm_provider, "| model:", getattr(model, "model_name", "?"))
app = build_graph(make_llm_classifier(model))

alerts = [
    "orders-api: connection pool exhausted, 500 errors rising",
    "payments-api: p95 latency jumped right after deploy v1.4.2",
    "disk usage at 97% on worker-3",
]

for alert in alerts:
    result = app.invoke({"alert": alert})
    print(alert, "->", result["category"], "|", result["report"])
