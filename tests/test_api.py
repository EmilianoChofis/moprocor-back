"""Pruebas de la API completa: seguridad, catálogos, pedidos y programa."""

from datetime import datetime, timedelta

import pytest

from api.routes import auth_router

pytestmark = pytest.mark.asyncio

PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"


def box_form(symbol="DEG CE-10", width="31.5", ect="21", treatment="false", **extra):
    data = {
        "symbol": symbol, "ect": ect, "liner": "KRAFT", "width": width, "length": "100",
        "flute": "C", "treatment": treatment, "client": "DEGASA", "box_type": "CRR",
        "box_status": "APPROVED", "weight": "0.2",
    }
    data.update(extra)
    return data


async def create_box(api, **kwargs):
    response = await api.post("/v1/boxes", data=box_form(**kwargs))
    assert response.status_code == 201, response.text
    return response.json()


async def create_sheet(api, roll_width=133, ect=(19, 21), speed=80):
    response = await api.post("/v1/sheets", json={
        "roll_width": roll_width, "p1": 110, "p2": 115, "p3": 110, "ect": list(ect),
        "grams": 335, "speed": speed,
    })
    assert response.status_code == 201, response.text
    return response.json()


async def create_purchase(api, lot, symbol="DEG CE-10", quantity=4000, due_days=3):
    due = datetime.now() + timedelta(days=due_days)
    response = await api.post("/v1/orders", json={
        "receipt_date": datetime.now().isoformat(),
        "order_number": f"OC-{lot}", "client": "DEGASA", "symbol": symbol, "ect": 21,
        "quantity": quantity, "estimated_delivery_date": due.isoformat(),
        "unit_cost": 5.0, "arapack_lot": lot,
    })
    assert response.status_code == 201, response.text
    return response.json()


# ------------------------------------------------------------------ seguridad

async def test_routes_require_token(anon):
    for path in ("/v1/boxes", "/v1/sheets", "/v1/orders", "/v1/programs/2030/1",
                 "/v1/selections/sheets", "/v1/auth/me"):
        response = await anon.get(path)
        assert response.status_code == 401, path


async def test_invalid_token_is_rejected(anon):
    anon.headers["Authorization"] = "Bearer abc.def.ghi"
    assert (await anon.get("/v1/boxes")).status_code == 401


async def test_login_wrong_password_and_lockout(anon, users):
    for _ in range(auth_router.MAX_FAILED_ATTEMPTS):
        response = await anon.post("/v1/auth/login", json={"username": "admin", "password": "mala"})
        assert response.status_code == 401
    # Bloqueado aunque ahora la contraseña sea la correcta (el conteo vive en la base).
    response = await anon.post("/v1/auth/login", json={"username": "admin",
                                                   "password": "contraseña-segura"})
    assert response.status_code == 429


async def test_viewer_cannot_modify(viewer):
    response = await viewer.post("/v1/sheets", json={
        "roll_width": 133, "p1": 1, "p2": 1, "p3": 1, "ect": [21], "grams": 1, "speed": 80,
    })
    assert response.status_code == 403
    assert (await viewer.get("/v1/sheets")).status_code == 200


async def test_only_admin_creates_users(api, anon, users):
    response = await api.post("/v1/users", json={"username": "nuevo", "password": "12345678"})
    assert response.status_code == 403
    login = await anon.post("/v1/auth/login", json={"username": "admin",
                                                "password": "contraseña-segura"})
    anon.headers["Authorization"] = f"Bearer {login.json()['access_token']}"
    response = await anon.post("/v1/users", json={"username": "nuevo", "password": "12345678"})
    assert response.status_code == 201
    assert "password_hash" not in response.text


async def test_search_is_literal_not_regex(api):
    await create_box(api, symbol="CAJA.1")
    await create_box(api, symbol="CAJAX1")
    response = await api.get("/v1/boxes", params={"q": "CAJA.1"})
    assert [b["symbol"] for b in response.json()["items"]] == ["CAJA.1"]
    # Una regex maliciosa se trata como texto y no truena.
    response = await api.get("/v1/boxes", params={"q": "(a+)+$"})
    assert response.status_code == 200 and response.json()["items"] == []
    # Los comodines de LIKE también son texto literal.
    assert (await api.get("/v1/boxes", params={"q": "CAJA_1"})).json()["total"] == 0


