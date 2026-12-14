"""Configuración central de la aplicación, leída de variables de entorno."""

import os
from dataclasses import dataclass, field
from datetime import time

from dotenv import load_dotenv

load_dotenv()


def _list(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


def _time(value: str) -> time:
    hours, minutes = value.split(":")
    return time(int(hours), int(minutes))


@dataclass(frozen=True)
class Settings:
    """Valores de configuración. Todos tienen un valor por defecto seguro salvo JWT_SECRET."""

    # PostgreSQL, p. ej. postgresql+asyncpg://usuario:contraseña@localhost:5432/moprocor
    database_url: str = os.getenv(
        "DATABASE_URL", "postgresql+asyncpg://moprocor@localhost:5432/moprocor"
    )
    db_pool_size: int = int(os.getenv("DB_POOL_SIZE", "10"))

    # Zona horaria de la planta: horarios de turno, "hoy", semanas y fechas de entrega.
    timezone: str = os.getenv("TIMEZONE", "America/Mexico_City")

    # Autenticación
    jwt_secret: str = os.getenv("JWT_SECRET", "")
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = int(os.getenv("JWT_EXPIRE_MINUTES", "480"))

    # CORS: orígenes permitidos separados por coma
    cors_origins: list[str] = field(
        default_factory=lambda: _list(os.getenv("CORS_ORIGINS", "http://localhost:3000"))
    )

    # PDF de las cajas (se guardan en la base de datos)
    max_pdf_bytes: int = int(os.getenv("MAX_PDF_MB", "10")) * 1024 * 1024

    # Reglas de la corrugadora
    workday_start: time = _time(os.getenv("WORKDAY_START", "08:30"))
    workday_end: time = _time(os.getenv("WORKDAY_END", "22:00"))
    # Días laborables: 0 = lunes ... 6 = domingo
    work_days: tuple[int, ...] = tuple(
        int(d) for d in _list(os.getenv("WORK_DAYS", "0,1,2,3,4,5"))
    )
    min_refile_cm: float = float(os.getenv("MIN_REFILE_CM", "4"))
    max_refile_cm: float = float(os.getenv("MAX_REFILE_CM", "8"))
    max_outputs: int = int(os.getenv("MAX_OUTPUTS", "4"))
    treatment_speed_factor: float = float(os.getenv("TREATMENT_SPEED_FACTOR", "0.7"))
    roll_change_minutes: int = int(os.getenv("ROLL_CHANGE_MINUTES", "10"))


settings = Settings()
