"""Hash de contraseñas y tokens JWT."""

from datetime import datetime, timedelta, timezone

import bcrypt
import jwt

from config.settings import settings


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
    except ValueError:
        return False


# Hash fijo para comparar cuando el usuario no existe, y así tardar lo mismo
# que con un usuario real (evita adivinar usuarios por tiempo de respuesta).
DUMMY_HASH = hash_password("dummy-password-for-timing")


def create_access_token(user_id: str, role: str) -> tuple[str, int]:
    """Devuelve el token y su duración en segundos."""
    expires_in = settings.jwt_expire_minutes * 60
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user_id,
        "role": role,
        "iat": now,
        "exp": now + timedelta(seconds=expires_in),
    }
    token = jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)
    return token, expires_in


def decode_access_token(token: str) -> dict:
    """Lanza ``jwt.PyJWTError`` si el token es inválido o expiró."""
    return jwt.decode(
        token,
        settings.jwt_secret,
        algorithms=[settings.jwt_algorithm],
        options={"require": ["sub", "exp"]},
    )
