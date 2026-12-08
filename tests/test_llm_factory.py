import pytest

from app.adapters.llm.factory import build_chat_model
from app.core.config import Settings


def test_unknown_provider_fails_clearly():
    settings = Settings(_env_file=None, llm_provider="nope")
    with pytest.raises(ValueError):
        build_chat_model(settings)


def test_azure_without_settings_fails_clearly():
    settings = Settings(_env_file=None, llm_provider="azure")
    with pytest.raises(ValueError):
        build_chat_model(settings)


def test_azure_builds_a_model_without_network():
    settings = Settings(
        _env_file=None,
        llm_provider="azure",
        azure_openai_base_url="https://example.openai.azure.com/openai/v1/",
        azure_openai_api_key="fake",
        azure_openai_deployment="luna",
    )
    model = build_chat_model(settings)
    assert model.model_name == "luna"
    assert model.max_retries == settings.llm_max_retries  # rate limits are retried, not fatal
