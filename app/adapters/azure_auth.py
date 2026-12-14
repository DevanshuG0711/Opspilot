"""Azure login for reading App Insights. Which one depends on where OpsPilot runs:

- Scripts on this laptop: your browser opens once, then the token is kept in an encrypted cache
  (Windows DPAPI: only your Windows user can read it), so later runs sign in silently.
- Containers on this laptop (R4a): a service principal (AZURE_CLIENT_ID/SECRET/TENANT_ID) that
  may only read the one App Insights resource. A container cannot open a browser.
- Azure Container Apps (R4b): the app's managed identity. No secret exists at all.
Callers only ever see a TokenCredential.
"""

import os
from pathlib import Path

# Who signed in last (username + tenant, no token): lets the next run reuse the cached login.
AUTH_RECORD = Path.home() / ".opspilot" / "azure_auth_record.json"
LOG_ANALYTICS_SCOPE = "https://api.loganalytics.io/.default"


def build_credential(tenant_id: str | None = None):
    from azure.identity import EnvironmentCredential, ManagedIdentityCredential

    if os.getenv("AZURE_CLIENT_SECRET"):
        return (
            EnvironmentCredential()
        )  # reads AZURE_TENANT_ID, AZURE_CLIENT_ID, AZURE_CLIENT_SECRET
    if os.getenv("IDENTITY_ENDPOINT"):  # set by Azure when the app has a managed identity
        return ManagedIdentityCredential(client_id=os.getenv("AZURE_CLIENT_ID"))
    if os.getenv("OPSPILOT_NO_BROWSER"):  # set in containers: fail now, not after a 5 min wait
        raise RuntimeError(
            "no Azure sign-in for this container: set AZURE_CLIENT_ID, AZURE_CLIENT_SECRET and "
            "AZURE_TENANT_ID in .env (service principal), or give the app a managed identity"
        )
    return browser_credential(tenant_id)


def browser_credential(tenant_id: str | None = None):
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