async def test_pdf_upload_is_validated_and_renamed(api):
    bad = await api.post("/v1/boxes", data=box_form(symbol="X"),
                         files={"file": ("../../evil.pdf", b"not a pdf", "application/pdf")})
    assert bad.status_code == 400

    ok = await api.post("/v1/boxes", data=box_form(symbol="Y"),
                        files={"file": ("../../evil.pdf", PDF, "application/pdf")})
    assert ok.status_code == 201
    box = ok.json()
    assert "evil" not in box["pdf_link"] and "/" not in box["pdf_link"]

    pdf = await api.get(f"/v1/boxes/{box['id']}/pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")


async def test_internal_errors_do_not_leak(api):
    response = await api.get("/v1/sheets/no-es-un-id")
    assert response.status_code == 422


# ------------------------------------------------------------------ catálogos

async def test_box_crud_and_symbol_rename_cascades(api):
    box = await create_box(api)
    duplicated = await api.post("/v1/boxes", data=box_form())
    assert duplicated.status_code == 409

    sheet = await create_sheet(api)
    await api.patch(f"/v1/sheets/{sheet['id']}", json={"boxes": ["DEG CE-10"]})
    await create_purchase(api, "L1")

    renamed = await api.put(f"/v1/boxes/{box['id']}", data=box_form(symbol="DEG CE-11"))
    assert renamed.status_code == 200
    assert (await api.get(f"/v1/sheets/{sheet['id']}")).json()["boxes"] == ["DEG CE-11"]
    purchase = (await api.get("/v1/orders/L1")).json()
    assert purchase["symbol"] == "DEG CE-11"


async def test_sheet_update_rejects_unknown_fields_and_boxes(api):
    sheet = await create_sheet(api)
    response = await api.patch(f"/v1/sheets/{sheet['id']}", json={"boxes": ["NO EXISTE"]})
    assert response.status_code == 422
    response = await api.patch(f"/v1/sheets/{sheet['id']}",
                             json={"speed": 95, "_id": "hack", "revision_id": "x"})
    assert response.status_code == 200
    assert response.json()["speed"] == 95 and response.json()["id"] == sheet["id"]


async def test_pagination(api):
    from utils.query import ITEMS_PER_PAGE
    for i in range(ITEMS_PER_PAGE + 2):
        await create_box(api, symbol=f"BOX {i:02d}")
    first = (await api.get("/v1/boxes")).json()
    assert (first["total"], first["pages"], first["page_size"]) == (ITEMS_PER_PAGE + 2, 2, ITEMS_PER_PAGE)
    page2 = (await api.get("/v1/boxes", params={"page": 2})).json()
    assert len(page2["items"]) == 2 and page2["page"] == 2
    everything = (await api.get("/v1/boxes", params={"page_size": 1000})).json()
    assert len(everything["items"]) == ITEMS_PER_PAGE + 2 and everything["pages"] == 1
    assert (await api.get("/v1/boxes", params={"page_size": 1001})).status_code == 422


async def test_box_status_filter_and_recent_orders(api):
    await create_box(api, symbol="A1")
    await create_box(api, symbol="A2")
    await create_box(api, symbol="P1", box_status="PENDING")
    counts = (await api.get("/v1/boxes/counts")).json()
    assert counts == {"todas": 3, "APPROVED": 2, "PENDING": 1, "OBSOLETE": 0}
    pending = (await api.get("/v1/boxes", params={"status": "PENDING"})).json()
    assert [b["symbol"] for b in pending["items"]] == ["P1"]
    assert (await api.get("/v1/boxes", params={"status": "OBSOLETE"})).json()["pages"] == 0
    assert (await api.get("/v1/boxes/counts", params={"q": "A"})).json()["APPROVED"] == 2

    await create_box(api)
    await create_purchase(api, "R1")
    await create_purchase(api, "R2")
    recent = (await api.get("/v1/orders/recent", params={"symbol": "DEG CE-10", "limit": 1})).json()
    assert len(recent) == 1 and recent[0]["arapack_lot"] in {"R1", "R2"}
    assert (await api.get("/v1/orders/recent", params={"symbol": "A1"})).json() == []


