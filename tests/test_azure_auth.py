import pytest
from azure.identity import EnvironmentCredential, ManagedIdentityCredential

from app.adapters import azure_auth

FAKE = "00000000-0000-0000-0000-000000000000"


def test_containers_on_the_laptop_use_the_service_principal(monkeypatch):
    monkeypatch.setenv("AZURE_TENANT_ID", FAKE)
    monkeypatch.setenv("AZURE_CLIENT_ID", FAKE)
    monkeypatch.setenv("AZURE_CLIENT_SECRET", "not-a-real-secret")
    assert isinstance(azure_auth.build_credential(FAKE), EnvironmentCredential)


def test_azure_container_apps_use_the_managed_identity(monkeypatch):
    monkeypatch.delenv("AZURE_CLIENT_SECRET", raising=False)
    monkeypatch.setenv("IDENTITY_ENDPOINT", "http://localhost:42356/msi/token")
    monkeypatch.setenv("IDENTITY_HEADER", "fake")
    assert isinstance(azure_auth.build_credential(FAKE), ManagedIdentityCredential)


def test_a_container_without_an_identity_fails_at_once(monkeypatch):
    monkeypatch.delenv("AZURE_CLIENT_SECRET", raising=False)
    monkeypatch.delenv("IDENTITY_ENDPOINT", raising=False)
    monkeypatch.setenv("OPSPILOT_NO_BROWSER", "1")
    with pytest.raises(RuntimeError, match="service principal"):
        azure_auth.build_credential(FAKE)


def test_laptop_scripts_keep_the_browser_sign_in(monkeypatch):
    monkeypatch.delenv("OPSPILOT_NO_BROWSER", raising=False)
    monkeypatch.delenv("AZURE_CLIENT_SECRET", raising=False)
    monkeypatch.delenv("IDENTITY_ENDPOINT", raising=False)
    monkeypatch.setattr(azure_auth, "browser_credential", lambda tenant: ("browser", tenant))
    assert azure_auth.build_credential(FAKE) == ("browser", FAKE)
