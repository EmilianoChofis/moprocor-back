"""
Migración única: copia los datos de la versión anterior (MongoDB) a PostgreSQL.

Uso (necesita pymongo, que ya no es dependencia del proyecto):
    pip install "pymongo>=4.11,<5"
    python -m scripts.migrate_from_mongo [--mongo mongodb://localhost:27017] [--db moprocor]

BORRA los datos actuales de PostgreSQL y copia usuarios (con su contraseña),
cajas (y sus PDF, si están en FILES_PATH), láminas, pedidos con embarques,
programas con sus corridas, rollos seleccionados y cajas comodín.

Las fechas de Mongo se guardaron sin zona horaria en hora local de la planta;
aquí se les asigna esa zona.
"""

import argparse
import asyncio
import os
import uuid
from decimal import Decimal
from pathlib import Path

from pymongo import MongoClient
from sqlalchemy import text

from config.database import SessionLocal, engine
from db.tables import (
    BoxFileRow, BoxRow, BoxWildcardRow, ProgramRow, PurchaseRow, RunItemRow, RunRow,
    SelectedSheetRow, SheetBoxRow, SheetRow, ShipmentRow, UserRow,
)
from utils import timez

TABLES = ("audit_log, login_attempts, run_items, production_runs, programs, shipments, "
          "purchases, selected_sheets, box_wildcards, sheet_boxes, sheets, box_files, boxes, users")


def local(value):
    return timez.to_local(value) if value else None


def money(value) -> Decimal:
    return Decimal(str(value or 0))


