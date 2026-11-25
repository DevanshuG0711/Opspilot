from enum import StrEnum

from pydantic import BaseModel, Field


class AlertCategory(StrEnum):
    DATABASE = "database"
    NETWORK = "network"
    DEPLOYMENT = "deployment"
    RESOURCE = "resource"
    UNKNOWN = "unknown"


class AlertClassification(BaseModel):
    category: AlertCategory
    reason: str = Field(description="One short sentence explaining the choice")
