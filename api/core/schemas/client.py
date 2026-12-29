from pydantic import BaseModel, Field, ConfigDict, field_validator
from typing import Optional, List
from datetime import datetime

def _clean_name(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    value = value.strip()
    if not value:
        raise ValueError("Name is required")
    return value


class ClientBase(BaseModel):
    name: str = Field(..., description="Client's full name")
    email: Optional[str] = Field(None, description="Client's email address (optional)")
    phone: Optional[str] = Field(None, description="Client's phone number")
    address: Optional[str] = Field(None, description="Client's address")
    company: Optional[str] = Field(None, description="Client's company name")
    preferred_currency: Optional[str] = Field(None, description="Client's preferred currency code")
    labels: Optional[List[str]] = Field(None, description="Client's labels")
    owner_user_id: Optional[int] = Field(None, description="Owner user ID")
    stage: Optional[str] = Field("active_client", description="Relationship stage")
    relationship_status: Optional[str] = Field("healthy", description="Relationship health status")
    source: Optional[str] = Field(None, description="Client acquisition source")
    last_contact_at: Optional[datetime] = Field(None, description="Last contact timestamp")
    next_follow_up_at: Optional[datetime] = Field(None, description="Next follow-up timestamp")

class ClientCreate(ClientBase):
    # Not on ClientBase: responses must still load clients saved with a blank name.
    _name = field_validator("name")(_clean_name)

class ClientUpdate(BaseModel):
    _name = field_validator("name")(_clean_name)

    name: Optional[str] = Field(None, description="Client's full name")
    email: Optional[str] = Field(None, description="Client's email address")
    phone: Optional[str] = Field(None, description="Client's phone number")
    address: Optional[str] = Field(None, description="Client's address")
    company: Optional[str] = Field(None, description="Client's company name")
    preferred_currency: Optional[str] = Field(None, description="Client's preferred currency code")
    labels: Optional[List[str]] = Field(None, description="Client's labels")
    owner_user_id: Optional[int] = Field(None, description="Owner user ID")
    stage: Optional[str] = Field(None, description="Relationship stage")
    relationship_status: Optional[str] = Field(None, description="Relationship health status")
    source: Optional[str] = Field(None, description="Client acquisition source")
    last_contact_at: Optional[datetime] = Field(None, description="Last contact timestamp")
    next_follow_up_at: Optional[datetime] = Field(None, description="Next follow-up timestamp")

class Client(ClientBase):
    id: int
    balance: float = Field(0.0, description="Current balance")
    paid_by_currency: dict[str, float] = Field(default_factory=dict)
    outstanding_by_currency: dict[str, float] = Field(default_factory=dict)
    paid_amount: float = Field(0.0, description="Deprecated: sums all currencies; use paid_by_currency")
    outstanding_balance: Optional[float] = Field(0.0, description="Deprecated: sums all currencies; use outstanding_by_currency")
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)

class PaginatedClients(BaseModel):
    items: List[Client]
    total: int
