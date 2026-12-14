"""
Crea o actualiza un usuario.

Uso:
    python -m scripts.create_user <usuario> [--role admin|planner|viewer] [--name "Nombre"]

La contraseña se pide por consola (no queda en el historial de comandos).
"""

import argparse
import asyncio
import getpass
import sys

from sqlalchemy import select

from config.database import SessionLocal, engine
from db.tables import UserRow
from services import audit
from utils.security import hash_password


async def save_user(username: str, password: str, role: str, name: str) -> bool:
    """Crea o actualiza el usuario. Devuelve True si lo creó."""
    async with SessionLocal() as db, db.begin():
        user = await db.scalar(select(UserRow).where(UserRow.username == username))
        created = user is None
        if created:
            user = UserRow(username=username, full_name=name, role=role, active=True,
                           password_hash=hash_password(password))
            db.add(user)
        else:
            user.password_hash = hash_password(password)
            user.role = role
            user.full_name = name or user.full_name
            user.active = True
        await db.flush()
        audit.record(db, None, "crear" if created else "actualizar", "usuario", user.id,
                     username=username, role=role, via="consola")
    await engine.dispose()
    return created


def main() -> None:
    parser = argparse.ArgumentParser(description="Crear o actualizar un usuario")
    parser.add_argument("username")
    parser.add_argument("--role", default="admin", choices=["admin", "planner", "viewer"])
    parser.add_argument("--name", default="")
    args = parser.parse_args()

    password = getpass.getpass("Contraseña (mínimo 8 caracteres): ")
    if len(password) < 8:
        sys.exit("La contraseña debe tener al menos 8 caracteres")
    if getpass.getpass("Repite la contraseña: ") != password:
        sys.exit("Las contraseñas no coinciden")

    username = args.username.lower()
    created = asyncio.run(save_user(username, password, args.role, args.name))
    print(f"Usuario '{username}' {'creado' if created else 'actualizado'} ({args.role})")


if __name__ == "__main__":
    main()
