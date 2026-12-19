import pytest

from app import config, order_cache


class FakeRedis:
    def __init__(self):
        self.data = {}

    def set(self, key, value, ex=None):
        self.data[key] = value

    def get(self, key):
        return self.data.get(key)


@pytest.fixture
def redis_server(monkeypatch):
    server = FakeRedis()
    monkeypatch.setattr(config, "ORDER_CACHE_URL", "redis://cache.test:6379/0")
    monkeypatch.setattr(order_cache.redis.Redis, "from_url", lambda url: server)
    return server


def test_an_order_is_remembered_and_found(redis_server):
    order_cache.remember({"order_id": "ord-1", "status": "created"})
    assert order_cache.lookup("ord-1") == {"order_id": "ord-1", "status": "created"}
    assert order_cache.lookup("ord-2") is None


def test_a_missing_cache_url_is_reported(monkeypatch):
    monkeypatch.setattr(config, "ORDER_CACHE_URL", None)
    with pytest.raises(order_cache.CacheMisconfigured):
        order_cache.lookup("ord-1")
