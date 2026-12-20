from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # env_ignore_empty: containers get unset values as "" (compose); treat them as not set
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_ignore_empty=True)

    app_env: str = "dev"
    llm_provider: str = "groq"
    llm_max_retries: int = 6  # retries 429 rate limits / 5xx with growing waits
    groq_api_key: SecretStr | None = None
    groq_model: str = "openai/gpt-oss-120b"
    azure_openai_base_url: str | None = None
    azure_openai_api_key: SecretStr | None = None
    azure_openai_deployment: str | None = None
    cosmos_endpoint: str | None = None
    cosmos_key: SecretStr | None = None
    cosmos_database: str = "opspilot"
    azure_openai_embedding_deployment: str | None = None
    database_url: SecretStr | None = None  # holds the DB password, so keep it secret
    # Fake services send telemetry here (R1a). Not a password, but it lets anyone write data in.
    applicationinsights_connection_string: SecretStr | None = None
    # OpsPilot reads App Insights with KQL (R1b): App Insights > JSON View > Resource ID.
    # Not a secret: access is controlled by Entra ID roles (your sign-in / Managed Identity).
    appinsights_resource_id: str | None = None
    # Only if browser sign-in picks the wrong directory: Entra ID > Overview > Tenant ID.
    azure_tenant_id: str | None = None
    # R3: signs login tokens (JWT). Long random text: whoever holds it can mint any token.
    jwt_secret: SecretStr | None = None
    # R3: Logic App "When a HTTP request is received" URL; its sig= part is an access key.
    logic_app_url: SecretStr | None = None
    # R3: where people open OpsPilot's web page (the link in emails).
    public_base_url: str | None = None  # None -> http://127.0.0.1:8000
    # R4c: where the fake services run. "local" = processes on this laptop (deploys from the
    # scenario file); "containerapps" = Azure (deploy history and actions via revisions).
    platform: str = "local"
    azure_subscription_id: str | None = None  # not a secret: access comes from roles
    container_apps_resource_group: str | None = None
    # R5e: the customer's code on GitHub, "owner/name"; a tag <service>-<version> per release.
    # Unset: the local folders in data/customer_code. Not a secret.
    code_repo: str | None = None
    # Fine-grained token: that ONE repository, Contents read-only. Not needed for a public repo.
    github_token: SecretStr | None = None
    # R6e: a SECOND token, only for opening pull requests: that ONE repository, Contents +
    # Pull requests read and write. Only the fix graph's last node uses it, after approval.
    github_write_token: SecretStr | None = None
    # R7d: token for GitHub Actions pipeline-failure handling (Actions: read; write only when
    # re-running flaky jobs with --rerun). Separate from the Contents read/write tokens.
    github_actions_token: SecretStr | None = None


def get_settings() -> Settings:
    return Settings()