# -------------------------------------------------------------------- pedidos

async def test_purchase_rules(api):
    await create_box(api)
    purchase = await create_purchase(api, "L1", quantity=1000)
    assert purchase["subtotal"] == 5000 and purchase["total_invoice"] == 5800
    assert purchase["total_kilograms"] == 200  # 0.2 kg de la caja × 1000
    assert purchase["week_of_year"]

    unknown = await api.post("/v1/orders", json={
        **{k: purchase[k] for k in ("receipt_date", "order_number", "client", "ect")},
        "symbol": "NO EXISTE", "quantity": 1, "arapack_lot": "L2",
        "estimated_delivery_date": purchase["estimated_delivery_date"],
    })
    assert unknown.status_code == 422

    too_much = await api.post("/v1/orders/L1/shipments", json={
        "initial_shipping_date": datetime.now().isoformat(), "quantity": 1001})
    assert too_much.status_code == 422

    shipped = await api.post("/v1/orders/L1/shipments", json={
        "initial_shipping_date": datetime.now().isoformat(), "quantity": 1000})
    assert shipped.json()["status"] == "PARCIAL" and shipped.json()["missing_quantity"] == 0
    done = await api.post("/v1/orders/L1/shipments/0/complete")
    assert done.json()["status"] == "COMPLETADO"

    # Solo fecha (antes tronaba si no venía la fecha o la cantidad)
    await create_purchase(api, "L3", quantity=500)
    only_qty = await api.patch("/v1/orders/L3", json={"quantity": 800})
    assert only_qty.status_code == 200 and only_qty.json()["subtotal"] == 4000


async def test_dashboard_aggregations(api):
    await create_box(api)
    await create_purchase(api, "L1", quantity=1000, due_days=-3)
    await create_purchase(api, "L2", quantity=1000)
    await api.patch("/v1/orders/L2/status", json={"status": "CANCELADO"})
    stats = (await api.get("/v1/orders/stats/month")).json()
    assert stats["invoice"] == 5800 and stats["kilograms"] == 200
    backorders = (await api.get("/v1/orders/backorders")).json()
    assert [b["arapack_lot"] for b in backorders] == ["L1"]
    assert backorders[0]["delivery_delay_days"] >= 2


async def test_purchase_views_and_counts(api):
    await create_box(api)
    await create_purchase(api, "LATE", quantity=1000, due_days=-3)
    await create_purchase(api, "SOON", quantity=1000, due_days=2)
    await create_purchase(api, "LATER", quantity=1000, due_days=20)
    await create_purchase(api, "GONE", quantity=1000, due_days=1)
    await api.patch("/v1/orders/GONE/status", json={"status": "CANCELADO"})

    async def lots(view, query=""):
        response = await api.get("/v1/orders", params={"view": view, "q": query})
        assert response.status_code == 200, response.text
        return [p["arapack_lot"] for p in response.json()["items"]]

    # Las vistas de órdenes vivas van por la entrega más próxima.
    assert await lots("activas") == ["LATE", "SOON", "LATER"]
    assert await lots("retrasadas") == ["LATE"]
    assert await lots("semana") == ["SOON"]
    assert await lots("canceladas") == ["GONE"]
    assert await lots("completadas") == []
    assert len(await lots("todas")) == 4
    assert await lots("activas", query="SOON") == ["SOON"]

    counts = (await api.get("/v1/orders/counts")).json()
    assert counts == {"activas": 3, "retrasadas": 1, "semana": 1, "completadas": 0,
                      "canceladas": 1, "todas": 4}
    assert (await api.get("/v1/orders", params={"view": "retrasadas"})).json()["pages"] == 1
    assert (await api.get("/v1/orders", params={"view": "otra"})).status_code == 422


