"""Dependencias de FastAPI: usuario autenticado y control de roles."""

import uuid
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from config.database import Session
from db.tables import UserRow
from utils.security import decode_access_token

_bearer = HTTPBearer(auto_error=False)

_UNAUTHORIZED = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="No autenticado o sesión expirada",
    headers={"WWW-Authenticate": "Bearer"},
)


async def get_current_user(
    db: Session,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> UserRow:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise _UNAUTHORIZED
    try:
        payload = decode_access_token(credentials.credentials)
        user_id = uuid.UUID(payload["sub"])
    except (jwt.PyJWTError, KeyError, ValueError, TypeError):
        raise _UNAUTHORIZED from None
    user = await db.get(UserRow, user_id)
    if user is None or not user.active:
        raise _UNAUTHORIZED
    return user


CurrentUser = Annotated[UserRow, Depends(get_current_user)]


def require_roles(*roles: str):
    """Permite el acceso solo a usuarios con alguno de los roles dados."""

    async def checker(user: CurrentUser) -> UserRow:
        if user.role not in roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="No tienes permiso para esta acción",
            )
        return user

    return checker


# Quién puede modificar datos: administradores y planeadores.
Editor = Annotated[UserRow, Depends(require_roles("admin", "planner"))]
Admin = Annotated[UserRow, Depends(require_roles("admin"))]
