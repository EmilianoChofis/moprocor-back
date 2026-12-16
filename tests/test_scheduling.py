"""Pruebas del optimizador y del calendario (sin base de datos)."""

from datetime import datetime, timedelta

import pytest

from config.settings import settings
from scheduling.optimizer import BoxSpec, Demand, SheetSpec, optimize
from scheduling.timeline import build_timeline, next_work_moment


def box(symbol, width, length=100.0, ect=21, treatment=False, flute="C", liner="KRAFT"):
    return BoxSpec(symbol, width, length, ect, flute, liner, treatment)


def demand(lot, b, pending, due_days=5):
    return Demand(
        arapack_lot=lot,
        order_number=f"OC-{lot}",
        client="DEGASA",
        box=b,
        pending=pending,
        due=datetime(2026, 1, 5) + timedelta(days=due_days),
    )


SHEET_133 = SheetSpec("s133", 133, (19, 21), 80)
SHEET_110 = SheetSpec("s110", 110, (21,), 100)


def test_single_box_picks_lowest_trim_and_respects_rules():
    # 31.5 cm x 4 salidas = 126 -> refile 7 en el rollo de 133 (dentro de 4–8).
    result = optimize([demand("1", box("A", 31.5), 4000)], [SHEET_133])
    assert not result.unassigned
    run = result.runs[0]
    assert run.items[0].output == 4
    assert run.refile == pytest.approx(7)
    assert run.authorized_refile is False
    assert sum(i.output for i in run.items) <= settings.max_outputs
    # metros = 4000 * 100 / 100 / 4
    assert run.linear_meters == pytest.approx(1000)


def test_pairs_compatible_boxes_to_reduce_waste():
    # Sola, la caja A (40 cm) deja 13 cm de refile (3 salidas). Con B (9 cm) baja a 4.
    a = demand("A1", box("A", 40), 3000, due_days=1)
    b = demand("B1", box("B", 9), 10000, due_days=3)
    result = optimize([a, b], [SHEET_133])
    first = result.runs[0]
    assert {i.symbol for i in first.items} == {"A", "B"}
    assert first.refile == pytest.approx(4)
    assert first.items[0].hierarchy == "priority" and first.items[0].symbol == "A"
    # Toda la cantidad se produce entre todas las corridas
    produced = {}
    for run in result.runs:
        for item in run.items:
            produced[item.arapack_lot] = produced.get(item.arapack_lot, 0) + item.quantity
    assert produced == {"A1": 3000, "B1": 10000}


def test_does_not_mix_incompatible_boxes():
    a = demand("A1", box("A", 40), 3000)
    b = demand("B1", box("B", 9, treatment=True), 10000)
    c = demand("C1", box("C", 9, ect=19), 10000)
    result = optimize([a, b, c], [SHEET_133])
    for run in result.runs:
        specs = {(i.symbol) for i in run.items}
        assert len(specs) == 1


def test_remaining_is_carried_to_next_part():
    a = demand("A1", box("A", 40), 1000, due_days=1)  # 333.3 m a 3 salidas
    b = demand("B1", box("B", 9), 50000, due_days=2)
    result = optimize([a, b], [SHEET_133])
    b_items = [i for r in result.runs for i in r.items if i.arapack_lot == "B1"]
    assert [i.part for i in b_items] == list(range(1, len(b_items) + 1))
    assert b_items[-1].remaining == 0
    assert sum(i.quantity for i in b_items) == 50000


def test_unassignable_box_is_reported():
    too_wide = demand("W1", box("W", 130), 100)
    result = optimize([too_wide], [SHEET_133])
    assert not result.runs
    assert result.unassigned[0].arapack_lot == "W1"
    assert "ancho" in result.unassigned[0].reason


def test_refile_over_max_is_flagged_only_when_no_better_option():
    # 60 cm x 2 = 120 -> refile 13 en 133: requiere autorización.
    result = optimize([demand("1", box("A", 60), 1000)], [SHEET_133])
    assert result.runs[0].authorized_refile is True
    # Con un rollo de 128 (refile 8) ya no se requiere.
    sheet_128 = SheetSpec("s128", 128, (21,), 80)
    result = optimize([demand("1", box("A", 60), 1000)], [SHEET_133, sheet_128])
    assert result.runs[0].sheet.id == "s128"
    assert result.runs[0].authorized_refile is False


def test_treatment_reduces_speed():
    result = optimize([demand("1", box("A", 31.5, treatment=True), 4000)], [SHEET_133])
    assert result.runs[0].speed == pytest.approx(80 * settings.treatment_speed_factor)


def test_urgent_orders_go_first():
    late = demand("L", box("L", 31.5), 1000, due_days=10)
    soon = demand("S", box("S", 31.5, ect=19), 1000, due_days=1)
    result = optimize([late, soon], [SHEET_133])
    assert result.runs[0].items[0].arapack_lot == "S"


# ---------------------------------------------------------------- calendario

MONDAY = datetime(2026, 1, 5, 8, 30)


