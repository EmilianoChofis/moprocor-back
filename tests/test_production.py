"""Captura de producción real: piezas buenas, merma, metros y horas."""

from datetime import timedelta

import pytest

from tests.test_api import create_box, create_purchase, create_sheet, next_week, week_url
from utils import timez

pytestmark = pytest.mark.asyncio


async def one_run(api, quantity=2000):
    """Programa con una sola corrida del pedido LA."""
    await create_sheet(api)
    await create_box(api, symbol="A", width="31.5")
    await create_purchase(api, "LA", symbol="A", quantity=quantity, due_days=8)
    program = (await api.post(f"{week_url(next_week())}/generate")).json()
    assert len(program["production_runs"]) == 1
    return program["production_runs"][0]


def report(good, scrap=None, lot="LA", **extra):
    return {"status": "PRODUCIDA", "production": {
        "items": [{"arapack_lot": lot, "good_quantity": good, "scrap_quantity": scrap}], **extra}}


async def order(api):
    return (await api.get("/v1/orders/LA")).json()


async def program_now(api):
    return (await api.get(week_url(next_week()))).json()


async def test_short_run_leaves_the_rest_pending(api):
    run = await one_run(api)
    end = timez.now().replace(microsecond=0) - timedelta(minutes=5)
    start = end - timedelta(minutes=30)
    response = await api.patch(f"/v1/runs/{run['id']}", json=report(
        1900, 100, actual_meters=520.5, actual_start=start.isoformat(),
        actual_end=end.isoformat(), notes=" Se reventó el papel "))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["processed_boxes"][0]["good_quantity"] == 1900
    assert body["actual_end"] == end.isoformat() and body["production_notes"] == "Se reventó el papel"

    purchase = await order(api)
    assert purchase["produced_quantity"] == 1900 and purchase["production_status"] == "PARCIAL"
    program = await program_now(api)
    assert program["stale"] is True
    assert program["production"] == {
        "planned_pieces": 2000, "good_pieces": 1900, "scrap_pct": 5.0,
        "planned_meters": run["linear_meters"], "actual_meters": 520.5,
    }
    where = (await api.get("/v1/orders/LA/runs")).json()
    assert where[0]["quantity"] == 2000 and where[0]["good_quantity"] == 1900

    # Al regenerar se programan solo las piezas que faltaron.
    again = (await api.post(f"{week_url(next_week())}/generate")).json()
    pending = [b["quantity"] for r in again["production_runs"] if r["status"] == "PROGRAMADA"
               for b in r["processed_boxes"]]
    assert pending == [100] and again["stale"] is False


async def test_correct_and_undo_keep_order_exact(api):
    run = await one_run(api)
    url = f"/v1/runs/{run['id']}"
    await api.patch(url, json=report(1500))
    await api.patch(url, json=report(2050, 10))  # corrección, no se suma dos veces
    purchase = await order(api)
    assert purchase["produced_quantity"] == 2050 and purchase["production_status"] == "PRODUCIDO"

    # Repetir sin datos no borra la captura.
    same = (await api.patch(url, json={"status": "PRODUCIDA"})).json()
    assert same["processed_boxes"][0]["good_quantity"] == 2050

    # Con piezas de más se puede cambiar solo la fecha (el formulario manda la misma cantidad).
    moved = await api.patch("/v1/orders/LA", json={
        "estimated_delivery_date": (timez.now() + timedelta(days=12)).isoformat(), "quantity": 2000})
    assert moved.status_code == 200, moved.text

    undone = (await api.patch(url, json={"status": "PROGRAMADA"})).json()
    assert undone["processed_boxes"][0]["good_quantity"] is None
    purchase = await order(api)
    assert purchase["produced_quantity"] == 0 and purchase["production_status"] == "PENDIENTE"


async def test_without_report_uses_the_plan_but_scrap_stays_unknown(api):
    run = await one_run(api)
    body = (await api.patch(f"/v1/runs/{run['id']}", json={"status": "PRODUCIDA"})).json()
    box = body["processed_boxes"][0]
    assert box["good_quantity"] == 2000 and box["scrap_quantity"] is None
    program = await program_now(api)
    assert program["stale"] is False
    assert program["production"]["scrap_pct"] is None
    assert program["production"]["actual_meters"] is None


async def test_invalid_reports_change_nothing(api, viewer):
    run = await one_run(api)
    url = f"/v1/runs/{run['id']}"
    now = timez.now()
    bad = [
        report(-1),
        report(10, lot="OTRO"),
        report(10, actual_meters=0),
        report(10, actual_start=now.isoformat(), actual_end=(now - timedelta(hours=1)).isoformat()),
        report(10, actual_end=(now + timedelta(hours=1)).isoformat()),
        {**report(10), "status": "PROGRAMADA"},
    ]
    for body in bad:
        assert (await api.patch(url, json=body)).status_code == 422, body
    assert (await viewer.patch(url, json=report(10))).status_code == 403
    assert (await order(api))["produced_quantity"] == 0


async def test_run_produced_early_leaves_no_gap_in_the_schedule(api):
    await create_sheet(api)
    for i, symbol in enumerate("ABC"):
        await create_box(api, symbol=symbol, width="31.5", liner=symbol)  # no se combinan
        await create_purchase(api, f"L{symbol}", symbol=symbol, quantity=40000, due_days=8 + i)
    program = (await api.post(f"{week_url(next_week())}/generate")).json()
    runs = program["production_runs"]
    shift_start = runs[0]["start_time"]
    assert len(runs) == 3

    # La última se adelanta y se registra hoy, sin capturar la hora de término.
    early = runs[2]
    await api.patch(f"/v1/runs/{early['id']}", json={"status": "PRODUCIDA"})
    after = (await api.put(f"/v1/programs/{program['id']}/order", json={
        "run_keys": [runs[1]["run_key"], runs[0]["run_key"]]})).json()["production_runs"]
    assert [r["run_key"] for r in after] == [early["run_key"], runs[1]["run_key"], runs[0]["run_key"]]
    assert [r["sequence"] for r in after] == [1, 2, 3]
    # Las pendientes arrancan con el turno, no después de la hora planeada de la adelantada.
    assert after[1]["start_time"] == shift_start
    assert after[2]["start_time"] == after[1]["end_time"]
