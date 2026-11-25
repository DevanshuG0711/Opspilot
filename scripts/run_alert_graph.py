from langchain_groq import ChatGroq

from app.agents.alert_router import build_graph
from app.agents.classifier import make_llm_classifier
from app.core.config import get_settings

settings = get_settings()
model = ChatGroq(model=settings.groq_model, api_key=settings.groq_api_key, temperature=0)
app = build_graph(make_llm_classifier(model))

alerts = [
    "orders-api: connection pool exhausted, 500 errors rising",
    "payments-api: p95 latency jumped right after deploy v1.4.2",
    "disk usage at 97% on worker-3",
]

for alert in alerts:
    result = app.invoke({"alert": alert})
    print(alert, "->", result["category"], "|", result["report"])
