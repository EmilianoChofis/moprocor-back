"""Garantías que da PostgreSQL: transacciones, concurrencia, zona horaria, dinero y bitácora."""

import asyncio
from datetime import datetime, timedelta

import pytest

from scheduling import timeline
from services import program_planning_service
from tests.test_api import create_box, create_purchase, create_sheet, next_week

pytestmark = pytest.mark.asyncio


async def test_failed_generation_keeps_previous_program(api, monkeypatch):
    """Si algo falla a media generación, el programa anterior queda intacto (rollback)."""
    await create_sheet(api)
    await create_box(api, symbol="A", width="31.5")
    await create_purchase(api, "LA", symbol="A", quantity=2000, due_days=8)
    before = (await api.post("/program/generate", params=next_week())).json()
    assert before["production_runs"]

    def boom(*_args, **_kwargs):
        raise RuntimeError("falla simulada después de borrar las corridas")

    monkeypatch.setattr(program_planning_service, "build_timeline", boom)
    # El cliente de pruebas relanza el error del servidor (en producción es un 500).
    with pytest.raises(RuntimeError):
        await api.post("/program/generate", params=next_week())
    monkeypatch.setattr(program_planning_service, "build_timeline", timeline.build_timeline)

    after = (await api.get("/program/week", params=next_week())).json()
    assert [r["_id"] for r in after["production_runs"]] == [r["_id"] for r in before["production_runs"]]


async def test_concurrent_produced_marks_do_not_lose_quantities(api):
    """Dos segmentos del mismo pedido marcados al mismo tiempo: se suman los dos."""
    await create_sheet(api, roll_width=133, speed=10)  # lento: la corrida se parte en días
    await create_box(api, symbol="A", width="31.5")
    await create_purchase(api, "LA", symbol="A", quantity=120000, due_days=8)
    program = (await api.post("/program/generate", params=next_week())).json()
    segments = [r for r in program["production_runs"]
                if any(b["arapack_lot"] == "LA" for b in r["processed_boxes"])][:2]
    assert len(segments) == 2

    responses = await asyncio.gather(*(
        api.patch(f"/program/runs/{s['_id']}/status", json={"status": "PRODUCIDA"})
        for s in segments
    ))
    assert all(r.status_code == 200 for r in responses)
    expected = sum(b["quantity"] for s in segments for b in s["processed_boxes"]
                   if b["arapack_lot"] == "LA")
    purchase = (await api.get("/purchases/getByArapackLot", params={"arapack_lot": "LA"})).json()
    assert purchase["produced_quantity"] == expected
    assert purchase["production_status"] == "PARCIAL"


async def test_dates_are_returned_in_plant_time(api):
    await create_box(api)
    # Sin zona horaria: se toma como hora local de la planta.
    response = await api.post("/purchases/create", json={
        "receipt_date": "2026-03-02T09:15:00", "order_number": "OC-1", "client": "DEGASA",
        "symbol": "DEG CE-10", "ect": 21, "quantity": 10,
        "estimated_delivery_date": "2026-03-09", "arapack_lot": "TZ1",
    })
    assert response.status_code == 201, response.text
    purchase = response.json()
    assert purchase["receipt_date"] == "2026-03-02T09:15:00-06:00"
    assert purchase["estimated_delivery_date"].startswith("2026-03-09T00:00:00")
    assert purchase["week_of_year"] == 11

    # Con zona horaria (UTC): se convierte a hora local.
    moved = await api.patch("/purchases/update_delivery_date/TZ1",
                            json={"new_delivery_date": "2026-03-10T03:00:00Z"})
    assert moved.json()["estimated_delivery_date"] == "2026-03-09T21:00:00-06:00"


async def test_program_times_follow_the_plant_shift(api):
    await create_sheet(api)
    await create_box(api, symbol="A", width="31.5")
    await create_purchase(api, "LA", symbol="A", quantity=2000, due_days=8)
    program = (await api.post("/program/generate", params=next_week())).json()
    first = program["production_runs"][0]
    start = datetime.fromisoformat(first["start_time"])
    assert first["start_time"].endswith("-06:00")
    assert (start.hour, start.minute) == (8, 30)  # inicio de turno del lunes, hora local
    assert first["scheduled_date"] == first["start_time"][:10]


async def test_money_is_exact(api):
    await create_box(api)
    response = await api.post("/purchases/create", json={
        "receipt_date": datetime.now().isoformat(), "order_number": "OC-1", "client": "DEGASA",
        "symbol": "DEG CE-10", "ect": 21, "quantity": 3, "unit_cost": 0.1,
        "estimated_delivery_date": (datetime.now() + timedelta(days=3)).isoformat(),
        "arapack_lot": "M1",
    })
    purchase = response.json()
    # Con float: 0.1 × 3 = 0.30000000000000004
    assert purchase["subtotal"] == 0.3
    assert purchase["total_invoice"] == 0.35  # 0.348 redondeado al centavo
    assert (await api.get("/purchases/getMonthlyInvoice")).json() == 0.35


async def test_audit_log_records_who_changed_what(api, anon):
    box = await create_box(api, symbol="AUD-1")
    await api.patch("/boxes/changeStatus/AUD-1", params={"box_status": "OBSOLETE"})

    assert (await api.get("/auth/audit")).status_code == 403  # solo administradores
    login = await anon.post("/auth/login", json={"username": "admin",
                                                "password": "contraseña-segura"})
    anon.headers["Authorization"] = f"Bearer {login.json()['access_token']}"
    entries = (await anon.get("/auth/audit", params={"entity": "caja",
                                                      "entity_id": box["_id"]})).json()
    assert [(e["action"], e["username"]) for e in entries] == [
        ("cambiar_estado", "planner"), ("crear", "planner"),
    ]
    assert entries[0]["details"] == {"symbol": "AUD-1", "before": "APPROVED", "after": "OBSOLETE"}
    assert entries[0]["at"].endswith("-06:00")


async def test_rename_cascades_to_wildcards_and_runs(api):
    await create_sheet(api)
    box = await create_box(api, symbol="A", width="31.5")
    await create_box(api, symbol="W", width="20")
    await api.post("/selections/boxes/wildcards", json=["A", "W"])
    await create_purchase(api, "LA", symbol="A", quantity=2000, due_days=8)
    await api.post("/program/generate", params=next_week())

    await api.put(f"/boxes/update/{box['_id']}", data={
        "symbol": "A-NUEVA", "ect": "21", "liner": "KRAFT", "width": "31.5", "length": "100",
        "flute": "C", "client": "DEGASA", "box_type": "CRR", "box_status": "APPROVED",
    })
    wildcards = (await api.get("/selections/boxes/wildcards/current")).json()
    assert wildcards["box_symbols"] == ["A-NUEVA", "W"]
    program = (await api.get("/program/week", params=next_week())).json()
    assert {b["symbol"] for r in program["production_runs"] for b in r["processed_boxes"]} == {"A-NUEVA"}
