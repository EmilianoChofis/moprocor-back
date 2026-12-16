"""producción real por corrida: piezas buenas, merma, metros y horas

Revision ID: a3f1c7d20e54
Revises: bcfe71ad0c4c
Create Date: 2026-12-16 09:30:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'a3f1c7d20e54'
down_revision: Union[str, Sequence[str], None] = 'bcfe71ad0c4c'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('production_runs', sa.Column('actual_meters', sa.Float(), nullable=True))
    op.add_column('production_runs', sa.Column('actual_start', sa.DateTime(timezone=True), nullable=True))
    op.add_column('production_runs', sa.Column('actual_end', sa.DateTime(timezone=True), nullable=True))
    op.add_column('production_runs', sa.Column('production_notes', sa.String(length=500),
                                               server_default='', nullable=False))
    op.create_check_constraint('actual_meters_positive', 'production_runs',
                               'actual_meters IS NULL OR actual_meters > 0')
    op.create_check_constraint(
        'actual_times_valid', 'production_runs',
        'actual_start IS NULL OR actual_end IS NULL OR actual_end > actual_start')

    op.add_column('run_items', sa.Column('good_quantity', sa.Integer(), nullable=True))
    op.add_column('run_items', sa.Column('scrap_quantity', sa.Integer(), nullable=True))
    op.create_check_constraint(
        'actual_quantities_valid', 'run_items',
        '(good_quantity IS NULL OR good_quantity >= 0)'
        ' AND (scrap_quantity IS NULL OR scrap_quantity >= 0)')
    # Las corridas ya marcadas sumaron al pedido la cantidad del plan; la merma no se conoce.
    op.execute("UPDATE run_items SET good_quantity = quantity FROM production_runs r "
               "WHERE r.id = run_items.run_id AND r.status = 'PRODUCIDA'")


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint('actual_quantities_valid', 'run_items', type_='check')
    op.drop_column('run_items', 'scrap_quantity')
    op.drop_column('run_items', 'good_quantity')
    op.drop_constraint('actual_times_valid', 'production_runs', type_='check')
    op.drop_constraint('actual_meters_positive', 'production_runs', type_='check')
    op.drop_column('production_runs', 'production_notes')
    op.drop_column('production_runs', 'actual_end')
    op.drop_column('production_runs', 'actual_start')
    op.drop_column('production_runs', 'actual_meters')
