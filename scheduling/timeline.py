"""
Acomoda corridas en el calendario de la corrugadora.

Las corridas se encadenan una tras otra dentro del turno (``workday_start`` a
``workday_end``) en los días laborables. Si una corrida no termina antes del
fin del turno, se parte: lo que falta continúa al inicio del siguiente día
laborable. Cuando cambia el rollo entre dos corridas se reserva el tiempo de
cambio (``roll_change_minutes``).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Optional

from config.settings import settings
from scheduling.optimizer import PlannedItem, PlannedRun


@dataclass
class ScheduledSegment:
    """Una corrida (o un pedazo de ella) con fecha y horario."""

    run: PlannedRun
    items: list[PlannedItem]
    linear_meters: float
    start: datetime
    end: datetime
    segment_index: int  # 1-based
    segment_count: int
    roll_change: bool

    @property
    def scheduled_date(self) -> date:
        return self.start.date()


@dataclass
class TimelineResult:
    segments: list[ScheduledSegment]
    # Corridas (o su parte final) que no cupieron antes de ``limit``.
    overflow: list[tuple[PlannedRun, list[PlannedItem], float]]


def _day_bounds(day: date) -> tuple[datetime, datetime]:
    return (
        datetime.combine(day, settings.workday_start),
        datetime.combine(day, settings.workday_end),
    )


def next_work_moment(moment: datetime) -> datetime:
    """Devuelve ``moment`` si cae en horario laboral; si no, el siguiente inicio de turno."""
    day = moment.date()
    for _ in range(14):
        start, end = _day_bounds(day)
        if day.weekday() in settings.work_days:
            if moment < start:
                return start
            if moment < end:
                return moment
        day += timedelta(days=1)
        moment = datetime.combine(day, settings.workday_start)
    raise ValueError("No hay días laborables configurados (WORK_DAYS)")


def _split_items(
    items: list[PlannedItem], fraction_meters: float, total_meters: float, last: bool,
    already: dict[str, int],
) -> list[PlannedItem]:
    """Reparte las piezas de una corrida proporcionalmente a los metros de un segmento."""
    result = []
    for item in items:
        surplus = 0
        if last:
            # Lo que sale de más sale al final, cuando el pedido ya se completó.
            surplus = item.surplus
            quantity = item.quantity - already.get(item.arapack_lot, 0)
        else:
            quantity = math.floor(item.quantity * fraction_meters / total_meters)
        already[item.arapack_lot] = already.get(item.arapack_lot, 0) + quantity
        remaining = item.remaining + (item.quantity - already[item.arapack_lot])
        result.append(
            PlannedItem(
                arapack_lot=item.arapack_lot,
                order_number=item.order_number,
                symbol=item.symbol,
                quantity=quantity,
                output=item.output,
                hierarchy=item.hierarchy,
                part=item.part,
                remaining=remaining,
                length=item.length,
                surplus=surplus,
            )
        )
    return result


def build_timeline(
    runs: list[PlannedRun],
    start: datetime,
    limit: Optional[datetime] = None,
    previous_sheet_id: Optional[str] = None,
) -> TimelineResult:
    """Asigna horario a las corridas a partir de ``start``.

    Si se da ``limit``, todo lo que quedaría después de ese momento se devuelve en
    ``overflow`` en lugar de programarse.
    """
    segments: list[ScheduledSegment] = []
    overflow: list[tuple[PlannedRun, list[PlannedItem], float]] = []
    cursor = next_work_moment(start)
    last_sheet = previous_sheet_id

    for run in runs:
        roll_change = last_sheet is not None and run.sheet.id != last_sheet
        if roll_change:
            cursor = next_work_moment(cursor + timedelta(minutes=settings.roll_change_minutes))
        last_sheet = run.sheet.id

        pieces: list[tuple[datetime, datetime, float]] = []
        meters_left = run.linear_meters
        while meters_left > 1e-6:
            cursor = next_work_moment(cursor)
            if limit is not None and cursor >= limit:
                break
            _, day_end = _day_bounds(cursor.date())
            if limit is not None:
                day_end = min(day_end, limit)
            available_min = (day_end - cursor).total_seconds() / 60
            needed_min = meters_left / run.speed
            if needed_min <= available_min:
                end = cursor + timedelta(minutes=needed_min)
                pieces.append((cursor, end, meters_left))
                meters_left = 0
                cursor = end
            else:
                meters = available_min * run.speed
                pieces.append((cursor, day_end, meters))
                meters_left -= meters
                cursor = day_end

        already: dict[str, int] = {}
        count = len(pieces) + (1 if meters_left > 1e-6 else 0)
        for index, (seg_start, seg_end, meters) in enumerate(pieces, start=1):
            is_last = index == count
            items = _split_items(run.items, meters, run.linear_meters, is_last, already)
            segments.append(
                ScheduledSegment(
                    run=run,
                    items=items,
                    linear_meters=round(meters, 1),
                    start=seg_start.replace(microsecond=0),
                    end=seg_end.replace(microsecond=0),
                    segment_index=index,
                    segment_count=count,
                    roll_change=roll_change and index == 1,
                )
            )
        if meters_left > 1e-6:
            rest = _split_items(run.items, meters_left, run.linear_meters, True, already)
            overflow.append((run, rest, round(meters_left, 1)))

    return TimelineResult(segments=segments, overflow=overflow)