async def test_order_defaults(api):
    empty = (await api.get("/v1/orders/defaults", params={"symbol": "DEG CE-10"})).json()
    assert empty == {"next_lot": None, "last_order": None}

    await create_box(api)
    yy = f"{datetime.now().year % 100:02d}"
    await create_purchase(api, f"{yy}014", quantity=1000)
    await create_purchase(api, f"{yy}009", quantity=2500)
    await create_purchase(api, "ESPECIAL-1", quantity=300)

    defaults = (await api.get("/v1/orders/defaults", params={"symbol": "DEG CE-10"})).json()
    assert defaults["next_lot"] == f"{yy}015"
    assert defaults["last_order"]["unit_cost"] == 5.0
    assert defaults["last_order"]["arapack_lot"] in {f"{yy}014", f"{yy}009", "ESPECIAL-1"}
    none = (await api.get("/v1/orders/defaults", params={"symbol": "OTRA"})).json()
    assert none["last_order"] is None and none["next_lot"] == f"{yy}015"


# ------------------------------------------------------------------- programa

def week_url(week):
    return f"/v1/programs/{week['year']}/{week['week']}"


def next_week():
    year, week, _ = (datetime.now() + timedelta(days=7)).isocalendar()
    return {"year": year, "week": week}


async def test_generate_program_end_to_end(api):
    await create_sheet(api, roll_width=133)
    await create_box(api, symbol="A", width="40")
    await create_box(api, symbol="B", width="9")
    await create_purchase(api, "LA", symbol="A", quantity=3000, due_days=8)
    await create_purchase(api, "LB", symbol="B", quantity=10000, due_days=9)

    program = (await api.post(f"{week_url(next_week())}/generate")).json()
    runs = program["production_runs"]
    assert runs, program
    first = runs[0]
    assert {b["symbol"] for b in first["processed_boxes"]} == {"A", "B"}
    assert first["refile"] == 4 and not first["authorized_refile"]
    totals = {}
    for run in runs:
        for b in run["processed_boxes"]:
            totals[b["arapack_lot"]] = totals.get(b["arapack_lot"], 0) + b["quantity"]
    assert totals == {"LA": 3000, "LB": 10000}
    # Encadenadas, sin traslapes
    for prev, cur in zip(runs, runs[1:]):
        assert cur["start_time"] >= prev["end_time"]
    assert program["summary"]["runs"] >= 1

    # Publicado: no se regenera sin confirmar
    published = await api.post(f"/v1/programs/{program['id']}/publish")
    assert published.json()["status"] == "PUBLICADO"
    assert (await api.post(f"{week_url(next_week())}/generate")).status_code == 409
    assert (await api.post(f"{week_url(next_week())}/generate", params={"force": True})).status_code == 200


async def test_reorder_delete_and_mark_produced(api):
    await create_sheet(api, roll_width=133)
    await create_box(api, symbol="A", width="31.5")
    await create_box(api, symbol="C", width="31.5", ect="19")
    await create_purchase(api, "LA", symbol="A", quantity=2000, due_days=8)
    await create_purchase(api, "LC", symbol="C", quantity=2000, due_days=9)

    program = (await api.post(f"{week_url(next_week())}/generate")).json()
    keys = list(dict.fromkeys(r["run_key"] for r in program["production_runs"]))
    assert len(keys) == 2
    start = program["production_runs"][0]["start_time"]

    reordered = (await api.put(f"/v1/programs/{program['id']}/order",
                               json={"run_keys": list(reversed(keys))})).json()
    assert reordered["production_runs"][0]["run_key"] == keys[1]
    assert reordered["production_runs"][0]["start_time"] == start

    bad = await api.put(f"/v1/programs/{program['id']}/order", json={"run_keys": keys[:1]})
    assert bad.status_code == 422

    run = reordered["production_runs"][0]
    produced = await api.patch(f"/v1/runs/{run['id']}", json={"status": "PRODUCIDA"})
    assert produced.json()["status"] == "PRODUCIDA"
    lot = run["processed_boxes"][0]["arapack_lot"]
    purchase = (await api.get(f"/v1/orders/{lot}")).json()
    assert purchase["produced_quantity"] == 2000 and purchase["production_status"] == "PRODUCIDO"

    cannot = await api.delete(f"/v1/programs/{program['id']}/runs/{run['run_key']}")
    assert cannot.status_code == 409
    after = (await api.delete(f"/v1/programs/{program['id']}/runs/{keys[0]}")).json()
    assert {r["run_key"] for r in after["production_runs"]} == {keys[1]}

    # En qué corridas está cada pedido, con el número de corrida de la pantalla
    where = (await api.get(f"/v1/orders/{lot}/runs")).json()
    assert [(r["run_number"], r["status"], r["quantity"]) for r in where] == [(1, "PRODUCIDA", 2000)]
    assert (await api.get("/v1/orders/NADA/runs")).json() == []

    # Lo producido ya no se vuelve a programar al regenerar
    regenerated = (await api.post(f"{week_url(next_week())}/generate")).json()
    produced_lots = [b["arapack_lot"] for r in regenerated["production_runs"]
                     if r["status"] == "PROGRAMADA" for b in r["processed_boxes"]]
    assert lot not in produced_lots


