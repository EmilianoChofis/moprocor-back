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

from config.mongodb import init_db
from models.user import User
from utils.security import hash_password


async def main() -> None:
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

    await init_db()
    username = args.username.lower()
    user = await User.find_one(User.username == username)
    if user:
        user.password_hash = hash_password(password)
        user.role = args.role
        user.full_name = args.name or user.full_name
        user.active = True
        await user.save()
        print(f"Usuario '{username}' actualizado ({args.role})")
    else:
        await User(
            username=username,
            full_name=args.name,
            password_hash=hash_password(password),
            role=args.role,
        ).insert()
        print(f"Usuario '{username}' creado ({args.role})")


if __name__ == "__main__":
    asyncio.run(main())
