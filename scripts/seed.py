"""
Carga datos de ejemplo (ficticios) para probar el sistema.

Uso:
    python -m scripts.seed            # agrega datos si no hay cajas ni pedidos
    python -m scripts.seed --reset    # BORRA cajas, láminas, pedidos y programas y vuelve a cargar

Los pedidos se generan con fechas de entrega en las próximas dos semanas a
partir de hoy, para que siempre haya algo que programar.
"""

import argparse
import asyncio
import random
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import func, select, text

from config.database import SessionLocal, engine
from db.tables import (
    BoxRow, BoxWildcardRow, PurchaseRow, SelectedSheetRow, SheetBoxRow, SheetRow,
)
from models.purchase import recalculate
from utils import timez

CLIENTS = ["DEGASA", "LACTEOS DEL VALLE", "AGRICOLA SAN JUAN", "FARMACOS DEL CENTRO",
           "CERVECERA DEL NORTE", "PLASTICOS MX"]

# (ancho del rollo cm, ECTs que fabrica, velocidad m/min, papeles)
SHEETS = [
    (110, [19, 21], 120, (110, 115, 110)),
    (116, [21, 23], 110, (125, 115, 125)),
    (122, [19, 21], 120, (110, 115, 110)),
    (128, [23, 26], 100, (150, 130, 150)),
    (133, [19, 21], 110, (110, 115, 110)),
    (140, [26, 29], 90, (175, 150, 175)),
]

# (prefijo, ancho cm, largo cm, ECT, flauta, liner, tratamiento, peso kg)
BOX_SHAPES = [
    ("CE-10", 55.8, 150.3, 21, "C", "KRAFT", False, 0.412),
    ("CE-01", 31.5, 120.0, 19, "C", "KRAFT", False, 0.222),
    ("CR-05", 40.0, 98.0, 21, "C", "KRAFT", False, 0.250),
    ("CH-12", 26.0, 80.0, 21, "C", "KRAFT", False, 0.140),
    ("FR-20", 37.5, 140.0, 23, "C", "BLANCO", False, 0.330),
    ("LA-08", 29.0, 110.0, 21, "C", "KRAFT", True, 0.205),
    ("LA-09", 45.5, 130.0, 21, "C", "KRAFT", True, 0.360),
    ("CV-24", 52.0, 160.0, 26, "BC", "KRAFT", False, 0.610),
    ("CV-12", 34.0, 125.0, 26, "BC", "KRAFT", False, 0.390),
    ("PL-03", 21.0, 70.0, 19, "B", "KRAFT", False, 0.090),
    ("PL-04", 62.0, 155.0, 19, "B", "KRAFT", False, 0.420),
    ("AG-30", 60.0, 180.0, 29, "BC", "KRAFT", False, 0.780),
    ("AG-31", 38.0, 150.0, 29, "BC", "KRAFT", False, 0.520),
    ("FM-02", 24.5, 65.0, 23, "C", "BLANCO", False, 0.110),
]


async def seed(reset: bool) -> None:
    async with SessionLocal() as db, db.begin():
        if reset:
            await db.execute(text(
                "TRUNCATE run_items, production_runs, programs, shipments, purchases, "
                "selected_sheets, box_wildcards, sheet_boxes, sheets, box_files, boxes CASCADE"
            ))
        elif (await db.scalar(select(func.count()).select_from(BoxRow))
              or await db.scalar(select(func.count()).select_from(PurchaseRow))):
            print("Ya hay datos. Usa --reset para borrarlos y volver a cargar.")
            return

        rng = random.Random(42)

        boxes = []
        for i, (code, width, length, ect, flute, liner, treatment, weight) in enumerate(BOX_SHAPES):
            client = CLIENTS[i % len(CLIENTS)]
            boxes.append(BoxRow(
                symbol=f"{client.split()[0][:3]} {code}",
                ect=ect, liner=liner, width=width, length=length, flute=flute,
                treatment=treatment, client=client, weight=weight, status="APPROVED",
                type="CRR", crease_r1=round(width / 4, 1), crease_r2=round(width / 2, 1),
                crease_r3=round(width / 4, 1), pdf_link="",
            ))
        db.add_all(boxes)
        await db.flush()

        sheets = []
        for width, ects, speed, (p1, p2, p3) in SHEETS:
            matching = [b.symbol for b in boxes if b.ect in ects and b.width * 2 + 4 <= width][:2]
            sheets.append(SheetRow(
                roll_width=width, ect=ects, speed=speed, p1=p1, p2=p2, p3=p3,
                grams=p1 + p2 + p3, description=f"Rollo {width} cm ECT {ects}",
                status=True, available_meters=0,
                box_links=[SheetBoxRow(box_symbol=s, position=n) for n, s in enumerate(matching)],
            ))
        db.add_all(sheets)
        await db.flush()

        today = timez.local_midnight(timez.today())
        purchases = []
        for n in range(30):
            box = rng.choice(boxes)
            quantity = rng.choice([1500, 2500, 3000, 5000, 8000, 10000, 15000])
            purchase = PurchaseRow(
                receipt_date=today - timedelta(days=rng.randint(0, 20)),
                order_number=f"45002{47000 + n}",
                client=box.client,
                symbol=box.symbol,
                repetition_new=rng.choice(["REPETICION", "REPETICION", "NUEVO"]),
                type=box.type, flute=box.flute, liner=box.liner, ect=box.ect,
                number_of_inks=rng.randint(0, 3),
                quantity=quantity,
                missing_quantity=quantity,
                produced_quantity=0,
                estimated_delivery_date=today + timedelta(days=rng.randint(2, 16)),
                unit_cost=Decimal(str(round(rng.uniform(3.5, 14.0), 2))),
                arapack_lot=f"{26000 + n}",
                weight=box.weight or 0,
                status="ABIERTO",
                production_status="PENDIENTE",
                comments="",
                shipments=[],
            )
            recalculate(purchase)
            purchases.append(purchase)
        db.add_all(purchases)

        db.add_all(SelectedSheetRow(sheet_id=s.id, position=n) for n, s in enumerate(sheets))
        db.add_all(BoxWildcardRow(box_symbol=b.symbol, position=n)
                   for n, b in enumerate(b for b in boxes if b.width < 30))

    await engine.dispose()
    print(f"Cargados: {len(boxes)} cajas, {len(sheets)} láminas, {len(purchases)} pedidos")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Cargar datos de ejemplo")
    parser.add_argument("--reset", action="store_true", help="Borra los datos actuales antes")
    asyncio.run(seed(parser.parse_args().reset))