async def test_cancel_marks_program_stale_and_is_excluded(api):
    await create_sheet(api)
    await create_box(api, symbol="A", width="31.5")
    await create_purchase(api, "LA", symbol="A", quantity=2000, due_days=8)
    await api.post(f"{week_url(next_week())}/generate")
    await api.patch("/v1/orders/LA/status", json={"status": "CANCELADO"})
    program = (await api.get(week_url(next_week()))).json()
    assert program["stale"] is True
    regenerated = (await api.post(f"{week_url(next_week())}/generate")).json()
    assert regenerated["production_runs"] == [] and regenerated["stale"] is False


async def test_unassignable_orders_are_reported(api):
    await create_sheet(api, roll_width=110)
    await create_box(api, symbol="WIDE", width="120")
    await create_purchase(api, "LW", symbol="WIDE", quantity=100, due_days=8)
    program = (await api.post(f"{week_url(next_week())}/generate")).json()
    assert program["unassigned"][0]["arapack_lot"] == "LW"


async def test_past_week_cannot_be_generated(api):
    response = await api.post("/v1/programs/2024/10/generate")
    assert response.status_code == 409


async def test_selection_filter(api):
    await create_box(api, symbol="A", width="31.5")
    await create_box(api, symbol="W", width="20")
    await create_box(api, symbol="T", width="20", treatment="true")
    sheet = await create_sheet(api)
    await api.put("/v1/selections/sheets", json=[sheet["id"]])
    await api.put("/v1/selections/wildcards", json=["W", "T"])
    result = (await api.get("/v1/boxes/compatibility", params={"symbol": "A"})).json()
    assert [b["symbol"] for b in result["valid_box_wildcards"]] == ["W"]
    assert len(result["valid_sheets"]) == 1


async def test_earlier_week_takes_orders_from_later_draft(api):
    await create_sheet(api)
    await create_box(api, symbol="A", width="31.5")
    await create_purchase(api, "LA", symbol="A", quantity=2000, due_days=15)
    year, week, _ = (datetime.now() + timedelta(days=14)).isocalendar()
    later = {"year": year, "week": week}
    assert (await api.post(f"{week_url(later)}/generate")).json()["production_runs"]

    earlier = (await api.post(f"{week_url(next_week())}/generate")).json()
    assert {b["arapack_lot"] for r in earlier["production_runs"]
            for b in r["processed_boxes"]} == {"LA"}
    assert (await api.get(week_url(later))).json()["stale"] is True

    # Un programa publicado sí reserva sus piezas.
    await api.post(f"{week_url(later)}/generate")
    later_program = (await api.get(week_url(later))).json()
    if later_program["production_runs"]:
        await api.post(f"/v1/programs/{later_program['id']}/publish")


