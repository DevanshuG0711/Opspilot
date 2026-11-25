from app.core.config import Settings


def test_defaults_without_env_file():
    settings = Settings(_env_file=None)
    assert settings.app_env == "dev"
    assert settings.llm_provider == "groq"
