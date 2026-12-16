"""
Programa semanal de la corrugadora: generación automática y ajustes manuales.

Flujo:
1. ``generate`` toma los pedidos con producción pendiente, los pasa por el
   optimizador y acomoda las corridas en la semana (año ISO + semana ISO).
2. El planeador puede reordenar o quitar corridas; los horarios se recalculan.
3. ``publish`` deja el programa listo para piso. Un programa publicado solo se
   regenera si se pide explícitamente (``force``).
4. Al marcar una corrida como producida se captura lo que realmente salió; al pedido
   se le suman las piezas buenas.

Concurrencia: todo lo que cambia programas o cantidades producidas toma el
mismo lock de PostgreSQL (``pg_advisory_xact_lock``) dentro de la transacción de
la petición. Funciona aunque haya varios procesos o servidores, y se libera solo
al terminar la transacción.

Horas: el optimizador y el calendario trabajan en hora local "de reloj" (sin
zona); aquí se convierten desde y hacia ``timestamptz``.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Dict, Iterable, List, Optional

from fastapi import HTTPException
from sqlalchemy import case, delete, func, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from config.settings import settings
from db.tables import BoxRow, ProgramRow, PurchaseRow, RunItemRow, RunRow, SheetRow, UserRow
from models.program_planning import (
    OrderRun,
    ProductionReport,
    ProductionRun,
    ProductionTotals,
    ProgramSummary,
    ProgramView,
    ScheduledElsewhere,
    UnassignedOrder,
)
from repositories.box_repository import BoxRepository
from repositories.purchase_repository import PurchaseRepository
from repositories.sheet_repository import SheetRepository
from scheduling.optimizer import (
    BoxSpec, Demand, PlannedItem, PlannedRun, SheetSpec, optimize, renumber_parts,
)
from scheduling.timeline import ScheduledSegment, build_timeline
from services import audit
from utils import timez

# Identificador del lock de PostgreSQL para el programa de la corrugadora.
_PROGRAM_LOCK = 7_301_001


async def _lock(db: AsyncSession) -> None:
    await db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _PROGRAM_LOCK})


def week_bounds(year: int, week: int) -> tuple[datetime, datetime]:
    """Inicio del turno del lunes y el lunes siguiente a las 00:00 (hora local sin zona)."""
    try:
        monday = date.fromisocalendar(year, week, 1)
    except ValueError:
        raise HTTPException(status_code=422, detail="Año o semana inválidos") from None
    start = datetime.combine(monday, settings.workday_start)
    end = datetime.combine(monday + timedelta(days=7), datetime.min.time())
    return start, end


def _aware(moment: datetime) -> datetime:
    return moment.replace(tzinfo=timez.TZ)


def _box_spec(box: BoxRow) -> BoxSpec:
    return BoxSpec(
        symbol=box.symbol,
        width=box.width,
        length=box.length,
        ect=box.ect,
        flute=box.flute,
        liner=box.liner,
        treatment=bool(box.treatment),
    )


def _sheet_spec(sheet: SheetRow) -> SheetSpec:
    return SheetSpec(
        id=str(sheet.id),
        roll_width=sheet.roll_width,
        ect=tuple(sheet.ect),
        speed=sheet.speed,
        p1=sheet.p1,
        p2=sheet.p2,
        p3=sheet.p3,
        boxes=tuple(sheet.boxes),
    )


def _segment_to_row(
    segment: ScheduledSegment, program_id: uuid.UUID, run_key: str, sequence: int
) -> RunRow:
    run = segment.run
    return RunRow(
        program_id=program_id,
        run_key=run_key,
        sequence=sequence,
        items=[
            RunItemRow(
                position=position,
                arapack_lot=item.arapack_lot,
                quantity=item.quantity,
                output=item.output,
                hierarchy=item.hierarchy,
                part=item.part,
                remaining=item.remaining,
                surplus=item.surplus,
            )
            for position, item in enumerate(segment.items, start=1)
        ],
        sheet_id=uuid.UUID(run.sheet.id) if run.sheet.id else None,
        sheet_roll_width=run.sheet.roll_width,
        sheet_p1=run.sheet.p1,
        sheet_p2=run.sheet.p2,
        sheet_p3=run.sheet.p3,
        sheet_ect=list(run.sheet.ect),
        authorized_refile=run.authorized_refile,
        refile=run.refile,
        treatment=run.treatment,
        linear_meters=segment.linear_meters,
        speed=run.speed,
        scheduled_date=segment.scheduled_date,
        start_time=_aware(segment.start),
        end_time=_aware(segment.end),
        segment_index=segment.segment_index,
        segment_count=segment.segment_count,
        roll_change=segment.roll_change,
        status="PROGRAMADA",
    )


def _rows_to_planned(runs: List[RunRow]) -> List[tuple[str, PlannedRun]]:
    """Reconstruye las corridas lógicas (agrupando segmentos) para volver a calendarizarlas."""
    grouped: Dict[str, List[RunRow]] = {}
    for run in runs:
        grouped.setdefault(run.run_key, []).append(run)

    planned = []
    for key, segments in grouped.items():
        segments.sort(key=lambda r: r.segment_index)
        first = segments[0]
        totals: Dict[str, int] = defaultdict(int)
        for seg in segments:
            for item in seg.items:
                totals[item.arapack_lot] += item.quantity
        items = [
            PlannedItem(
                arapack_lot=item.arapack_lot,
                order_number=item.order_number,
                symbol=item.symbol,
                quantity=totals[item.arapack_lot],
                output=item.output,
                hierarchy=item.hierarchy,
                part=item.part,
                remaining=next(
                    i.remaining for i in segments[-1].items if i.arapack_lot == item.arapack_lot
                ),
                length=0,
                surplus=sum(i.surplus for s in segments for i in s.items
                            if i.arapack_lot == item.arapack_lot),
            )
            for item in first.items
        ]
        sheet = SheetSpec(
            id=str(first.sheet_id) if first.sheet_id else "",
            roll_width=first.sheet_roll_width,
            ect=tuple(first.sheet_ect),
            speed=first.speed,
            p1=first.sheet_p1,
            p2=first.sheet_p2,
            p3=first.sheet_p3,
        )
        planned.append(
            (
                key,
                PlannedRun(
                    sheet=sheet,
                    items=items,
                    refile=first.refile,
                    authorized_refile=first.authorized_refile,
                    treatment=first.treatment,
                    linear_meters=round(sum(s.linear_meters for s in segments), 1),
                    speed=first.speed,
                ),
            )
        )
    return planned


def _sheet_key(run: RunRow) -> Optional[str]:
    return str(run.sheet_id) if run.sheet_id else None


def _finished_at(run: RunRow) -> datetime:
    """Cuándo terminó una corrida producida.

    La hora real si se capturó. Si no, la del plan; pero si se registró antes de esa hora
    (se adelantó), no pudo terminar después de registrarse.
    """
    if run.actual_end:
        return run.actual_end
    return min(run.end_time, run.produced_at) if run.produced_at else run.end_time


def _number_produced(produced: List[RunRow]) -> None:
    """Lo producido va primero en el programa, en el orden en que terminó (1, 2, 3…).

    Sin esto, una corrida adelantada conserva su número y choca con los de las pendientes.
    """
    for sequence, run in enumerate(sorted(produced, key=lambda r: (_finished_at(r), r.sequence)), 1):
        run.sequence = sequence


def _production_totals(runs: List[RunRow]) -> ProductionTotals:
    produced = [r for r in runs if r.status == "PRODUCIDA"]
    items = [i for r in produced for i in r.items if i.good_quantity is not None]
    weighed = [i for i in items if i.scrap_quantity is not None]
    scrap = sum(i.scrap_quantity for i in weighed)
    total = scrap + sum(i.good_quantity for i in weighed)
    measured = [r for r in produced if r.actual_meters is not None]
    return ProductionTotals(
        planned_pieces=sum(i.quantity for i in items),
        good_pieces=sum(i.good_quantity for i in items),
        scrap_pct=round(scrap / total * 100, 2) if total else None,
        planned_meters=round(sum(r.linear_meters for r in measured), 1),
        actual_meters=round(sum(r.actual_meters for r in measured), 1) if measured else None,
    )


class ProgramPlanningService:
    # ------------------------------------------------------------ consultas

    @staticmethod
    async def _get_program(
        db: AsyncSession, year: int, week: int, for_update: bool = False
    ) -> Optional[ProgramRow]:
        stmt = select(ProgramRow).where(ProgramRow.year == year, ProgramRow.week == week)
        if for_update:
            stmt = stmt.with_for_update()
        return await db.scalar(stmt)

    @staticmethod
    async def _runs(db: AsyncSession, program_id: uuid.UUID) -> List[RunRow]:
        # populate_existing: vuelve a cargar corridas y pedidos aunque ya estén en la sesión.
        stmt = (
            select(RunRow)
            .where(RunRow.program_id == program_id)
            .order_by(RunRow.sequence)
            .execution_options(populate_existing=True)
        )
        return list((await db.scalars(stmt)).all())

    @staticmethod
    async def _view(db: AsyncSession, program: ProgramRow) -> ProgramView:
        runs = await ProgramPlanningService._runs(db, program.id)
        return ProgramView(
            id=str(program.id),
            year=program.year,
            week=program.week,
            status=program.status,
            generated_at=program.generated_at,
            published_at=program.published_at,
            stale=program.stale,
            unassigned=await ProgramPlanningService._unassigned_now(db, program, runs),
            elsewhere=program.elsewhere or [],
            summary=program.summary or {},
            production=_production_totals(runs),
            production_runs=[ProductionRun.from_row(r) for r in runs],
        )

    @staticmethod
    async def _unassigned_now(
        db: AsyncSession, program: ProgramRow, runs: List[RunRow]
    ) -> List[UnassignedOrder]:
        """Pedidos con piezas pendientes que hoy no están en ninguna corrida.

        Se calcula al consultar, no al generar: así aparecen enseguida los pedidos nuevos
        y las piezas de corridas quitadas, y desaparecen los que ya se programaron en otra
        semana. Al generar solo se guarda el motivo. Una semana que ya pasó se muestra
        como quedó.
        """
        stored = [UnassignedOrder(**u) for u in program.unassigned or []]
        now = timez.now()
        _, week_end = week_bounds(program.year, program.week)
        if program.generated_at is None or week_end <= timez.naive_local(now):
            return stored

        scheduled: Dict[str, int] = defaultdict(int)
        for run in runs:
            if run.status == "PROGRAMADA":
                for item in run.items:
                    scheduled[item.arapack_lot] += item.quantity
        for lot, _, quantity in await ProgramPlanningService._scheduled_elsewhere(
            db, [program.id], now
        ):
            scheduled[lot] += quantity

        reasons = {u.arapack_lot: u.reason for u in stored}
        result = []
        for purchase in await PurchaseRepository.get_pending_production(db):
            lot = purchase.arapack_lot
            pending = purchase.quantity - purchase.produced_quantity - scheduled[lot]
            if pending <= 0:
                continue
            if lot in reasons:
                reason = reasons[lot]
            elif purchase.created_at > program.generated_at:
                reason = "Pedido nuevo: se capturó después de generar el programa"
            else:
                reason = "Cambió el pedido o su producción después de generar el programa"
            result.append(UnassignedOrder(arapack_lot=lot, symbol=purchase.symbol,
                                          pending=pending, reason=reason))
        return result

    @staticmethod
    def _add_reason(program: ProgramRow, items: Iterable, reason: str) -> None:
        """Guarda por qué unas piezas se quedaron sin corrida (las piezas se cuentan al consultar)."""
        entries = {u["arapack_lot"]: u for u in program.unassigned or []}
        for item in items:
            entries[item.arapack_lot] = UnassignedOrder(
                arapack_lot=item.arapack_lot, symbol=item.symbol, pending=item.quantity,
                reason=reason,
            ).model_dump()
        # Lista nueva: SQLAlchemy no detecta cambios dentro de un JSONB.
        program.unassigned = list(entries.values())

    @staticmethod
    async def get_program(db: AsyncSession, year: int, week: int) -> ProgramView:
        week_bounds(year, week)  # valida año/semana
        program = await ProgramPlanningService._get_program(db, year, week)
        if not program:
            return ProgramView(year=year, week=week)
        return await ProgramPlanningService._view(db, program)

    @staticmethod
    async def runs_for_order(db: AsyncSession, arapack_lot: str) -> List[OrderRun]:
        """Corridas (de cualquier semana) que incluyen el pedido, en orden de horario.

        El número de corrida es su posición en el programa de su semana, igual que en la pantalla.
        """
        rows = (await db.execute(
            select(RunRow, ProgramRow, func.sum(RunItemRow.quantity),
                   func.sum(RunItemRow.good_quantity))
            .join(RunItemRow, RunItemRow.run_id == RunRow.id)
            .join(ProgramRow, ProgramRow.id == RunRow.program_id)
            .where(RunItemRow.arapack_lot == arapack_lot)
            .group_by(RunRow.id, ProgramRow.id)
            .order_by(RunRow.start_time)
        )).all()
        if not rows:
            return []

        # Número de corrida: orden de la primera aparición de cada run_key en su programa.
        program_ids = list({program.id for _, program, _, _ in rows})
        firsts = (await db.execute(
            select(RunRow.program_id, RunRow.run_key, func.min(RunRow.sequence).label("first"))
            .where(RunRow.program_id.in_(program_ids))
            .group_by(RunRow.program_id, RunRow.run_key)
            .order_by(RunRow.program_id, "first")
        )).all()
        numbers: Dict[uuid.UUID, Dict[str, int]] = defaultdict(dict)
        for program_id, run_key, _ in firsts:
            numbers[program_id][run_key] = len(numbers[program_id]) + 1

        return [
            OrderRun(
                year=program.year,
                week=program.week,
                program_status=program.status,
                run_number=numbers[program.id].get(run.run_key, 0),
                scheduled_date=run.scheduled_date,
                start_time=run.start_time,
                end_time=run.end_time,
                segment_index=run.segment_index,
                segment_count=run.segment_count,
                status=run.status,
                quantity=quantity,
                good_quantity=good,
            )
            for run, program, quantity, good in rows
        ]

    # ----------------------------------------------------------- generación

    @staticmethod
    async def generate(
        db: AsyncSession, user: Optional[UserRow], year: int, week: int, force: bool = False,
        now: Optional[datetime] = None,
    ) -> ProgramView:
        week_start, week_end = week_bounds(year, week)
        now_local = timez.naive_local(now or timez.now())
        if week_end <= now_local:
            raise HTTPException(status_code=409, detail="No se puede programar una semana que ya pasó")

        await _lock(db)
        program = await ProgramPlanningService._get_program(db, year, week)
        if program and program.status == "PUBLICADO" and not force:
            raise HTTPException(
                status_code=409,
                detail="El programa ya está publicado. Confirma para regenerarlo.",
            )
        if not program:
            program = ProgramRow(year=year, week=week, status="BORRADOR", stale=False,
                                 unassigned=[], elsewhere=[], summary={})
            db.add(program)
            await db.flush()

        existing = await ProgramPlanningService._runs(db, program.id)
        produced = [r for r in existing if r.status == "PRODUCIDA"]
        _number_produced(produced)
        await db.execute(
            delete(RunRow)
            .where(RunRow.program_id == program.id, RunRow.status == "PROGRAMADA")
            .execution_options(synchronize_session=False)
        )

        later_drafts = await ProgramPlanningService._later_drafts(db, year, week)
        demands, unassigned, covered = await ProgramPlanningService._build_demands(
            db, program.id, _aware(now_local), ignore=[p.id for p in later_drafts]
        )
        sheets = [_sheet_spec(s) for s in await SheetRepository.get_all(db, active_only=True)]
        result = optimize(demands, sheets)
        unassigned += [UnassignedOrder(**u.__dict__) for u in result.unassigned]

        start = max(week_start, now_local)
        previous_sheet = None
        if produced:
            last = max(produced, key=_finished_at)
            start = max(start, timez.naive_local(_finished_at(last)))
            previous_sheet = _sheet_key(last)
        timeline = build_timeline(result.runs, start, limit=week_end,
                                  previous_sheet_id=previous_sheet)

        overflow: Dict[str, UnassignedOrder] = {}
        for _, items, _ in timeline.overflow:
            for item in items:
                if item.quantity <= 0:
                    continue
                entry = overflow.setdefault(
                    item.arapack_lot,
                    UnassignedOrder(arapack_lot=item.arapack_lot, symbol=item.symbol,
                                    pending=0, reason="No cupo en la semana"),
                )
                entry.pending += item.quantity
        unassigned += list(overflow.values())

        rows = ProgramPlanningService._number_segments(
            timeline.segments, program.id, start_sequence=len(produced) + 1
        )
        if rows:
            db.add_all(rows)
            await db.flush()
            # Los borradores de semanas posteriores que también tenían estos
            # pedidos quedan desactualizados: esta semana tiene prioridad.
            lots = list({i.arapack_lot for r in rows for i in r.items})
            if later_drafts:
                taken = select(RunRow.program_id).join(RunItemRow).where(
                    RunRow.program_id.in_([p.id for p in later_drafts]),
                    RunItemRow.arapack_lot.in_(lots),
                    RunRow.status == "PROGRAMADA",
                )
                await db.execute(
                    update(ProgramRow).where(ProgramRow.id.in_(taken)).values(stale=True)
                    .execution_options(synchronize_session=False)
                )

        program.status = "BORRADOR"
        program.stale = False
        program.generated_at = _aware(now_local)
        program.unassigned = [u.model_dump() for u in unassigned]
        program.elsewhere = [
            e.model_dump() for e in await ProgramPlanningService._elsewhere(db, covered)
        ]
        program.summary = (await ProgramPlanningService._summary(db, produced + rows)).model_dump()
        await db.flush()
        audit.record(db, user, "generar", "programa", program.id, year=year, week=week,
                     runs=len({r.run_key for r in rows}), unassigned=len(unassigned),
                     force=force)
        return await ProgramPlanningService._view(db, program)

    @staticmethod
    def _number_segments(
        segments: Iterable[ScheduledSegment], program_id: uuid.UUID, start_sequence: int
    ) -> List[RunRow]:
        rows = []
        keys: Dict[int, str] = {}
        for offset, segment in enumerate(segments):
            key = keys.setdefault(id(segment.run), uuid.uuid4().hex)
            rows.append(_segment_to_row(segment, program_id, key, start_sequence + offset))
        return rows

    @staticmethod
    async def _later_drafts(db: AsyncSession, year: int, week: int) -> List[ProgramRow]:
        stmt = select(ProgramRow).where(
            ProgramRow.status == "BORRADOR",
            or_(ProgramRow.year > year, (ProgramRow.year == year) & (ProgramRow.week > week)),
        )
        return list((await db.scalars(stmt)).all())

    @staticmethod
    async def _build_demands(
        db: AsyncSession, program_id: uuid.UUID, now: datetime,
        ignore: Optional[List[uuid.UUID]] = None,
    ) -> tuple[List[Demand], List[UnassignedOrder], Dict[uuid.UUID, int]]:
        """Demandas a programar, pedidos que no se pueden programar y, por programa,
        cuántos pedidos ya quedaron completos en otra semana."""
        purchases = await PurchaseRepository.get_pending_production(db)
        boxes = {b.symbol: b for b in await BoxRepository.get_by_symbols(
            db, list({p.symbol for p in purchases}))}
        rows = await ProgramPlanningService._scheduled_elsewhere(
            db, [program_id, *(ignore or [])], now
        )
        scheduled: Dict[str, int] = defaultdict(int)
        where: Dict[str, uuid.UUID] = {}
        for lot, program, quantity in rows:
            scheduled[lot] += quantity
            where.setdefault(lot, program)
        covered: Dict[uuid.UUID, int] = defaultdict(int)

        demands: List[Demand] = []
        unassigned: List[UnassignedOrder] = []
        for purchase in purchases:
            pending = max(0, purchase.quantity - purchase.produced_quantity)
            pending -= scheduled.get(purchase.arapack_lot, 0)
            if pending <= 0:
                if purchase.arapack_lot in where:
                    covered[where[purchase.arapack_lot]] += 1
                continue
            box = boxes.get(purchase.symbol)
            reason = None
            if box is None:
                reason = f"No existe la caja {purchase.symbol}"
            elif box.status == "OBSOLETE":
                reason = "La caja está marcada como obsoleta"
            if reason:
                unassigned.append(UnassignedOrder(arapack_lot=purchase.arapack_lot,
                                                  symbol=purchase.symbol, pending=pending,
                                                  reason=reason))
                continue
            demands.append(
                Demand(
                    arapack_lot=purchase.arapack_lot,
                    order_number=purchase.order_number,
                    client=purchase.client,
                    box=_box_spec(box),
                    pending=pending,
                    due=(timez.naive_local(purchase.estimated_delivery_date)
                         if purchase.estimated_delivery_date else None),
                )
            )
        return demands, unassigned, dict(covered)

    @staticmethod
    async def _elsewhere(
        db: AsyncSession, covered: Dict[uuid.UUID, int]
    ) -> List[ScheduledElsewhere]:
        if not covered:
            return []
        programs = (await db.scalars(
            select(ProgramRow).where(ProgramRow.id.in_(list(covered)))
        )).all()
        return sorted(
            (
                ScheduledElsewhere(year=p.year, week=p.week, status=p.status, orders=covered[p.id])
                for p in programs
            ),
            key=lambda e: (e.year, e.week),
        )

    @staticmethod
    async def _scheduled_elsewhere(
        db: AsyncSession, exclude: List[uuid.UUID], now: datetime
    ) -> List[tuple[str, uuid.UUID, int]]:
        """Piezas ya programadas (a futuro, sin producir) en otros programas, por pedido.

        No cuentan: los programas en ``exclude`` (el propio y los borradores de
        semanas posteriores) ni las corridas pasadas que nunca se marcaron como
        producidas; esas piezas se vuelven a programar.
        """
        stmt = (
            select(RunItemRow.arapack_lot, RunRow.program_id, func.sum(RunItemRow.quantity))
            .join(RunRow, RunRow.id == RunItemRow.run_id)
            .where(
                RunRow.program_id.not_in(exclude),
                RunRow.status == "PROGRAMADA",
                RunRow.start_time >= now,
            )
            .group_by(RunItemRow.arapack_lot, RunRow.program_id)
            .order_by(RunItemRow.arapack_lot, RunRow.program_id)
        )
        return [(lot, program, int(qty)) for lot, program, qty in (await db.execute(stmt)).all()]

    @staticmethod
    async def _summary(db: AsyncSession, runs: List[RunRow]) -> ProgramSummary:
        if not runs:
            return ProgramSummary()
        meters = sum(r.linear_meters for r in runs)
        weighted_trim = sum(
            r.linear_meters * r.refile / r.sheet_roll_width * 100 for r in runs
        )
        finish: Dict[str, datetime] = {}
        for run in runs:
            for item in run.items:
                current = finish.get(item.arapack_lot)
                finish[item.arapack_lot] = run.end_time if current is None else max(current, run.end_time)
        purchases = await PurchaseRepository.get_by_lots(db, list(finish))
        late = sorted(
            p.arapack_lot
            for p in purchases
            if p.estimated_delivery_date and finish[p.arapack_lot] > p.estimated_delivery_date
        )
        return ProgramSummary(
            runs=len({r.run_key for r in runs}),
            linear_meters=round(meters, 1),
            average_refile_pct=round(weighted_trim / meters, 2) if meters else 0,
            roll_changes=sum(1 for r in runs if r.roll_change),
            authorized_refile_runs=len({r.run_key for r in runs if r.authorized_refile}),
            late_orders=late,
        )

    # -------------------------------------------------------- ajustes manuales

    @staticmethod
    async def _program_or_404(db: AsyncSession, program_id: uuid.UUID) -> ProgramRow:
        program = await db.get(ProgramRow, program_id)
        if not program:
            raise HTTPException(status_code=404, detail="Programa no encontrado")
        return program

    @staticmethod
    async def _retime(db: AsyncSession, program: ProgramRow, order: Optional[List[str]] = None,
                      now: Optional[datetime] = None) -> None:
        """Recalcula horarios de las corridas pendientes conservando su orden (o ``order``)."""
        now_local = timez.naive_local(now or timez.now())
        runs = await ProgramPlanningService._runs(db, program.id)
        produced = [r for r in runs if r.status == "PRODUCIDA"]
        _number_produced(produced)
        pending = [r for r in runs if r.status == "PROGRAMADA"]
        planned = _rows_to_planned(pending)

        if order is not None:
            position = {key: i for i, key in enumerate(order)}
            planned.sort(key=lambda kp: position[kp[0]])

        week_start, week_end = week_bounds(program.year, program.week)
        previous_sheet = None
        if produced:
            # Se encadena desde la última corrida producida; el cambio de rollo
            # (si aplica) lo agrega el calendario.
            last = max(produced, key=_finished_at)
            start = max(week_start, timez.naive_local(_finished_at(last)))
            previous_sheet = _sheet_key(last)
        else:
            first = min((r.start_time for r in pending), default=None)
            start = max(week_start, timez.naive_local(first)) if first else week_start
        # Si se reordena a media semana, no se puede programar en el pasado.
        start = max(start, min(now_local, week_end))

        # Si se movió una parte antes que otra del mismo pedido, se renumeran.
        renumber_parts([p for _, p in planned])
        timeline = build_timeline([p for _, p in planned], start, limit=week_end,
                                  previous_sheet_id=previous_sheet)
        key_by_run = {id(p): k for k, p in planned}
        rows = [
            _segment_to_row(segment, program.id, key_by_run[id(segment.run)],
                            len(produced) + 1 + offset)
            for offset, segment in enumerate(timeline.segments)
        ]

        overflow = [item for _, items, _ in timeline.overflow for item in items if item.quantity > 0]
        await db.execute(
            delete(RunRow)
            .where(RunRow.program_id == program.id, RunRow.status == "PROGRAMADA")
            .execution_options(synchronize_session=False)
        )
        if rows:
            db.add_all(rows)
            await db.flush()
        if overflow:
            program.stale = True
            ProgramPlanningService._add_reason(program, overflow, "No cupo en la semana")
        program.summary = (await ProgramPlanningService._summary(db, produced + rows)).model_dump()
        await db.flush()

    @staticmethod
    async def reorder(
        db: AsyncSession, user: UserRow, program_id: uuid.UUID, run_keys: List[str]
    ) -> ProgramView:
        await _lock(db)
        program = await ProgramPlanningService._program_or_404(db, program_id)
        pending_keys = {
            r.run_key for r in await ProgramPlanningService._runs(db, program.id)
            if r.status == "PROGRAMADA"
        }
        if set(run_keys) != pending_keys or len(run_keys) != len(pending_keys):
            raise HTTPException(
                status_code=422,
                detail="El nuevo orden debe incluir exactamente las corridas pendientes",
            )
        await ProgramPlanningService._retime(db, program, order=run_keys)
        audit.record(db, user, "reordenar", "programa", program.id,
                     year=program.year, week=program.week)
        return await ProgramPlanningService._view(db, program)

    @staticmethod
    async def delete_run(
        db: AsyncSession, user: UserRow, program_id: uuid.UUID, run_key: str
    ) -> ProgramView:
        await _lock(db)
        program = await ProgramPlanningService._program_or_404(db, program_id)
        segments = (await db.scalars(
            select(RunRow).where(RunRow.program_id == program.id, RunRow.run_key == run_key)
        )).all()
        if not segments:
            raise HTTPException(status_code=404, detail="Corrida no encontrada")
        if any(s.status == "PRODUCIDA" for s in segments):
            raise HTTPException(status_code=409, detail="No se puede quitar una corrida ya producida")
        lots = sorted({i.arapack_lot for s in segments for i in s.items})
        ProgramPlanningService._add_reason(
            program, [i for s in segments for i in s.items], "Se quitó su corrida del programa"
        )
        await db.execute(
            delete(RunRow)
            .where(RunRow.program_id == program.id, RunRow.run_key == run_key)
            .execution_options(synchronize_session=False)
        )
        await ProgramPlanningService._retime(db, program)
        audit.record(db, user, "quitar_corrida", "programa", program.id,
                     year=program.year, week=program.week, lots=lots)
        return await ProgramPlanningService._view(db, program)

    @staticmethod
    async def publish(db: AsyncSession, user: UserRow, program_id: uuid.UUID) -> ProgramView:
        await _lock(db)
        program = await ProgramPlanningService._program_or_404(db, program_id)
        count = await db.scalar(
            select(func.count()).select_from(RunRow).where(RunRow.program_id == program.id)
        )
        if not count:
            raise HTTPException(status_code=409, detail="El programa no tiene corridas")
        program.status = "PUBLICADO"
        program.published_at = timez.now()
        await db.flush()
        audit.record(db, user, "publicar", "programa", program.id,
                     year=program.year, week=program.week)
        return await ProgramPlanningService._view(db, program)

    @staticmethod
    async def set_run_status(
        db: AsyncSession, user: UserRow, run_id: uuid.UUID, status: str,
        report: Optional[ProductionReport] = None,
    ) -> ProductionRun:
        """Marca un segmento como producido (o lo revierte) y actualiza los pedidos.

        A cada pedido se le suman sus piezas buenas. Sin ``report`` se toma la cantidad
        del plan. Con ``report`` en una corrida ya producida, se corrige la captura.
        """
        await _lock(db)
        run = await db.scalar(
            select(RunRow).where(RunRow.id == run_id).with_for_update()
            .execution_options(populate_existing=True)
        )
        if not run:
            raise HTTPException(status_code=404, detail="Corrida no encontrada")
        if run.status == status and report is None:
            return ProductionRun.from_row(run)

        now = timez.now()
        captured = {i.arapack_lot: i for i in report.items} if report else {}
        if report:
            if len(captured) != len(report.items) or set(captured) != {
                i.arapack_lot for i in run.items
            }:
                raise HTTPException(
                    status_code=422,
                    detail="Captura las piezas de todos los pedidos de la corrida, una vez cada uno",
                )
            # Unos minutos de margen por si el reloj del celular va adelantado.
            limit = now + timedelta(minutes=5)
            if any(t and t > limit for t in (report.actual_start, report.actual_end)):
                raise HTTPException(status_code=422,
                                    detail="La hora de producción no puede ser futura")

        correcting = run.status == "PRODUCIDA" and status == "PRODUCIDA"
        for item in run.items:
            before = 0
            if run.status == "PRODUCIDA":
                before = item.quantity if item.good_quantity is None else item.good_quantity
            if status == "PRODUCIDA":
                data = captured.get(item.arapack_lot)
                item.good_quantity = data.good_quantity if data else item.quantity
                item.scrap_quantity = data.scrap_quantity if data else None
            else:
                item.good_quantity = item.scrap_quantity = None
            # Suma atómica en la base de datos: no se pierde ninguna cantidad aunque
            # dos personas marquen corridas al mismo tiempo.
            delta = (item.good_quantity or 0) - before
            produced = func.greatest(0, PurchaseRow.produced_quantity + delta)
            await db.execute(
                update(PurchaseRow)
                .where(PurchaseRow.arapack_lot == item.arapack_lot)
                .values(
                    produced_quantity=produced,
                    production_status=case(
                        (produced >= PurchaseRow.quantity, "PRODUCIDO"),
                        (produced > 0, "PARCIAL"),
                        else_="PENDIENTE",
                    ),
                )
                .execution_options(synchronize_session=False)
            )

        run.status = status
        if not correcting:
            run.produced_at = now if status == "PRODUCIDA" else None
        run.actual_meters = report.actual_meters if report else None
        run.actual_start = report.actual_start if report else None
        run.actual_end = report.actual_end if report else None
        run.production_notes = report.notes.strip() if report else ""
        await db.flush()
        action = ("corregir_produccion" if correcting
                  else "producida" if status == "PRODUCIDA" else "deshacer_producida")
        audit.record(db, user, action, "corrida", run.id, run_key=run.run_key,
                     lots={i.arapack_lot: {"plan": i.quantity, "buenas": i.good_quantity,
                                           "merma": i.scrap_quantity} for i in run.items})
        # Se vuelven a leer los pedidos para devolver la corrida con datos al día.
        refreshed = await db.scalar(
            select(RunRow).where(RunRow.id == run.id).execution_options(populate_existing=True)
        )
        if status == "PRODUCIDA" and any(
            # Faltaron piezas, o sobraron y el pedido tiene más partes programadas.
            (i.good_quantity < i.quantity and i.purchase.production_status != "PRODUCIDO")
            or (i.good_quantity > i.quantity and i.remaining > 0)
            for i in refreshed.items
        ):
            await db.execute(
                update(ProgramRow).where(ProgramRow.id == run.program_id).values(stale=True)
                .execution_options(synchronize_session=False)
            )
        return ProductionRun.from_row(refreshed)

    @staticmethod
    async def mark_stale_for_order(db: AsyncSession, arapack_lot: str) -> None:
        """Marca como desactualizados los programas que incluyen el pedido."""
        program_ids = select(RunRow.program_id).join(RunItemRow).where(
            RunItemRow.arapack_lot == arapack_lot, RunRow.status == "PROGRAMADA"
        )
        await db.execute(
            update(ProgramRow).where(ProgramRow.id.in_(program_ids)).values(stale=True)
            .execution_options(synchronize_session=False)
        )
