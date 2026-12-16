"""
Optimizador de corridas para la corrugadora.

Toma los pedidos pendientes y los rollos disponibles y decide, pedido por pedido
(del más urgente al menos urgente), qué combinación de una o dos cajas, en qué
rollo y con cuántas salidas desperdicia menos papel (refile).

Reglas que aplica (configurables en ``config.settings``):

* Una corrida lleva uno o dos diseños de caja; las salidas suman como máximo
  ``max_outputs`` (4).
* Dos cajas solo se combinan si comparten ECT, flauta, liner y tratamiento.
* La caja debe tener un ECT que el rollo pueda fabricar.
* ``refile = ancho_rollo - Σ(ancho_caja × salidas)``; debe ser al menos
  ``min_refile_cm``. Si supera ``max_refile_cm`` la corrida queda marcada como
  ``authorized_refile`` (requiere autorización) y solo se elige si no hay una
  opción dentro del rango.
* Metros lineales = cantidad × largo / 100 / salidas.
* Con tratamiento antihumedad la velocidad se reduce (``treatment_speed_factor``).

En una combinación, la corrida dura lo que tarde en terminarse el primero de
los dos pedidos; lo que le falte al otro queda como remanente y se vuelve a
programar en otra corrida (``part`` 2, 3, ...), sola o combinada con otro pedido.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Optional

from config.settings import settings

# Las combinaciones demasiado cortas no compensan el cambio de cuchillas.
MIN_COMBO_METERS = 100
# Un pedido solo se combina con otro cuya entrega no esté a más de N días.
COMBO_HORIZON_DAYS = 21
# Diferencia de refile (en %) que se considera "igual" para preferir no cambiar de rollo.
TRIM_TOLERANCE_PCT = 0.5
# Si a una combinación le quedaría una "cola" más corta que esto, se corre completa
# para no dejar corridas sueltas de unos cuantos metros.
MIN_TAIL_METERS = 150
# Al ordenar las corridas, se agrupan las del mismo rollo siempre que su entrega
# no esté a más de este tiempo de la corrida más urgente pendiente.
SEQUENCE_WINDOW_HOURS = 48


@dataclass(frozen=True)
class BoxSpec:
    """Características de fabricación de una caja."""

    symbol: str
    width: float  # cm, a lo ancho del rollo
    length: float  # cm, en dirección de la máquina
    ect: int
    flute: str
    liner: str
    treatment: bool

    def compatible_with(self, other: "BoxSpec") -> bool:
        """Dos cajas pueden ir en la misma corrida si son del mismo cartón."""
        return (
            self.ect == other.ect
            and self.flute.strip().upper() == other.flute.strip().upper()
            and self.liner.strip().upper() == other.liner.strip().upper()
            and self.treatment == other.treatment
        )


@dataclass(frozen=True)
class SheetSpec:
    """Un rollo/configuración de papel de la corrugadora."""

    id: str
    roll_width: float  # cm
    ect: tuple[int, ...]
    speed: float  # m/min
    p1: int = 0
    p2: int = 0
    p3: int = 0
    boxes: tuple[str, ...] = ()  # símbolos de cajas que "casan" bien con este rollo

    def accepts(self, box: BoxSpec) -> bool:
        return box.ect in self.ect and box.width + settings.min_refile_cm <= self.roll_width


def single_box_fit(sheet: SheetSpec, box: BoxSpec) -> Optional[tuple[int, float]]:
    """Salidas y refile si la caja va sola en el rollo (las más salidas posibles).

    Es la misma cuenta que usa el optimizador antes de buscar una caja para combinar;
    ``None`` si el rollo no acepta la caja.
    """
    if not sheet.accepts(box):
        return None
    outputs = min(settings.max_outputs, math.floor((sheet.roll_width - settings.min_refile_cm) / box.width))
    if outputs < 1:
        return None
    return outputs, round(sheet.roll_width - box.width * outputs, 1)


@dataclass
class Demand:
    """Cantidad pendiente de producir de un pedido."""

    arapack_lot: str
    order_number: str
    client: str
    box: BoxSpec
    pending: int  # piezas por producir
    due: Optional[datetime]
    next_part: int = 1

    def meters_needed(self, outputs: int) -> float:
        return self.pending * self.box.length / 100 / outputs


@dataclass
class PlannedItem:
    """Una caja dentro de una corrida."""

    arapack_lot: str
    order_number: str
    symbol: str
    quantity: int
    output: int
    hierarchy: str  # "priority" | "complement"
    part: int
    remaining: int  # piezas del pedido que quedan pendientes después de esta corrida
    length: float  # cm, para repartir cantidades si la corrida se parte en días
    surplus: int = 0  # piezas que salen de más por alargar la corrida hasta terminar el otro pedido


@dataclass
class PlannedRun:
    """Una corrida propuesta, todavía sin horario."""

    sheet: SheetSpec
    items: list[PlannedItem]
    refile: float
    authorized_refile: bool
    treatment: bool
    linear_meters: float
    speed: float  # m/min efectiva
    due: Optional[datetime] = None  # entrega más cercana entre sus pedidos

    @property
    def duration_minutes(self) -> float:
        return self.linear_meters / self.speed

    @property
    def trim_pct(self) -> float:
        return self.refile / self.sheet.roll_width * 100


@dataclass
class Unassigned:
    """Pedido que no se pudo programar y por qué."""

    arapack_lot: str
    symbol: str
    pending: int
    reason: str


@dataclass
class OptimizationResult:
    runs: list[PlannedRun] = field(default_factory=list)
    unassigned: list[Unassigned] = field(default_factory=list)


@dataclass(frozen=True)
class _Option:
    sheet: SheetSpec
    first_out: int
    second: Optional[Demand]
    second_out: int
    refile: float


def _urgency_key(demand: Demand):
    due = demand.due or datetime.max
    return (due, -demand.pending, demand.arapack_lot)


def _enumerate_options(
    first: Demand, pool: list[Demand], sheets: list[SheetSpec]
) -> list[_Option]:
    options: list[_Option] = []
    max_out = settings.max_outputs
    min_refile = settings.min_refile_cm

    partners = [
        d
        for d in pool
        if d is not first
        and d.box.compatible_with(first.box)
        and _within_horizon(first, d)
    ]

    for sheet in sheets:
        if not sheet.accepts(first.box):
            continue
        for out_a in range(1, max_out + 1):
            refile_a = sheet.roll_width - first.box.width * out_a
            if refile_a < min_refile:
                break
            options.append(_Option(sheet, out_a, None, 0, refile_a))
            for partner in partners:
                if partner.box.ect not in sheet.ect:
                    continue
                for out_b in range(1, max_out - out_a + 1):
                    refile_b = refile_a - partner.box.width * out_b
                    if refile_b < min_refile:
                        break
                    meters = min(first.meters_needed(out_a), partner.meters_needed(out_b))
                    if meters < MIN_COMBO_METERS:
                        continue
                    options.append(_Option(sheet, out_a, partner, out_b, refile_b))
    return options


def _within_horizon(first: Demand, other: Demand) -> bool:
    if first.due is None or other.due is None:
        return True
    return (other.due - first.due).days <= COMBO_HORIZON_DAYS


def _score(option: _Option, first: Demand, last_sheet_id: Optional[str]):
    """Menor es mejor. Orden de prioridad de los criterios:

    1. Que no requiera autorización de refile.
    2. Menor porcentaje de refile (en escalones de TRIM_TOLERANCE_PCT).
    3. No cambiar de rollo respecto a la corrida anterior.
    4. Que el rollo esté asociado a la caja.
    5. Terminar antes el pedido urgente (más salidas para él).
    6. El complemento con la entrega más cercana.
    """
    needs_auth = option.refile > settings.max_refile_cm
    trim_pct = option.refile / option.sheet.roll_width * 100
    trim_bucket = math.floor(trim_pct / TRIM_TOLERANCE_PCT)
    roll_change = option.sheet.id != last_sheet_id
    not_associated = first.box.symbol not in option.sheet.boxes
    meters = first.meters_needed(option.first_out)
    if option.second is not None:
        partner_due = option.second.due or datetime.max
    else:
        partner_due = datetime.max
    return (
        needs_auth,
        trim_bucket,
        roll_change,
        not_associated,
        round(meters),
        partner_due,
        option.sheet.id,
    )


def _build_run(option: _Option, first: Demand) -> PlannedRun:
    sheet = option.sheet
    meters_first = first.meters_needed(option.first_out)
    surplus: dict[int, int] = {}

    if option.second is None:
        meters = meters_first
        produced = {id(first): first.pending}
    else:
        second = option.second
        meters_second = second.meters_needed(option.second_out)
        meters = min(meters_first, meters_second)
        if max(meters_first, meters_second) - meters < MIN_TAIL_METERS:
            # La cola sería muy corta: se corre hasta terminar ambos pedidos.
            meters = max(meters_first, meters_second)
        produced = {}
        for demand, out, needed in (
            (first, option.first_out, meters_first),
            (second, option.second_out, meters_second),
        ):
            if needed <= meters:
                produced[id(demand)] = demand.pending
                # La máquina no para una sola salida: siguen saliendo piezas de este pedido.
                extra = math.floor((meters - needed) * 100 * out / demand.box.length + 1e-6)
                surplus[id(demand)] = extra
            else:
                pieces = math.floor(meters * 100 * out / demand.box.length)
                produced[id(demand)] = min(demand.pending, pieces)

    items = []
    pairs = [(first, option.first_out, "priority")]
    if option.second is not None:
        pairs.append((option.second, option.second_out, "complement"))
    for demand, out, hierarchy in pairs:
        quantity = produced[id(demand)]
        items.append(
            PlannedItem(
                arapack_lot=demand.arapack_lot,
                order_number=demand.order_number,
                symbol=demand.box.symbol,
                quantity=quantity,
                output=out,
                hierarchy=hierarchy,
                part=demand.next_part,
                remaining=demand.pending - quantity,
                length=demand.box.length,
                surplus=surplus.get(id(demand), 0),
            )
        )

    speed = sheet.speed * (settings.treatment_speed_factor if first.box.treatment else 1)
    dues = [d.due for d in (first, option.second) if d is not None and d.due is not None]
    return PlannedRun(
        sheet=sheet,
        items=items,
        refile=round(option.refile, 2),
        authorized_refile=option.refile > settings.max_refile_cm,
        treatment=first.box.treatment,
        linear_meters=round(meters, 1),
        speed=round(speed, 2),
        due=min(dues) if dues else None,
    )


def sequence_runs(runs: list[PlannedRun]) -> list[PlannedRun]:
    """Ordena las corridas para cambiar de rollo lo menos posible sin descuidar entregas.

    Siempre se toma en cuenta la corrida pendiente más urgente; entre las que
    vencen dentro de ``SEQUENCE_WINDOW_HOURS`` respecto a ella se prefiere
    seguir con el mismo rollo (y el mismo tratamiento) que la anterior.
    """
    window = timedelta(hours=SEQUENCE_WINDOW_HOURS)
    pending = sorted(runs, key=lambda r: (r.due or datetime.max))
    ordered: list[PlannedRun] = []
    current: Optional[PlannedRun] = None
    while pending:
        anchor = pending[0].due or datetime.max
        limit = anchor + window if anchor != datetime.max else anchor
        candidates = [r for r in pending if (r.due or datetime.max) <= limit]
        pick = candidates[0]
        if current is not None:
            same_roll = [r for r in candidates if r.sheet.id == current.sheet.id]
            same_setup = [r for r in same_roll if r.treatment == current.treatment]
            pick = (same_setup or same_roll or [pick])[0]
        else:
            # Empieza con el rollo que más corridas urgentes tiene.
            counts: dict[str, int] = {}
            for r in candidates:
                counts[r.sheet.id] = counts.get(r.sheet.id, 0) + 1
            best = max(counts, key=lambda k: counts[k])
            pick = next(r for r in candidates if r.sheet.id == best)
        ordered.append(pick)
        pending.remove(pick)
        current = pick
    renumber_parts(ordered)
    return ordered


def renumber_parts(runs: list[PlannedRun]) -> None:
    """Numera las partes de cada pedido en el orden final y recalcula el remanente."""
    totals: dict[str, int] = {}
    leftover: dict[str, int] = {}
    for run in runs:
        for item in run.items:
            totals[item.arapack_lot] = totals.get(item.arapack_lot, 0) + item.quantity
            leftover[item.arapack_lot] = min(leftover.get(item.arapack_lot, item.remaining),
                                             item.remaining)
    produced: dict[str, int] = {}
    parts: dict[str, int] = {}
    for run in runs:
        for item in run.items:
            lot = item.arapack_lot
            produced[lot] = produced.get(lot, 0) + item.quantity
            parts[lot] = parts.get(lot, 0) + 1
            item.part = parts[lot]
            item.remaining = totals[lot] + leftover[lot] - produced[lot]


def optimize(demands: list[Demand], sheets: list[SheetSpec]) -> OptimizationResult:
    """Genera la lista de corridas (sin horario) para los pedidos dados.

    Las combinaciones se deciden del pedido más urgente al menos urgente y
    luego se ordenan con ``sequence_runs`` para agrupar por rollo.
    """
    result = OptimizationResult()
    pool = sorted(
        (d for d in demands if d.pending > 0), key=_urgency_key
    )
    active_sheets = [s for s in sheets if s.speed > 0 and s.roll_width > 0]
    last_sheet_id: Optional[str] = None

    while pool:
        first = pool[0]
        options = _enumerate_options(first, pool, active_sheets)
        if not options:
            result.unassigned.append(
                Unassigned(
                    arapack_lot=first.arapack_lot,
                    symbol=first.box.symbol,
                    pending=first.pending,
                    reason=_explain_no_option(first, active_sheets),
                )
            )
            pool.pop(0)
            continue

        best = min(options, key=lambda o: _score(o, first, last_sheet_id))
        run = _build_run(best, first)
        result.runs.append(run)
        last_sheet_id = best.sheet.id

        for item in run.items:
            demand = first if item.arapack_lot == first.arapack_lot else best.second
            demand.pending -= item.quantity
            demand.next_part += 1
        pool = [d for d in pool if d.pending > 0]

    result.runs = sequence_runs(result.runs)
    return result


def _explain_no_option(demand: Demand, sheets: list[SheetSpec]) -> str:
    if not sheets:
        return "No hay rollos activos"
    by_ect = [s for s in sheets if demand.box.ect in s.ect]
    if not by_ect:
        return f"Ningún rollo activo fabrica ECT {demand.box.ect}"
    widest = max(s.roll_width for s in by_ect)
    return (
        f"La caja mide {demand.box.width} cm de ancho y el rollo más ancho con ECT "
        f"{demand.box.ect} mide {widest} cm (se necesitan {settings.min_refile_cm} cm de refile)"
    )
