"""Configuración de pruebas: API real contra una base de datos de pruebas en MongoDB local."""

import os

os.environ["JWT_SECRET"] = "test-secret-" + "x" * 40
os.environ["MONGODB_DB_NAME"] = "moprocor_test"
os.environ["FILES_PATH"] = os.path.join(os.path.dirname(__file__), ".files")
os.environ.setdefault("MONGODB_URL", "mongodb://localhost:27017")

import httpx  # noqa: E402
import pytest  # noqa: E402

from config.mongodb import DOCUMENT_MODELS, init_db  # noqa: E402
from config.settings import settings  # noqa: E402
from main import app  # noqa: E402
from models.user import User  # noqa: E402
from utils.security import hash_password  # noqa: E402

PASSWORD = "contraseña-segura"


@pytest.fixture(scope="session")
async def db():
    client = await init_db(settings.mongodb_url, "moprocor_test")
    yield client
    await client.drop_database("moprocor_test")


@pytest.fixture(autouse=True)
async def clean(request):
    if "db" not in request.fixturenames:
        yield
        return
    for model in DOCUMENT_MODELS:
        await model.find_all().delete()
    yield


@pytest.fixture
async def users(db):
    for name, role in (("admin", "admin"), ("planner", "planner"), ("viewer", "viewer")):
        await User(username=name, password_hash=hash_password(PASSWORD), role=role).insert()


@pytest.fixture
async def anon(db):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


async def _login(client: httpx.AsyncClient, username: str) -> httpx.AsyncClient:
    response = await client.post("/auth/login", json={"username": username, "password": PASSWORD})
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
