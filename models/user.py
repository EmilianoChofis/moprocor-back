"""Modelo de usuario para la autenticación."""

from datetime import datetime
from typing import Literal

from beanie import Document, Indexed
from pydantic import BaseModel, Field

Role = Literal["admin", "planner", "viewer"]


class User(Document):
    """Usuario del sistema. La contraseña se guarda solo como hash bcrypt."""

    username: Indexed(str, unique=True)  # type: ignore[valid-type]
    full_name: str = ""
    password_hash: str
    role: Role = "planner"
    active: bool = True
    created_at: datetime = Field(default_factory=datetime.now)

    class Settings:
        name = "users"


class UserPublic(BaseModel):
    """Datos del usuario que se pueden devolver por la API."""

    id: str
    username: str
    full_name: str
    role: Role
    active: bool


class UserCreate(BaseModel):
    username: str = Field(min_length=3, max_length=60, pattern=r"^[a-zA-Z0-9_.@-]+$")
    full_name: str = Field(default="", max_length=120)
    password: str = Field(min_length=8, max_length=128)
    role: Role = "planner"
