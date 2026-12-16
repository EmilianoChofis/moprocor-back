"""Tablas de PostgreSQL (SQLAlchemy 2.0).

Reglas de integridad que antes cuidaba el código y ahora cuida la base de datos:

* Un pedido, una lámina o una caja comodín solo pueden apuntar a una caja que
  exista. Si cambia el símbolo de la caja, el cambio se propaga solo
  (``ON UPDATE CASCADE``) y no se puede borrar una caja que tenga pedidos.
* Una corrida solo puede incluir pedidos que existan; al borrar un programa se
  borran sus corridas.
* Todas las fechas y horas se guardan con zona horaria (``timestamptz``).
* El dinero se guarda como ``numeric``: sin errores de redondeo de punto flotante.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    type_annotation_map = {
        datetime: DateTime(timezone=True),
        uuid.UUID: UUID(as_uuid=True),
        dict[str, Any]: JSONB,
    }


def _pk() -> Mapped[uuid.UUID]:
    return mapped_column(primary_key=True, default=uuid.uuid4)


def _created() -> Mapped[datetime]:
    return mapped_column(server_default=func.now())


def _trgm(table: str, column: str) -> Index:
    """Índice trigram: hace rápidas las búsquedas ``ILIKE '%texto%'`` (requiere pg_trgm)."""
    return Index(f"ix_{table}_{column}_trgm", column, postgresql_using="gin",
                 postgresql_ops={column: "gin_trgm_ops"})


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


ROLES = ("admin", "planner", "viewer")
BOX_STATUSES = ("APPROVED", "PENDING", "OBSOLETE")
PURCHASE_STATUSES = ("ABIERTO", "PARCIAL", "COMPLETADO", "CANCELADO")
PRODUCTION_STATUSES = ("PENDIENTE", "PARCIAL", "PRODUCIDO")
PROGRAM_STATUSES = ("BORRADOR", "PUBLICADO")
RUN_STATUSES = ("PROGRAMADA", "PRODUCIDA")


# --------------------------------------------------------------------- usuarios


class UserRow(Base):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint(_in("role", ROLES), name="role_valid"),)

    id: Mapped[uuid.UUID] = _pk()
    username: Mapped[str] = mapped_column(String(60), unique=True)
    full_name: Mapped[str] = mapped_column(String(120), default="")
    password_hash: Mapped[str] = mapped_column(String(100))
    role: Mapped[str] = mapped_column(String(10), default="planner")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = _created()


class LoginAttemptRow(Base):
    """Intentos fallidos de inicio de sesión (compartidos entre todos los servidores)."""

    __tablename__ = "login_attempts"
    __table_args__ = (Index("ix_login_attempts_key_at", "key", "at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    key: Mapped[str] = mapped_column(String(200))
    at: Mapped[datetime] = _created()


class AuditRow(Base):
    """Bitácora: quién hizo qué y cuándo."""

    __tablename__ = "audit_log"
    __table_args__ = (
        Index("ix_audit_log_at", text("at DESC")),
        Index("ix_audit_log_entity", "entity", "entity_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = _created()
    user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    username: Mapped[str] = mapped_column(String(60))
    action: Mapped[str] = mapped_column(String(60))
    entity: Mapped[str] = mapped_column(String(40))
    entity_id: Mapped[str] = mapped_column(String(120))
    details: Mapped[dict[str, Any]] = mapped_column(default=dict)


# ----------------------------------------------------------------------- cajas


class BoxRow(Base):
    __tablename__ = "boxes"
    __table_args__ = (
        CheckConstraint(_in("status", BOX_STATUSES), name="status_valid"),
        CheckConstraint("width > 0 AND length > 0 AND ect > 0", name="dimensions_positive"),
        Index("ix_boxes_client", "client"),
        Index("ix_boxes_ect_flute", "ect", "flute"),
        _trgm("boxes", "symbol"),
        _trgm("boxes", "client"),
    )

    id: Mapped[uuid.UUID] = _pk()
    symbol: Mapped[str] = mapped_column(String(120), unique=True)
    ect: Mapped[int] = mapped_column(Integer)
    liner: Mapped[str] = mapped_column(String(40))
    width: Mapped[float] = mapped_column(Float)
    length: Mapped[float] = mapped_column(Float)
    flute: Mapped[str] = mapped_column(String(10))
    treatment: Mapped[bool] = mapped_column(Boolean, default=False)
    client: Mapped[str] = mapped_column(String(120))
    crease_r1: Mapped[Optional[float]] = mapped_column(Float)
    crease_r2: Mapped[Optional[float]] = mapped_column(Float)
    crease_r3: Mapped[Optional[float]] = mapped_column(Float)
    gcmi_1: Mapped[Optional[str]] = mapped_column(String(50))
    gcmi_2: Mapped[Optional[str]] = mapped_column(String(50))
    gcmi_3: Mapped[Optional[str]] = mapped_column(String(50))
    gcmi_4: Mapped[Optional[str]] = mapped_column(String(50))
    weight: Mapped[Optional[float]] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(10), default="PENDING")
    type: Mapped[str] = mapped_column(String(40))
    # Nombre público del PDF (uuid.pdf); el contenido vive en box_files.
    pdf_link: Mapped[str] = mapped_column(String(60), default="")
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class BoxFileRow(Base):
    """PDF de la ficha técnica de una caja.

    Se guarda en la base de datos para que entre en los respaldos y funcione igual
    con uno o varios servidores.
    """

    __tablename__ = "box_files"

    box_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("boxes.id", ondelete="CASCADE"), primary_key=True
    )
    name: Mapped[str] = mapped_column(String(60))
    content: Mapped[bytes] = mapped_column(LargeBinary)
    size: Mapped[int] = mapped_column(Integer)
    uploaded_at: Mapped[datetime] = _created()


# --------------------------------------------------------------------- láminas


class SheetRow(Base):
    __tablename__ = "sheets"
    __table_args__ = (
        CheckConstraint("roll_width > 0 AND speed > 0", name="roll_positive"),
        Index("ix_sheets_status", "status"),
        Index("ix_sheets_roll_width", "roll_width"),
    )

    id: Mapped[uuid.UUID] = _pk()
    roll_width: Mapped[int] = mapped_column(Integer)
    p1: Mapped[int] = mapped_column(Integer, default=0)
    p2: Mapped[int] = mapped_column(Integer, default=0)
    p3: Mapped[int] = mapped_column(Integer, default=0)
    ect: Mapped[list[int]] = mapped_column(ARRAY(Integer))
    grams: Mapped[float] = mapped_column(Float, default=0)
    description: Mapped[str] = mapped_column(String(500), default="")
    speed: Mapped[int] = mapped_column(Integer)
    status: Mapped[bool] = mapped_column(Boolean, default=True)
    available_meters: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = _created()

    box_links: Mapped[list[SheetBoxRow]] = relationship(
        order_by="SheetBoxRow.position",
        cascade="all, delete-orphan",
        lazy="selectin",
    )

    @property
    def boxes(self) -> list[str]:
        return [link.box_symbol for link in self.box_links]


class SheetBoxRow(Base):
    """Cajas que "casan" bien con una lámina (en el orden en que se capturaron)."""

    __tablename__ = "sheet_boxes"

    sheet_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sheets.id", ondelete="CASCADE"), primary_key=True
    )
    box_symbol: Mapped[str] = mapped_column(
        ForeignKey("boxes.symbol", onupdate="CASCADE", ondelete="CASCADE"), primary_key=True
    )
    position: Mapped[int] = mapped_column(Integer)


# --------------------------------------------------------------------- pedidos


class PurchaseRow(Base):
    __tablename__ = "purchases"
    __table_args__ = (
        CheckConstraint(_in("status", PURCHASE_STATUSES), name="status_valid"),
        CheckConstraint(_in("production_status", PRODUCTION_STATUSES), name="production_valid"),
        CheckConstraint(
            "quantity > 0 AND produced_quantity >= 0 AND missing_quantity >= 0",
            name="quantities_valid",
        ),
        Index("ix_purchases_status", "status", "production_status"),
        Index("ix_purchases_delivery", "estimated_delivery_date"),
        Index("ix_purchases_receipt", text("receipt_date DESC")),
        Index("ix_purchases_symbol", "symbol"),
        _trgm("purchases", "symbol"),
        _trgm("purchases", "order_number"),
        _trgm("purchases", "client"),
        _trgm("purchases", "arapack_lot"),
    )

    id: Mapped[uuid.UUID] = _pk()
    arapack_lot: Mapped[str] = mapped_column(String(40), unique=True)
    receipt_date: Mapped[datetime]
    order_number: Mapped[str] = mapped_column(String(60))
    client: Mapped[str] = mapped_column(String(120))
    symbol: Mapped[str] = mapped_column(
        ForeignKey("boxes.symbol", onupdate="CASCADE", ondelete="RESTRICT")
    )
    repetition_new: Mapped[str] = mapped_column(String(30), default="REPETICION")
    type: Mapped[str] = mapped_column(String(40), default="")
    flute: Mapped[str] = mapped_column(String(10), default="")
    liner: Mapped[str] = mapped_column(String(40), default="")
    ect: Mapped[int] = mapped_column(Integer)
    number_of_inks: Mapped[int] = mapped_column(Integer, default=0)
    quantity: Mapped[int] = mapped_column(Integer)
    estimated_delivery_date: Mapped[Optional[datetime]]
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(12, 4), default=Decimal(0))
    subtotal: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal(0))
    total_invoice: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal(0))
    weight: Mapped[float] = mapped_column(Float, default=0)
    total_kilograms: Mapped[float] = mapped_column(Float, default=0)
    missing_quantity: Mapped[int] = mapped_column(Integer, default=0)
    produced_quantity: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(12), default="ABIERTO")
    production_status: Mapped[str] = mapped_column(String(12), default="PENDIENTE")
    comments: Mapped[str] = mapped_column(String(1000), default="")
    pending_kilograms: Mapped[float] = mapped_column(Float, default=0)
    week_of_year: Mapped[Optional[int]] = mapped_column(Integer)
    created_at: Mapped[datetime] = _created()

    shipments: Mapped[list[ShipmentRow]] = relationship(
        order_by="ShipmentRow.position",
        cascade="all, delete-orphan",
        lazy="selectin",
    )


class ShipmentRow(Base):
    """Un embarque (entrega parcial o total) de un pedido."""

    __tablename__ = "shipments"
    __table_args__ = (
        UniqueConstraint("purchase_id", "position"),
        CheckConstraint("quantity > 0", name="quantity_positive"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    purchase_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("purchases.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer)
    initial_shipping_date: Mapped[datetime]
    quantity: Mapped[int] = mapped_column(Integer)
    comment: Mapped[str] = mapped_column(String(500), default="")
    finish_shipping_date: Mapped[Optional[datetime]]


# -------------------------------------------------------------------- programa


class ProgramRow(Base):
    """Programa de una semana (año ISO + semana ISO)."""

    __tablename__ = "programs"
    __table_args__ = (
        UniqueConstraint("year", "week"),
        CheckConstraint(_in("status", PROGRAM_STATUSES), name="status_valid"),
    )

    id: Mapped[uuid.UUID] = _pk()
    year: Mapped[int] = mapped_column(Integer)
    week: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(10), default="BORRADOR")
    generated_at: Mapped[Optional[datetime]]
    published_at: Mapped[Optional[datetime]]
    stale: Mapped[bool] = mapped_column(Boolean, default=False)
    # Resultados del último cálculo; se guardan tal cual se muestran.
    unassigned: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    elsewhere: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    summary: Mapped[dict[str, Any]] = mapped_column(default=dict)


class RunRow(Base):
    """Un segmento de corrida programado (una corrida larga se parte por días)."""

    __tablename__ = "production_runs"
    __table_args__ = (
        CheckConstraint(_in("status", RUN_STATUSES), name="status_valid"),
        CheckConstraint("actual_meters IS NULL OR actual_meters > 0", name="actual_meters_positive"),
        CheckConstraint(
            "actual_start IS NULL OR actual_end IS NULL OR actual_end > actual_start",
            name="actual_times_valid",
        ),
        Index("ix_runs_program_sequence", "program_id", "sequence"),
        Index("ix_runs_status_start", "status", "start_time"),
        Index("ix_runs_sheet_date", "sheet_id", "scheduled_date"),
    )

    id: Mapped[uuid.UUID] = _pk()
    program_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("programs.id", ondelete="CASCADE"))
    # Todos los segmentos de la misma corrida lógica comparten run_key.
    run_key: Mapped[str] = mapped_column(String(32))
    sequence: Mapped[int] = mapped_column(Integer)
    # Rollo usado y copia de sus datos, para que el programa no cambie si se edita la lámina.
    sheet_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("sheets.id", ondelete="SET NULL")
    )
    sheet_roll_width: Mapped[float] = mapped_column(Float)
    sheet_p1: Mapped[int] = mapped_column(Integer, default=0)
    sheet_p2: Mapped[int] = mapped_column(Integer, default=0)
    sheet_p3: Mapped[int] = mapped_column(Integer, default=0)
    sheet_ect: Mapped[list[int]] = mapped_column(ARRAY(Integer), default=list)
    authorized_refile: Mapped[bool] = mapped_column(Boolean)
    refile: Mapped[float] = mapped_column(Float)
    treatment: Mapped[bool] = mapped_column(Boolean)
    linear_meters: Mapped[float] = mapped_column(Float)
    speed: Mapped[float] = mapped_column(Float)
    scheduled_date: Mapped[date] = mapped_column(Date)
    start_time: Mapped[datetime]
    end_time: Mapped[datetime]
    segment_index: Mapped[int] = mapped_column(Integer, default=1)
    segment_count: Mapped[int] = mapped_column(Integer, default=1)
    roll_change: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(10), default="PROGRAMADA")
    produced_at: Mapped[Optional[datetime]]
    # Producción real, capturada en piso. NULL = no se capturó (no se supone que fue el plan).
    actual_meters: Mapped[Optional[float]] = mapped_column(Float)
    actual_start: Mapped[Optional[datetime]]
    actual_end: Mapped[Optional[datetime]]
    production_notes: Mapped[str] = mapped_column(String(500), default="", server_default="")

    items: Mapped[list[RunItemRow]] = relationship(
        order_by="RunItemRow.position",
        cascade="all, delete-orphan",
        lazy="selectin",
    )


class RunItemRow(Base):
    """Un pedido dentro de un segmento de corrida (máximo dos por corrida)."""

    __tablename__ = "run_items"
    __table_args__ = (
        UniqueConstraint("run_id", "position"),
        CheckConstraint("position IN (1, 2)", name="max_two_boxes"),
        CheckConstraint("hierarchy IN ('priority', 'complement')", name="hierarchy_valid"),
        CheckConstraint(
            "(good_quantity IS NULL OR good_quantity >= 0)"
            " AND (scrap_quantity IS NULL OR scrap_quantity >= 0)",
            name="actual_quantities_valid",
        ),
        Index("ix_run_items_lot", "arapack_lot"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("production_runs.id", ondelete="CASCADE")
    )
    position: Mapped[int] = mapped_column(Integer)
    arapack_lot: Mapped[str] = mapped_column(
        ForeignKey("purchases.arapack_lot", onupdate="CASCADE", ondelete="RESTRICT")
    )
    quantity: Mapped[int] = mapped_column(Integer)
    output: Mapped[int] = mapped_column(Integer)
    hierarchy: Mapped[str] = mapped_column(String(10))
    part: Mapped[int] = mapped_column(Integer)
    remaining: Mapped[int] = mapped_column(Integer)
    # Piezas que saldrán de más porque la corrida se alarga para terminar el otro pedido.
    surplus: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # Piezas buenas que se sumaron al pedido y merma. NULL mientras no se produce;
    # merma NULL en una corrida producida = no se capturó.
    good_quantity: Mapped[Optional[int]] = mapped_column(Integer)
    scrap_quantity: Mapped[Optional[int]] = mapped_column(Integer)

    purchase: Mapped[PurchaseRow] = relationship(lazy="selectin", viewonly=True)

    @property
    def order_number(self) -> str:
        return self.purchase.order_number

    @property
    def symbol(self) -> str:
        return self.purchase.symbol


# ------------------------------------------------------------------ selecciones


class SelectedSheetRow(Base):
    """Rollos seleccionados para el trabajo actual."""

    __tablename__ = "selected_sheets"

    sheet_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sheets.id", ondelete="CASCADE"), primary_key=True
    )
    position: Mapped[int] = mapped_column(Integer)


class BoxWildcardRow(Base):
    """Cajas comodín: diseños que se reutilizan seguido para combinar."""

    __tablename__ = "box_wildcards"

    box_symbol: Mapped[str] = mapped_column(
        ForeignKey("boxes.symbol", onupdate="CASCADE", ondelete="CASCADE"), primary_key=True
    )
    position: Mapped[int] = mapped_column(Integer)


__all__ = [
    "Base", "UserRow", "LoginAttemptRow", "AuditRow", "BoxRow", "BoxFileRow", "SheetRow",
    "SheetBoxRow", "PurchaseRow", "ShipmentRow", "ProgramRow", "RunRow", "RunItemRow",
    "SelectedSheetRow", "BoxWildcardRow",
]
