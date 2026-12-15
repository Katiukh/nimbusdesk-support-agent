from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


ServiceID = Literal["upload", "auth", "search"]
Priority = Literal["P1", "P2", "P3"]


class Account(BaseModel):
    tenant_id: str
    name: str
    plan: str
    region: str
    storage_used_gib: float
    storage_limit_gib: float


class ServiceStatus(BaseModel):
    service_id: ServiceID
    region: str
    status: Literal["operational", "degraded", "outage"]
    incident_id: str | None
    description: str


class Ticket(BaseModel):
    ticket_id: str
    user_id: str
    tenant_id: str
    service_id: ServiceID
    subject: str
    description: str
    priority: Priority
    status: str


class CreateTicket(BaseModel):
    model_config = ConfigDict(extra="forbid")

    proposal_id: str = Field(min_length=1, max_length=128)