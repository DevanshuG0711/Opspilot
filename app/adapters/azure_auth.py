"""Azure login for reading App Insights: no keys, no Azure CLI.

First run: your browser opens once and you sign in. The token is then kept in an encrypted cache
(Windows DPAPI: only your Windows user can read it), so later runs sign in silently.
R4 (on Azure): swap this for ManagedIdentityCredential; callers only see a TokenCredential.
"""

from pathlib import Path

# Who signed in last (username + tenant, no token): lets the next run reuse the cached login.
AUTH_RECORD = Path.home() / ".opspilot" / "azure_auth_record.json"
LOG_ANALYTICS_SCOPE = "https://api.loganalytics.io/.default"


def build_credential(tenant_id: str | None = None):
    from azure.identity import (
        AuthenticationRecord,
        InteractiveBrowserCredential,
        TokenCachePersistenceOptions,
    )

    options = {"cache_persistence_options": TokenCachePersistenceOptions(name="opspilot")}
    if tenant_id:
        options["tenant_id"] = tenant_id
    if AUTH_RECORD.exists():
        record = AuthenticationRecord.deserialize(AUTH_RECORD.read_text(encoding="utf-8"))
        # A record from another directory (e.g. the company account) would give the wrong
        # token again: ignore it and sign in fresh.
        if not tenant_id or record.tenant_id == tenant_id:
            return InteractiveBrowserCredential(authentication_record=record, **options)

    credential = InteractiveBrowserCredential(**options)
    record = credential.authenticate(scopes=[LOG_ANALYTICS_SCOPE])  # opens the browser once
    AUTH_RECORD.parent.mkdir(parents=True, exist_ok=True)
    AUTH_RECORD.write_text(record.serialize(), encoding="utf-8")
    return credential
