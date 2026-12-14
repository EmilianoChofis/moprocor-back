"""Configuración de pruebas: API real contra una base de pruebas en PostgreSQL local.

Antes de la sesión se recrea el esquema con las migraciones de Alembic (así
también se prueban las migraciones); antes de cada prueba se vacían las tablas.
"""

import asyncio
import os

from dotenv import dotenv_values

os.environ["JWT_SECRET"] = "test-secret-" + "x" * 40
# Misma conexión que la app pero contra la base moprocor_test (TEST_DATABASE_URL la reemplaza).
_app_url = os.environ.get("DATABASE_URL") or dotenv_values().get("DATABASE_URL") or ""
os.environ["DATABASE_URL"] = os.environ.get(
    "TEST_DATABASE_URL", _app_url.rsplit("/", 1)[0] + "/moprocor_test"
)

import httpx  # noqa: E402
import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import text  # noqa: E402

from config.database import SessionLocal, engine  # noqa: E402
from config.settings import settings  # noqa: E402
from db.tables import Base, UserRow  # noqa: E402
from main import app  # noqa: E402
from utils.security import hash_password  # noqa: E402

PASSWORD = "contraseña-segura"
ROOT = os.path.dirname(os.path.dirname(__file__))


def _migrate() -> None:
    config = Config(os.path.join(ROOT, "alembic.ini"))
    config.attributes["url"] = settings.database_url
    config.attributes["skip_logging"] = True
    command.upgrade(config, "head")


@pytest.fixture(scope="session")
async def db():
    assert settings.database_url.endswith("/moprocor_test"), "Las pruebas solo usan moprocor_test"
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
    # Alembic usa su propio ciclo de eventos: se corre en otro hilo.
    await asyncio.to_thread(_migrate)
    yield engine
    await engine.dispose()


@pytest.fixture(autouse=True)
async def clean(request):
    if "db" not in request.fixturenames:
        yield
        return
    tables = ", ".join(t.name for t in Base.metadata.sorted_tables)
    async with engine.begin() as conn:
        await conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    yield


@pytest.fixture
async def users(db):
    async with SessionLocal() as session, session.begin():
        for name, role in (("admin", "admin"), ("planner", "planner"), ("viewer", "viewer")):
            session.add(UserRow(username=name, password_hash=hash_password(PASSWORD), role=role,
                                full_name="", active=True))


@pytest.fixture
async def anon(db):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


async def _login(client: httpx.AsyncClient, username: str) -> httpx.AsyncClient:
    response = await client.post("/v1/auth/login", json={"username": username, "password": PASSWORD})
    assert response.status_code == 200, response.text
    client.headers["Authorization"] = f"Bearer {response.json()['access_token']}"
    return client


@pytest.fixture
async def api(db, users):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield await _login(client, "planner")


@pytest.fixture
async def viewer(db, users):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield await _login(client, "viewer")