async def migrate(mongo_url: str, db_name: str, files_path: str) -> None:
    mongo = MongoClient(mongo_url, serverSelectionTimeoutMS=10000)[db_name]
    counts = {}
    async with SessionLocal() as db, db.begin():
        await db.execute(text(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE"))

        users = [
            UserRow(username=u["username"], full_name=u.get("full_name", ""),
                    password_hash=u["password_hash"], role=u.get("role", "planner"),
                    active=u.get("active", True), created_at=local(u.get("created_at")))
            for u in mongo.users.find()
        ]
        db.add_all(users)
        counts["usuarios"] = len(users)

        symbols = set()
        pdfs = 0
        for b in mongo.boxes.find():
            creases, inks = b.get("creases") or {}, b.get("inks") or {}
            row = BoxRow(
                id=uuid.uuid4(), symbol=b["symbol"], ect=b["ect"], liner=b["liner"],
                width=b["width"], length=b["length"], flute=b["flute"],
                treatment=bool(b.get("treatment")), client=b["client"],
                crease_r1=creases.get("r1"), crease_r2=creases.get("r2"),
                crease_r3=creases.get("r3"), weight=b.get("weight"),
                status=b.get("status", "PENDING"), type=b.get("type", ""),
                pdf_link=b.get("pdf_link") or "",
                **{k: inks.get(k) for k in ("gcmi_1", "gcmi_2", "gcmi_3", "gcmi_4")},
            )
            pdf = Path(files_path) / row.pdf_link if row.pdf_link else None
            if pdf and pdf.is_file():
                content = pdf.read_bytes()
                db.add(BoxFileRow(box_id=row.id, name=row.pdf_link, content=content,
                                  size=len(content)))
                pdfs += 1
            elif row.pdf_link:
                row.pdf_link = ""  # el archivo ya no existe
            db.add(row)
            symbols.add(row.symbol)
        await db.flush()
        counts["cajas"], counts["pdf"] = len(symbols), pdfs

        sheet_ids = {}
        for s in mongo.sheets.find():
            sheet_ids[s["_id"]] = uuid.uuid4()
            linked = [x for x in dict.fromkeys(s.get("boxes") or []) if x in symbols]
            db.add(SheetRow(
                id=sheet_ids[s["_id"]], roll_width=s["roll_width"], p1=s.get("p1", 0),
                p2=s.get("p2", 0), p3=s.get("p3", 0), ect=sorted(set(s["ect"])),
                grams=s.get("grams", 0), description=s.get("description") or "",
                speed=s["speed"], status=s.get("status", True),
                available_meters=s.get("available_meters", 0),
                box_links=[SheetBoxRow(box_symbol=x, position=n) for n, x in enumerate(linked)],
            ))
        await db.flush()
        counts["láminas"] = len(sheet_ids)

        lots = set()
        for p in mongo.purchases.find():
            if p["symbol"] not in symbols:
                print(f"  Pedido {p['arapack_lot']} omitido: no existe la caja {p['symbol']}")
                continue
            lots.add(p["arapack_lot"])
            db.add(PurchaseRow(
                arapack_lot=p["arapack_lot"], receipt_date=local(p["receipt_date"]),
                order_number=p["order_number"], client=p["client"], symbol=p["symbol"],
                repetition_new=p.get("repetition_new", "REPETICION"), type=p.get("type", ""),
                flute=p.get("flute", ""), liner=p.get("liner", ""), ect=p["ect"],
                number_of_inks=p.get("number_of_inks", 0), quantity=p["quantity"],
                estimated_delivery_date=local(p.get("estimated_delivery_date")),
                unit_cost=money(p.get("unit_cost")), subtotal=money(p.get("subtotal")),
                total_invoice=money(p.get("total_invoice")), weight=p.get("weight", 0),
                total_kilograms=p.get("total_kilograms", 0),
                missing_quantity=p.get("missing_quantity", 0),
                produced_quantity=p.get("produced_quantity", 0),
                status=p.get("status", "ABIERTO"),
                production_status=p.get("production_status", "PENDIENTE"),
                comments=p.get("comments", ""), pending_kilograms=p.get("pending_kilograms", 0),
                week_of_year=p.get("week_of_year"), created_at=local(p.get("created_at")),
                shipments=[
                    ShipmentRow(position=n, initial_shipping_date=local(d["initial_shipping_date"]),
                                quantity=d["quantity"], comment=d.get("comment", ""),
                                finish_shipping_date=local(d.get("finish_shipping_date")))
                    for n, d in enumerate(p.get("delivery_dates") or [])
                ],
            ))
        await db.flush()
        counts["pedidos"] = len(lots)

        program_ids = {}
        for p in mongo.program_planning.find():
            program_ids[p["_id"]] = uuid.uuid4()
            db.add(ProgramRow(
                id=program_ids[p["_id"]], year=p["year"], week=p["week"],
                status=p.get("status", "BORRADOR"), generated_at=local(p.get("generated_at")),
                published_at=local(p.get("published_at")), stale=p.get("stale", False),
                unassigned=p.get("unassigned") or [], elsewhere=p.get("elsewhere") or [],
                summary=p.get("summary") or {},
            ))
        await db.flush()

        runs = 0
        for r in mongo.production_runs.find():
            if r["program_id"] not in program_ids:
                continue
            items = [b for b in r["processed_boxes"] if b["arapack_lot"] in lots]
            if not items:
                continue
            sheet = r["sheet"]
            old_sheet = next((k for k in sheet_ids if str(k) == sheet.get("id")), None)
            db.add(RunRow(
                program_id=program_ids[r["program_id"]], run_key=r["run_key"],
                sequence=r["sequence"], sheet_id=sheet_ids.get(old_sheet),
                sheet_roll_width=sheet["roll_width"], sheet_p1=sheet.get("p1", 0),
                sheet_p2=sheet.get("p2", 0), sheet_p3=sheet.get("p3", 0),
                sheet_ect=sheet.get("ect") or [], authorized_refile=r["authorized_refile"],
                refile=r["refile"], treatment=r["treatment"], linear_meters=r["linear_meters"],
                speed=r["speed"], scheduled_date=r["scheduled_date"].date(),
                start_time=local(r["start_time"]), end_time=local(r["end_time"]),
                segment_index=r.get("segment_index", 1), segment_count=r.get("segment_count", 1),
                roll_change=r.get("roll_change", False), status=r.get("status", "PROGRAMADA"),
                produced_at=local(r.get("produced_at")),
                items=[
                    RunItemRow(position=n, arapack_lot=b["arapack_lot"], quantity=b["quantity"],
                               output=b["output"], hierarchy=b["hierarchy"], part=b["part"],
                               remaining=b["remaining"])
                    for n, b in enumerate(items, start=1)
                ],
            ))
            runs += 1
        counts["programas"], counts["corridas"] = len(program_ids), runs

        selection = mongo.sheets_selections.find_one() or {}
        selected = [sheet_ids[i] for i in selection.get("sheet_ids", []) if i in sheet_ids]
        db.add_all(SelectedSheetRow(sheet_id=i, position=n)
                   for n, i in enumerate(dict.fromkeys(selected)))
        wildcards = (mongo.box_wildcards.find_one() or {}).get("box_symbols", [])
        db.add_all(BoxWildcardRow(box_symbol=s, position=n)
                   for n, s in enumerate(dict.fromkeys(w for w in wildcards if w in symbols)))

    await engine.dispose()
    print("Migrado: " + ", ".join(f"{v} {k}" for k, v in counts.items()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Copiar datos de MongoDB a PostgreSQL")
    parser.add_argument("--mongo", default="mongodb://localhost:27017")
    parser.add_argument("--db", default="moprocor")
    parser.add_argument("--files", default=os.getenv("FILES_PATH", "files"),
                        help="Carpeta donde la versión anterior guardaba los PDF")
    args = parser.parse_args()
    asyncio.run(migrate(args.mongo, args.db, args.files))
