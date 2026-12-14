"""Who may use OpsPilot's web page and API (R3b)."""

from enum import StrEnum

from pydantic import BaseModel


class Role(StrEnum):
    VIEWER = "viewer"  # reads incidents, reports and decisions
    APPROVER = "approver"  # also approves or rejects proposed actions


class User(BaseModel):
    username: str
    role: Role
    password_hash: str  # never the password itself
