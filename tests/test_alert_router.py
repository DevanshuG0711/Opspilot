from app.agents.alert_router import build_graph
from app.domain.alerts import AlertCategory, AlertClassification


def fake_classifier(category: AlertCategory):
    def classify_alert(alert: str) -> AlertClassification:
        return AlertClassification(category=category, reason="fake")

    return classify_alert


def test_database_alert_goes_to_database_check():
    app = build_graph(fake_classifier(AlertCategory.DATABASE))
    result = app.invoke({"alert": "anything"})
    assert result["category"] == "database"
    assert "DB" in result["report"]


def test_deployment_alert_goes_to_deployment_check():
    app = build_graph(fake_classifier(AlertCategory.DEPLOYMENT))
    result = app.invoke({"alert": "anything"})
    assert "rollback" in result["report"]


def test_unknown_alert_is_escalated():
    app = build_graph(fake_classifier(AlertCategory.UNKNOWN))
    result = app.invoke({"alert": "anything"})
    assert "human" in result["report"]
