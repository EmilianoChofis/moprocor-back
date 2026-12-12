"""
Programa semanal de la corrugadora: generación automática y ajustes manuales.

Flujo:
1. ``generate`` toma los pedidos con producción pendiente, los pasa por el
   optimizador y acomoda las corridas en la semana (año ISO + semana ISO).
2. El planeador puede reordenar o quitar corridas; los horarios se recalculan.
3. ``publish`` deja el programa listo para piso. Un programa publicado solo se
   regenera si se pide explícitamente (``force``).
4. Al marcar una corrida como producida se actualiza la producción del pedido.
"""

from __future__ import annotations

import asyncio
import uuid
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Dict, Iterable, List, Optional

from beanie import PydanticObjectId
from fastapi import HTTPException

from config.settings import settings
from models.box import Box
from models.program_planning import (
    OrderRun,
    ProcessedBox,
    ProductionRun,
    ProgramPlanning,
    ScheduledElsewhere,
    ProgramSummary,
    ProgramView,
    RunStatus,
    SheetSnapshot,
    UnassignedOrder,
)
from models.purchase import Purchase
from models.sheet import Sheet
from repositories.box_repository import BoxRepository
from repositories.purchase_repository import PurchaseRepository
from repositories.sheet_repository import SheetRepository
from scheduling.optimizer import (
    BoxSpec, Demand, PlannedItem, PlannedRun, SheetSpec, optimize, renumber_parts,
)
from scheduling.timeline import ScheduledSegment, build_timeline

# Evita que dos generaciones simultáneas de la misma semana se pisen.
_locks: Dict[tuple[int, int], asyncio.Lock] = defaultdict(asyncio.Lock)


def week_bounds(year: int, week: int) -> tuple[datetime, datetime]:
    """Inicio del turno del lunes y el lunes siguiente a las 00:00."""
    try:
        monday = date.fromisocalendar(year, week, 1)
    except ValueError:
        raise HTTPException(status_code=422, detail="Año o semana inválidos") from None
    start = datetime.combine(monday, settings.workday_start)
    end = datetime.combine(monday + timedelta(days=7), datetime.min.time())
    return start, end


def _box_spec(box: Box) -> BoxSpec:
    return BoxSpec(
        symbol=box.symbol,
        width=box.width,
        length=box.length,
        ect=box.ect,
        flute=box.flute,
        liner=box.liner,
        treatment=bool(box.treatment),
    )


def _sheet_spec(sheet: Sheet) -> SheetSpec:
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


def _segment_to_document(
    segment: ScheduledSegment, program_id: PydanticObjectId, run_key: str, sequence: int
) -> ProductionRun:
    run = segment.run
    return ProductionRun(
        program_id=program_id,
        run_key=run_key,
        sequence=sequence,
        processed_boxes=[
            ProcessedBox(
                order_number=item.order_number,
                arapack_lot=item.arapack_lot,
                symbol=item.symbol,
                quantity=item.quantity,
                output=item.output,
                hierarchy=item.hierarchy,
                part=item.part,
                remaining=item.remaining,
            )
            for item in segment.items
        ],
        sheet=SheetSnapshot(
            id=run.sheet.id,
            roll_width=run.sheet.roll_width,
            p1=run.sheet.p1,
            p2=run.sheet.p2,
            p3=run.sheet.p3,
            ect=list(run.sheet.ect),
        ),
        authorized_refile=run.authorized_refile,
        refile=run.refile,
        treatment=run.treatment,
        linear_meters=segment.linear_meters,
        speed=run.speed,
        scheduled_date=segment.scheduled_date,
        start_time=segment.start,
        end_time=segment.end,
        segment_index=segment.segment_index,
        segment_count=segment.segment_count,
        roll_change=segment.roll_change,
    )


