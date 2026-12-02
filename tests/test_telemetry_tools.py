import json

from app.tools.telemetry_tools import make_telemetry_tools


class FakeReader:
    def get_logs(self, service, limit=30):
        return [{"service": service, "limit": limit}]

    def get_metrics(self, service):
        return {"service": service}

    def get_deploys(self, service):
        return []


def test_tools_call_the_reader_and_return_json_text():
    tools = {t.name: t for t in make_telemetry_tools(FakeReader())}
    assert set(tools) == {"get_logs", "get_metrics", "get_deploys"}
    out = tools["get_logs"].invoke({"service": "orders-api", "limit": 2})
    assert json.loads(out) == [{"service": "orders-api", "limit": 2}]
