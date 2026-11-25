from app.agents.alert_router import build_graph


def test_database_alert_goes_to_database_check():
    app = build_graph()
    result = app.invoke({"alert": "DB is very slow"})
    assert result["category"] == "database"
    assert result["report"] == "DB connection pool is full"


def test_unknown_alert_is_escalated():
    app = build_graph()
    result = app.invoke({"alert": "Disk is full"})
    assert result["category"] == "other"
    assert "human" in result["report"]