def _documents_to_planned(runs: List[ProductionRun]) -> List[tuple[str, PlannedRun]]:
    """Reconstruye las corridas lógicas (agrupando segmentos) para volver a calendarizarlas."""
    grouped: Dict[str, List[ProductionRun]] = {}
    for run in runs:
        grouped.setdefault(run.run_key, []).append(run)

    planned = []
    for key, segments in grouped.items():
        segments.sort(key=lambda r: r.segment_index)
        first = segments[0]
        totals: Dict[str, int] = defaultdict(int)
        for seg in segments:
            for box in seg.processed_boxes:
                totals[box.arapack_lot] += box.quantity
        items = [
            PlannedItem(
                arapack_lot=box.arapack_lot,
                order_number=box.order_number,
                symbol=box.symbol,
                quantity=totals[box.arapack_lot],
                output=box.output,
                hierarchy=box.hierarchy,
                part=box.part,
                remaining=next(
                    b.remaining for b in segments[-1].processed_boxes
                    if b.arapack_lot == box.arapack_lot
                ),
                length=0,
            )
            for box in first.processed_boxes
        ]
        sheet = SheetSpec(
            id=first.sheet.id,
            roll_width=first.sheet.roll_width,
            ect=tuple(first.sheet.ect),
            speed=first.speed,
            p1=first.sheet.p1,
            p2=first.sheet.p2,
            p3=first.sheet.p3,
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


class ProgramPlanningService:
    # ------------------------------------------------------------ consultas

    @staticmethod
    async def _get_program(year: int, week: int) -> Optional[ProgramPlanning]:
        return await ProgramPlanning.find_one(
            ProgramPlanning.year == year, ProgramPlanning.week == week
        )

    @staticmethod
    async def _runs(program_id: PydanticObjectId) -> List[ProductionRun]:
        return (
            await ProductionRun.find(ProductionRun.program_id == program_id)
            .sort("sequence")
            .to_list()
        )

    @staticmethod
    async def get_program(year: int, week: int) -> ProgramView:
        week_bounds(year, week)  # valida año/semana
        program = await ProgramPlanningService._get_program(year, week)
        if not program:
            return ProgramView(year=year, week=week)
        return ProgramView(
            id=str(program.id),
            **program.model_dump(exclude={"id", "revision_id"}),
            production_runs=await ProgramPlanningService._runs(program.id),
        )

    @staticmethod
    async def runs_for_order(arapack_lot: str) -> List[OrderRun]:
        """Corridas (de cualquier semana) que incluyen el pedido, en orden de horario.

        El número de corrida es su posición en el programa de su semana, igual que en la pantalla.
        """
        runs = await ProductionRun.find({"processed_boxes.arapack_lot": arapack_lot}).sort(
            "start_time"
        ).to_list()
        if not runs:
            return []
        program_ids = list({run.program_id for run in runs})
        programs = {
            p.id: p for p in await ProgramPlanning.find({"_id": {"$in": program_ids}}).to_list()
        }
        numbers: Dict[PydanticObjectId, Dict[str, int]] = {}
        for program_id in program_ids:
            order: Dict[str, int] = {}
            for run in await ProgramPlanningService._runs(program_id):
                order.setdefault(run.run_key, len(order) + 1)
            numbers[program_id] = order
        result = []
        for run in runs:
            program = programs.get(run.program_id)
            if program is None:
                continue
            quantity = sum(b.quantity for b in run.processed_boxes if b.arapack_lot == arapack_lot)
            result.append(
                OrderRun(
                    year=program.year,
                    week=program.week,
                    program_status=program.status,
                    run_number=numbers[run.program_id].get(run.run_key, 0),
                    scheduled_date=run.scheduled_date,
                    start_time=run.start_time,
                    end_time=run.end_time,
                    segment_index=run.segment_index,
                    segment_count=run.segment_count,
                    status=run.status,
                    quantity=quantity,
                )
            )
        return result

    # ----------------------------------------------------------- generación

    @staticmethod
    async def generate(
        year: int, week: int, force: bool = False, now: Optional[datetime] = None
    ) -> ProgramView:
        week_start, week_end = week_bounds(year, week)
        now = now or datetime.now()
        if week_end <= now:
            raise HTTPException(status_code=409, detail="No se puede programar una semana que ya pasó")

        async with _locks[(year, week)]:
            program = await ProgramPlanningService._get_program(year, week)
            if program and program.status == "PUBLICADO" and not force:
                raise HTTPException(
                    status_code=409,
                    detail="El programa ya está publicado. Confirma para regenerarlo.",
                )
            if not program:
                program = ProgramPlanning(year=year, week=week)
                await program.insert()

            existing = await ProgramPlanningService._runs(program.id)
            produced = [r for r in existing if r.status == "PRODUCIDA"]
            await ProductionRun.find(
                ProductionRun.program_id == program.id,
                ProductionRun.status == "PROGRAMADA",
            ).delete()

            later_drafts = await ProgramPlanningService._later_drafts(year, week)
            demands, unassigned, covered = await ProgramPlanningService._build_demands(
                program.id, now, ignore=[p.id for p in later_drafts]
            )
            sheets = [_sheet_spec(s) for s in await SheetRepository.get_all(active_only=True)]
            result = optimize(demands, sheets)
            unassigned += [
                UnassignedOrder(**u.__dict__) for u in result.unassigned
            ]

            start = max(week_start, now)
            previous_sheet = None
            if produced:
                last = max(produced, key=lambda r: r.end_time)
                start = max(start, last.end_time)
                previous_sheet = last.sheet.id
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

            documents = ProgramPlanningService._number_segments(
                timeline.segments, program.id, start_sequence=len(produced) + 1
            )
            if documents:
                await ProductionRun.insert_many(documents)
                # Los borradores de semanas posteriores que también tenían estos
                # pedidos quedan desactualizados: esta semana tiene prioridad.
                lots = list({b.arapack_lot for d in documents for b in d.processed_boxes})
                taken = await ProductionRun.distinct(
                    "program_id",
                    {
                        "program_id": {"$in": [p.id for p in later_drafts]},
                        "processed_boxes.arapack_lot": {"$in": lots},
                        "status": "PROGRAMADA",
                    },
                )
                if taken:
                    await ProgramPlanning.find({"_id": {"$in": taken}}).update(
                        {"$set": {"stale": True}}
                    )

            program.status = "BORRADOR"
            program.stale = False
            program.generated_at = now
            program.unassigned = unassigned
            program.elsewhere = await ProgramPlanningService._elsewhere(covered)
            program.summary = await ProgramPlanningService._summary(produced + documents)
            await program.save()

        return await ProgramPlanningService.get_program(year, week)

    @staticmethod
    def _number_segments(
        segments: Iterable[ScheduledSegment], program_id: PydanticObjectId, start_sequence: int
    ) -> List[ProductionRun]:
        documents = []
        keys: Dict[int, str] = {}
        for offset, segment in enumerate(segments):
            key = keys.setdefault(id(segment.run), uuid.uuid4().hex)
            documents.append(
                _segment_to_document(segment, program_id, key, start_sequence + offset)
            )
        return documents

    @staticmethod
    async def _later_drafts(year: int, week: int) -> List[ProgramPlanning]:
        return await ProgramPlanning.find(
            {
                "status": "BORRADOR",
                "$or": [{"year": {"$gt": year}}, {"year": year, "week": {"$gt": week}}],
            }
        ).to_list()

    @staticmethod
    async def _build_demands(
        program_id: PydanticObjectId, now: datetime, ignore: Optional[List[PydanticObjectId]] = None
    ) -> tuple[List[Demand], List[UnassignedOrder], Dict[PydanticObjectId, int]]:
        """Demandas a programar, pedidos que no se pueden programar y, por programa,
        cuántos pedidos ya quedaron completos en otra semana."""
        purchases = await PurchaseRepository.get_pending_production()
        boxes = {b.symbol: b for b in await BoxRepository.get_by_symbols(
            list({p.symbol for p in purchases}))}
        rows = await ProgramPlanningService._scheduled_elsewhere(
            [program_id, *(ignore or [])], now
        )
        scheduled: Dict[str, int] = defaultdict(int)
        where: Dict[str, PydanticObjectId] = {}
        for row in rows:
            scheduled[row["_id"]["lot"]] += row["quantity"]
            where.setdefault(row["_id"]["lot"], row["_id"]["program"])
        covered: Dict[PydanticObjectId, int] = defaultdict(int)

        demands: List[Demand] = []
        unassigned: List[UnassignedOrder] = []
        for purchase in purchases:
            pending = purchase.pending_production - scheduled.get(purchase.arapack_lot, 0)
            if pending <= 0:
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
                    due=purchase.estimated_delivery_date,
                )
            )
        return demands, unassigned, dict(covered)

    @staticmethod
    async def _elsewhere(covered: Dict[PydanticObjectId, int]) -> List[ScheduledElsewhere]:
        if not covered:
            return []
        programs = await ProgramPlanning.find({"_id": {"$in": list(covered)}}).to_list()
        return sorted(
            (
                ScheduledElsewhere(year=p.year, week=p.week, status=p.status, orders=covered[p.id])
                for p in programs
            ),
            key=lambda e: (e.year, e.week),
        )

    @staticmethod
    async def _scheduled_elsewhere(
        exclude: List[PydanticObjectId], now: datetime
    ) -> List[dict]:
        """Piezas ya programadas (a futuro, sin producir) en otros programas, por pedido.

        No cuentan: los programas en ``exclude`` (el propio y los borradores de
        semanas posteriores) ni las corridas pasadas que nunca se marcaron como
        producidas; esas piezas se vuelven a programar.
        """
        pipeline = [
            {
                "$match": {
                    "program_id": {"$nin": exclude},
                    "status": "PROGRAMADA",
                    "start_time": {"$gte": now},
                }
            },
            {"$unwind": "$processed_boxes"},
            {
                "$group": {
                    "_id": {"lot": "$processed_boxes.arapack_lot", "program": "$program_id"},
                    "quantity": {"$sum": "$processed_boxes.quantity"},
                }
            },
        ]
        return await ProductionRun.aggregate(pipeline).to_list()

    @staticmethod
    async def _summary(runs: List[ProductionRun]) -> ProgramSummary:
        if not runs:
            return ProgramSummary()
        meters = sum(r.linear_meters for r in runs)
        weighted_trim = sum(
            r.linear_meters * r.refile / r.sheet.roll_width * 100 for r in runs
        )
        finish: Dict[str, datetime] = {}
        for run in runs:
            for box in run.processed_boxes:
                finish[box.arapack_lot] = max(finish.get(box.arapack_lot, run.end_time), run.end_time)
        purchases = await Purchase.find({"arapack_lot": {"$in": list(finish)}}).to_list()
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
    async def _program_or_404(program_id: PydanticObjectId) -> ProgramPlanning:
        program = await ProgramPlanning.get(program_id)
        if not program:
            raise HTTPException(status_code=404, detail="Programa no encontrado")
        return program

    @staticmethod
    async def _retime(program: ProgramPlanning, order: Optional[List[str]] = None,
                      now: Optional[datetime] = None) -> None:
        """Recalcula horarios de las corridas pendientes conservando su orden (o ``order``)."""
        now = now or datetime.now()
        runs = await ProgramPlanningService._runs(program.id)
        produced = [r for r in runs if r.status == "PRODUCIDA"]
        pending = [r for r in runs if r.status == "PROGRAMADA"]
        planned = _documents_to_planned(pending)

        if order is not None:
            position = {key: i for i, key in enumerate(order)}
            planned.sort(key=lambda kp: position[kp[0]])

        week_start, week_end = week_bounds(program.year, program.week)
        previous_sheet = None
        if produced:
            # Se encadena desde la última corrida producida; el cambio de rollo
            # (si aplica) lo agrega el calendario.
            last = max(produced, key=lambda r: r.end_time)
            start = max(week_start, last.end_time)
            previous_sheet = last.sheet.id
        else:
            start = max(week_start, min((r.start_time for r in pending), default=week_start))
        # Si se reordena a media semana, no se puede programar en el pasado.
        start = max(start, min(now, week_end))

        # Si se movió una parte antes que otra del mismo pedido, se renumeran.
        renumber_parts([p for _, p in planned])
        timeline = build_timeline([p for _, p in planned], start, limit=week_end,
                                  previous_sheet_id=previous_sheet)
        key_by_run = {id(p): k for k, p in planned}
        documents = []
        for offset, segment in enumerate(timeline.segments):
            documents.append(_segment_to_document(
                segment, program.id, key_by_run[id(segment.run)], len(produced) + 1 + offset
            ))

        overflow = {item.arapack_lot for _, items, _ in timeline.overflow for item in items}
        await ProductionRun.find(
            ProductionRun.program_id == program.id, ProductionRun.status == "PROGRAMADA"
        ).delete()
        if documents:
            await ProductionRun.insert_many(documents)
        if overflow:
            program.stale = True
        program.summary = await ProgramPlanningService._summary(produced + documents)
        await program.save()

    @staticmethod
    async def reorder(program_id: PydanticObjectId, run_keys: List[str]) -> ProgramView:
        program = await ProgramPlanningService._program_or_404(program_id)
        pending_keys = {
            r.run_key for r in await ProgramPlanningService._runs(program.id)
            if r.status == "PROGRAMADA"
        }
        if set(run_keys) != pending_keys or len(run_keys) != len(pending_keys):
            raise HTTPException(
                status_code=422,
                detail="El nuevo orden debe incluir exactamente las corridas pendientes",
            )
        await ProgramPlanningService._retime(program, order=run_keys)
        return await ProgramPlanningService.get_program(program.year, program.week)

    @staticmethod
    async def delete_run(program_id: PydanticObjectId, run_key: str) -> ProgramView:
        program = await ProgramPlanningService._program_or_404(program_id)
        segments = await ProductionRun.find(
            ProductionRun.program_id == program.id, ProductionRun.run_key == run_key
        ).to_list()
        if not segments:
            raise HTTPException(status_code=404, detail="Corrida no encontrada")
        if any(s.status == "PRODUCIDA" for s in segments):
            raise HTTPException(status_code=409, detail="No se puede quitar una corrida ya producida")
        await ProductionRun.find(
            ProductionRun.program_id == program.id, ProductionRun.run_key == run_key
        ).delete()
        await ProgramPlanningService._retime(program)
        return await ProgramPlanningService.get_program(program.year, program.week)

    @staticmethod
    async def publish(program_id: PydanticObjectId) -> ProgramView:
        program = await ProgramPlanningService._program_or_404(program_id)
        if not await ProductionRun.find(ProductionRun.program_id == program.id).count():
            raise HTTPException(status_code=409, detail="El programa no tiene corridas")
        program.status = "PUBLICADO"
        program.published_at = datetime.now()
        await program.save()
        return await ProgramPlanningService.get_program(program.year, program.week)

    @staticmethod
    async def set_run_status(run_id: PydanticObjectId, status: RunStatus) -> ProductionRun:
        """Marca un segmento como producido (o lo revierte) y actualiza los pedidos."""
        run = await ProductionRun.get(run_id)
        if not run:
            raise HTTPException(status_code=404, detail="Corrida no encontrada")
        if run.status == status:
            return run

        sign = 1 if status == "PRODUCIDA" else -1
        for box in run.processed_boxes:
            purchase = await PurchaseRepository.get_by_arapack_lot(box.arapack_lot)
            if not purchase:
                continue
            purchase.produced_quantity = max(0, purchase.produced_quantity + sign * box.quantity)
            if purchase.produced_quantity >= purchase.quantity:
                purchase.production_status = "PRODUCIDO"
            elif purchase.produced_quantity > 0:
                purchase.production_status = "PARCIAL"
            else:
                purchase.production_status = "PENDIENTE"
            await purchase.save()

        run.status = status
        run.produced_at = datetime.now() if status == "PRODUCIDA" else None
        await run.save()
        return run

    @staticmethod
    async def mark_stale_for_order(arapack_lot: str) -> None:
        """Marca como desactualizados los programas que incluyen el pedido."""
        program_ids = await ProductionRun.distinct(
            "program_id",
            {"processed_boxes.arapack_lot": arapack_lot, "status": "PROGRAMADA"},
        )
        if program_ids:
            await ProgramPlanning.find({"_id": {"$in": program_ids}}).update(
                {"$set": {"stale": True}}
            )