async def test_reorder_renumbers_parts_and_keeps_chain(api):
    await create_sheet(api, roll_width=133)
    await create_box(api, symbol="A", width="40")
    await create_box(api, symbol="B", width="9")
    await create_purchase(api, "LA", symbol="A", quantity=1000, due_days=8)
    await create_purchase(api, "LB", symbol="B", quantity=50000, due_days=9)
    program = (await api.post(f"{week_url(next_week())}/generate")).json()
    keys = list(dict.fromkeys(r["run_key"] for r in program["production_runs"]))
    assert len(keys) >= 2
    first_start = program["production_runs"][0]["start_time"]

    result = (await api.put(f"/v1/programs/{program['id']}/order",
                            json={"run_keys": list(reversed(keys))})).json()
    runs = result["production_runs"]
    assert runs[0]["start_time"] == first_start
    for prev, cur in zip(runs, runs[1:]):
        assert cur["start_time"] >= prev["end_time"]
    parts = [b["part"] for r in runs for b in r["processed_boxes"] if b["arapack_lot"] == "LB"]
    seen = list(dict.fromkeys(parts))
    assert seen == sorted(seen) and seen[0] == 1


async def test_empty_week_reports_orders_scheduled_elsewhere(api):
    await create_sheet(api)
    await create_box(api, symbol="A", width="31.5")
    await create_purchase(api, "LA", symbol="A", quantity=2000, due_days=15)
    first = (await api.post(f"{week_url(next_week())}/generate")).json()
    assert first["production_runs"] and first["elsewhere"] == []

    year, week, _ = (datetime.now() + timedelta(days=14)).isocalendar()
    later = (await api.post(f"{week_url({"year": year, "week": week})}/generate")).json()
    assert later["production_runs"] == []
    assert later["elsewhere"] == [
        {"year": first["year"], "week": first["week"], "status": "BORRADOR", "orders": 1}
    ]


async def test_sheet_status_filter_fits_and_summary(api):
    wide = await create_sheet(api, roll_width=133)
    narrow = await create_sheet(api, roll_width=60)
    await api.patch(f"/v1/sheets/{narrow['id']}", json={"status": False})
    assert (await api.get("/v1/sheets/counts")).json() == {"todos": 2, "activos": 1, "inactivos": 1}
    inactive = (await api.get("/v1/sheets", params={"active": "false"})).json()
    assert [s["roll_width"] for s in inactive["items"]] == [60]

    await create_box(api, symbol="A", width="31.5")
    await create_box(api, symbol="B", width="60", ect="23")
    fits = (await api.get("/v1/sheets/preview-fits", params={"roll_width": 133, "ect": [19, 21]})).json()
    # 133 - 4 = 129 → 4 salidas de 31.5 (máximo 4), refile 7 cm
    assert fits == [{"symbol": "A", "client": "DEGASA", "width": 31.5, "ect": 21, "outputs": 4,
                     "refile": 7.0, "needs_authorization": False}]
    counts = (await api.get("/v1/sheets/fit-counts")).json()
    assert counts == {wide["id"]: 1, narrow["id"]: 1}  # 60 cm también acepta A (1 salida)
    summary = (await api.get(f"/v1/sheets/{wide['id']}/summary")).json()
    assert [f["symbol"] for f in summary["fits"]] == ["A"]
    assert summary["week_runs"] == 0

    # La ficha de la caja usa solo rollos activos que la aceptan.
    result = (await api.get("/v1/boxes/compatibility", params={"symbol": "A"})).json()
    assert [s["roll_width"] for s in result["valid_sheets"]] == [133]


async def test_v1_lookups_and_not_found(api):
    box = await create_box(api, symbol="DEG/CE 10")  # símbolo con diagonal
    assert (await api.get(f"/v1/boxes/{box['id']}")).json()["symbol"] == "DEG/CE 10"
    found = await api.get("/v1/boxes/lookup", params={"symbol": "DEG/CE 10"})
    assert found.status_code == 200 and found.json()["id"] == box["id"]
    assert (await api.get("/v1/boxes/lookup", params={"symbol": "NO"})).status_code == 404
    assert (await api.get("/v1/boxes/00000000-0000-0000-0000-000000000000")).status_code == 404
    assert (await api.get("/v1/orders/NO-EXISTE")).status_code == 404
    assert (await api.get("/v1/boxes/symbols")).json() == ["DEG/CE 10"]

    sheet = await create_sheet(api)
    changed = await api.patch(f"/v1/sheets/{sheet['id']}", json={"available_meters": 500})
    assert changed.json()["available_meters"] == 500 and changed.json()["status"] is True
