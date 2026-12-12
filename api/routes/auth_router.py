"""Inicio de sesión y administración de usuarios."""

import time
from collections import defaultdict, deque
from typing import List

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field

from api.deps import AdminOnly, CurrentUser
from models.user import User, UserCreate, UserPublic
from utils.security import DUMMY_HASH, create_access_token, hash_password, verify_password

router = APIRouter()

# Límite de intentos fallidos por usuario+IP para frenar ataques de fuerza bruta.
MAX_FAILED_ATTEMPTS = 5
LOCK_SECONDS = 15 * 60
_failed: dict[str, deque] = defaultdict(deque)


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=60)
    password: str = Field(min_length=1, max_length=128)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserPublic


def to_public(user: User) -> UserPublic:
    return UserPublic(
        id=str(user.id),
        username=user.username,
        full_name=user.full_name,
        role=user.role,
        active=user.active,
    )


def _attempt_key(request: Request, username: str) -> str:
    host = request.client.host if request.client else "?"
    return f"{username.lower()}|{host}"


def _is_locked(key: str) -> bool:
    attempts = _failed[key]
    now = time.monotonic()
    while attempts and now - attempts[0] > LOCK_SECONDS:
        attempts.popleft()
    return len(attempts) >= MAX_FAILED_ATTEMPTS


@router.post("/login", response_model=TokenResponse)
async def login(data: LoginRequest, request: Request):
    key = _attempt_key(request, data.username)
    if _is_locked(key):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Demasiados intentos fallidos. Intenta de nuevo en 15 minutos.",
        )

    user = await User.find_one(User.username == data.username.lower())
    password_ok = verify_password(data.password, user.password_hash if user else DUMMY_HASH)
    if not user or not user.active or not password_ok:
        _failed[key].append(time.monotonic())
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Usuario o contraseña incorrectos",
        )

    _failed.pop(key, None)
    token, expires_in = create_access_token(str(user.id), user.role)
    return TokenResponse(access_token=token, expires_in=expires_in, user=to_public(user))


@router.get("/me", response_model=UserPublic)
async def me(user: CurrentUser):
    return to_public(user)


@router.get("/users", response_model=List[UserPublic], dependencies=[AdminOnly])
async def list_users():
    return [to_public(u) for u in await User.find_all().sort("username").to_list()]


@router.post(
    "/users",
    response_model=UserPublic,
    status_code=status.HTTP_201_CREATED,
    dependencies=[AdminOnly],
)
async def create_user(data: UserCreate):
    username = data.username.lower()
    if await User.find_one(User.username == username):
        raise HTTPException(status_code=409, detail="Ese usuario ya existe")
    user = User(
        username=username,
        full_name=data.full_name,
        password_hash=hash_password(data.password),
        role=data.role,
    )
    await user.insert()
    return to_public(user)