def test_runs_are_chained_and_split_at_end_of_day():
    # 1000 m a 1 m/min = 1000 min; el turno dura 810 min (8:30–22:00).
    sheet = SheetSpec("slow", 133, (21,), 1)
    result = optimize([demand("1", box("A", 31.5, length=400), 1000)], [sheet])
    timeline = build_timeline(result.runs, MONDAY)
    segs = timeline.segments
    assert len(segs) == 2
    assert segs[0].end == datetime(2026, 1, 5, 22, 0)
    assert segs[1].start == datetime(2026, 1, 6, 8, 30)
    assert sum(i.quantity for s in segs for i in s.items) == 1000
    assert segs[-1].items[0].remaining == 0
    assert segs[0].items[0].remaining == 1000 - segs[0].items[0].quantity


def test_roll_change_time_is_reserved():
    a = demand("A", box("A", 31.5), 800, due_days=1)
    b = demand("B", box("B", 50, ect=19), 800, due_days=2)
    s2 = SheetSpec("other", 104, (19,), 80)
    result = optimize([a, b], [SHEET_110, s2])
    timeline = build_timeline(result.runs, MONDAY)
    first, second = timeline.segments
    assert second.roll_change
    assert (second.start - first.end) == timedelta(minutes=settings.roll_change_minutes)


def test_sunday_is_skipped_and_limit_produces_overflow():
    saturday_night = datetime(2026, 1, 10, 21, 0)
    assert next_work_moment(datetime(2026, 1, 10, 23, 0)) == datetime(2026, 1, 12, 8, 30)
    sheet = SheetSpec("slow", 133, (21,), 1)
    result = optimize([demand("1", box("A", 31.5, length=400), 1000)], [sheet])
    limit = datetime(2026, 1, 10, 22, 0)
    timeline = build_timeline(result.runs, saturday_night, limit=limit)
    assert len(timeline.segments) == 1
    scheduled = timeline.segments[0].items[0].quantity
    (_, rest, meters), = timeline.overflow
    assert scheduled + rest[0].quantity == 1000
    assert meters > 0


# ------------------------------------------------------------ secuenciación

def test_runs_with_same_roll_are_grouped_within_due_window():
    s1 = SheetSpec("s1", 133, (21,), 80)
    s2 = SheetSpec("s2", 133, (19,), 80)
    demands = [
        demand("A", box("A", 31.5), 1000, due_days=1),
        demand("B", box("B", 31.5, ect=19), 1000, due_days=1),
        demand("C", box("C", 31.5), 1000, due_days=2),
        demand("D", box("D", 31.5, ect=19), 1000, due_days=2),
    ]
    runs = optimize(demands, [s1, s2]).runs
    sheets = [r.sheet.id for r in runs]
    changes = sum(1 for a, b in zip(sheets, sheets[1:]) if a != b)
    assert changes == 1


def test_far_future_runs_do_not_jump_ahead_of_urgent_ones():
    s1 = SheetSpec("s1", 133, (21,), 80)
    s2 = SheetSpec("s2", 133, (19,), 80)
    demands = [
        demand("A", box("A", 31.5), 1000, due_days=1),
        demand("B", box("B", 31.5, ect=19), 1000, due_days=2),
        demand("C", box("C", 31.5), 1000, due_days=20),
    ]
    runs = optimize(demands, [s1, s2]).runs
    assert [r.items[0].arapack_lot for r in runs] == ["A", "B", "C"]


def test_parts_stay_in_order_after_sequencing():
    a = demand("A1", box("A", 40), 1000, due_days=1)
    b = demand("B1", box("B", 9), 50000, due_days=2)
    runs = optimize([a, b], [SHEET_133]).runs
    for lot in ("A1", "B1"):
        items = [i for r in runs for i in r.items if i.arapack_lot == lot]
        assert [i.part for i in items] == list(range(1, len(items) + 1))
        remaining = [i.remaining for i in items]
        assert remaining == sorted(remaining, reverse=True) and remaining[-1] == 0


def test_short_tails_are_absorbed_into_the_combination():
    # A necesita 333.3 m (3 salidas) y B 300 m (1 salida): la cola de 33 m se absorbe.
    a = demand("A1", box("A", 40), 1000, due_days=1)
    b = demand("B1", box("B", 9), 300, due_days=2)
    runs = optimize([a, b], [SHEET_133]).runs
    assert len(runs) == 1
    assert {i.arapack_lot: i.quantity for i in runs[0].items} == {"A1": 1000, "B1": 300}
    # Con 333.3 m de 1 salida salen 333 piezas de B: 33 más de las pedidas.
    assert {i.arapack_lot: i.surplus for i in runs[0].items} == {"A1": 0, "B1": 33}


def test_surplus_is_reported_once_when_the_run_is_split():
    a = demand("A1", box("A", 40), 1000, due_days=1)
    b = demand("B1", box("B", 9), 300, due_days=2)
    runs = optimize([a, b], [SHEET_133]).runs
    # Faltan 2 minutos para terminar el turno: la corrida sigue al día siguiente.
    segments = build_timeline(runs, datetime(2026, 1, 5, 21, 58)).segments
    assert len(segments) == 2
    assert [i.surplus for s in segments for i in s.items if i.arapack_lot == "B1"] == [0, 33]
    assert sum(i.quantity for s in segments for i in s.items if i.arapack_lot == "B1") == 300
