"""Inicio de sesión (/v1/auth), usuarios (/v1/users) y bitácora (/v1/audit)."""

from datetime import timedelta
from typing import List, Optional

from fastapi import APIRouter, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select

from api.deps import Admin, CurrentUser
from config.database import SessionLocal, Session
from db.tables import LoginAttemptRow, UserRow
from models.user import AuditEntry, UserCreate, UserPublic
from services import audit
from utils import timez
from utils.security import DUMMY_HASH, create_access_token, hash_password, verify_password

router = APIRouter()
users = APIRouter()
audit_log = APIRouter()

# Límite de intentos fallidos por usuario+IP para frenar ataques de fuerza bruta.
# Se guardan en la base de datos: valen igual con varios procesos o servidores.
MAX_FAILED_ATTEMPTS = 5
LOCK_SECONDS = 15 * 60


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=60)
    password: str = Field(min_length=1, max_length=128)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserPublic


def _attempt_key(request: Request, username: str) -> str:
    host = request.client.host if request.client else "?"
    return f"{username.lower()}|{host}"[:200]


async def _recent_failures(db: Session, key: str) -> int:
    since = timez.now() - timedelta(seconds=LOCK_SECONDS)
    stmt = select(func.count()).select_from(LoginAttemptRow).where(
        LoginAttemptRow.key == key, LoginAttemptRow.at > since
    )
    return await db.scalar(stmt) or 0


async def _record_failure(key: str) -> None:
    """El intento fallido se guarda en su propia transacción, porque la de la
    petición se deshace al responder con error."""
    async with SessionLocal() as session, session.begin():
        session.add(LoginAttemptRow(key=key))
        # Limpieza: los intentos viejos ya no sirven.
        old = timez.now() - timedelta(days=1)
        await session.execute(delete(LoginAttemptRow).where(LoginAttemptRow.at < old))


@router.post("/login", response_model=TokenResponse)
async def login(db: Session, data: LoginRequest, request: Request):
    key = _attempt_key(request, data.username)
    if await _recent_failures(db, key) >= MAX_FAILED_ATTEMPTS:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Demasiados intentos fallidos. Intenta de nuevo en 15 minutos.",
        )

    user = await db.scalar(select(UserRow).where(UserRow.username == data.username.lower()))
    password_ok = verify_password(data.password, user.password_hash if user else DUMMY_HASH)
    if not user or not user.active or not password_ok:
        await _record_failure(key)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Usuario o contraseña incorrectos",
        )

    await db.execute(delete(LoginAttemptRow).where(LoginAttemptRow.key == key))
    token, expires_in = create_access_token(str(user.id), user.role)
    return TokenResponse(access_token=token, expires_in=expires_in,
                         user=UserPublic.from_row(user))


@router.get("/me", response_model=UserPublic)
async def me(user: CurrentUser):
    return UserPublic.from_row(user)


@users.get("", response_model=List[UserPublic])
async def list_users(db: Session, _admin: Admin):
    rows = (await db.scalars(select(UserRow).order_by(UserRow.username))).all()
    return [UserPublic.from_row(u) for u in rows]


@users.post("", response_model=UserPublic, status_code=status.HTTP_201_CREATED)
async def create_user(db: Session, admin: Admin, data: UserCreate):
    username = data.username.lower()
    if await db.scalar(select(UserRow).where(UserRow.username == username)):
        raise HTTPException(status_code=409, detail="Ese usuario ya existe")
    user = UserRow(
        username=username,
        full_name=data.full_name,
        password_hash=hash_password(data.password),
        role=data.role,
        active=True,
    )
    db.add(user)
    await db.flush()
    audit.record(db, admin, "crear", "usuario", user.id, username=username, role=data.role)
    return UserPublic.from_row(user)


@audit_log.get("", response_model=List[AuditEntry])
async def list_audit(
    db: Session,
    _admin: Admin,
    limit: int = Query(100, ge=1, le=500),
    entity: Optional[str] = Query(None, max_length=40),
    entity_id: Optional[str] = Query(None, max_length=120),
):
    """Bitácora de cambios, lo más reciente primero (solo administradores)."""
    return await audit.recent(db, limit, entity, entity_id)
