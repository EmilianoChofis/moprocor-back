"""Fechas y horas en la zona horaria de la planta.

* En la base de datos todo se guarda con zona horaria (``timestamptz``).
* La API responde siempre en hora local con su desfase, p. ej.
  ``2026-12-14T08:30:00-06:00``; los primeros 10 caracteres son el día local.
* Si el cliente manda una fecha sin zona horaria, se interpreta como hora local.
* El optimizador y el calendario (``scheduling/``) trabajan con horas locales
  "de reloj" sin zona; la conversión se hace al entrar y salir de ellos.
"""

from datetime import date, datetime, time
from typing import Optional
from zoneinfo import ZoneInfo

from config.settings import settings

TZ = ZoneInfo(settings.timezone)


def now() -> datetime:
    return datetime.now(TZ)


def today() -> date:
    return now().date()


def to_local(value: Optional[datetime]) -> Optional[datetime]:
    """Hora local con zona. Una fecha sin zona se toma como hora local."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=TZ)
    return value.astimezone(TZ)


def naive_local(value: datetime) -> datetime:
    """Hora local de reloj, sin zona (para ``scheduling/``)."""
    return to_local(value).replace(tzinfo=None)


def local_midnight(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=TZ)
