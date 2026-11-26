from langchain_core.tools import tool


@tool
def get_service_owner(service: str) -> str:
    """Return the team that owns a service."""
    owners = {"orders-api": "checkout-team", "payments-api": "payments-team"}
    return owners.get(service, "unknown")


@tool
def get_current_version(service: str) -> str:
    """Return the currently deployed version of a service."""
    versions = {"orders-api": "v2.3.0", "payments-api": "v1.4.2"}
    return versions.get(service, "unknown")
