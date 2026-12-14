"""Esquemas de usuario, autenticación y bitácora."""

import uuid
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from models.common import LocalDateTime, Schema

Role = Literal["admin", "planner", "viewer"]


class UserPublic(Schema):
    """Datos del usuario que se pueden devolver por la API."""

    id: str
    username: str
    full_name: str
    role: Role
    active: bool

    @classmethod
    def from_row(cls, row) -> "UserPublic":
        return cls(id=str(row.id), username=row.username, full_name=row.full_name,
                   role=row.role, active=row.active)


class UserCreate(BaseModel):
    username: str = Field(min_length=3, max_length=60, pattern=r"^[a-zA-Z0-9_.@-]+$")
    full_name: str = Field(default="", max_length=120)
    password: str = Field(min_length=8, max_length=128)
    role: Role = "planner"


class AuditEntry(Schema):
    """Un registro de la bitácora."""

    at: LocalDateTime
    user_id: Optional[uuid.UUID] = None
    username: str
    action: str
    entity: str
    entity_id: str
    details: dict[str, Any] = Field(default_factory=dict)
