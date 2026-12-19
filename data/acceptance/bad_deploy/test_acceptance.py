import importlib


def test_default_pool_size_fits_peak_traffic(monkeypatch):
    monkeypatch.delenv("DB_POOL_SIZE", raising=False)
    from app import config

    importlib.reload(config)  # read the default, not whatever the environment says
    assert config.DB_POOL_SIZE >= 20
