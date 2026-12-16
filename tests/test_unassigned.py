"""Lo que falta por programar se calcula al consultar el programa, no al generarlo."""

import pytest

from tests.test_api import create_box, create_purchase, create_sheet, next_week, week_url
from utils import timez

pytestmark = pytest.mark.asyncio


async def generate(api):
    return (await api.post(f"{week_url(next_week())}/generate")).json()


async def unassigned(api):
    program = (await api.get(week_url(next_week()))).json()
    return {u["arapack_lot"]: (u["pending"], u["reason"]) for u in program["unassigned"]}


async def setup(api):
    await create_sheet(api)
    await create_box(api, symbol="A", width="31.5")
    await create_purchase(api, "LA", symbol="A", quantity=2000, due_days=8)
    return await generate(api)


async def test_new_order_shows_up_until_it_is_scheduled_or_cancelled(api):
    program = await setup(api)
    assert program["unassigned"] == []

    await create_purchase(api, "URG", symbol="A", quantity=900, due_days=2)
    pending, reason = (await unassigned(api))["URG"]
    assert pending == 900 and "nuevo" in reason

    await api.patch("/v1/orders/URG/status", json={"status": "CANCELADO"})
    assert await unassigned(api) == {}

    await create_purchase(api, "URG2", symbol="A", quantity=900, due_days=2)
    assert (await generate(api))["unassigned"] == []


async def test_removed_run_leaves_its_pieces_in_sight(api):
    program = await setup(api)
    key = program["production_runs"][0]["run_key"]
    after = (await api.delete(f"/v1/programs/{program['id']}/runs/{key}")).json()
    assert after["unassigned"] == [{
        "arapack_lot": "LA", "symbol": "A", "pending": 2000,
        "reason": "Se quitó su corrida del programa"}]
    assert (await generate(api))["unassigned"] == []


async def test_short_production_and_bigger_order_count_only_the_difference(api):
    program = await setup(api)
    run = program["production_runs"][0]
    await api.patch("/v1/orders/LA", json={"quantity": 2500})
    assert (await unassigned(api))["LA"][0] == 500
    await api.patch(f"/v1/runs/{run['id']}", json={"status": "PRODUCIDA", "production": {
        "items": [{"arapack_lot": "LA", "good_quantity": 1900}]}})
    assert (await unassigned(api))["LA"][0] == 600


async def test_suggested_lot_skips_taken_ones_when_the_year_series_overflows(api):
    await create_box(api, symbol="A", width="31.5")
    yy = timez.now().year % 100
    await create_purchase(api, f"{yy}999", symbol="A")
    for expected in (f"{yy + 1}000", f"{yy + 1}001"):
        assert (await api.get("/v1/orders/defaults")).json()["next_lot"] == expected
        await create_purchase(api, expected, symbol="A")
