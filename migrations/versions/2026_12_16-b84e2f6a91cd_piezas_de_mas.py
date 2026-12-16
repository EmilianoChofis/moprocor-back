"""piezas que salen de más al alargar una corrida combinada

Revision ID: b84e2f6a91cd
Revises: a3f1c7d20e54
Create Date: 2026-12-16 13:30:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'b84e2f6a91cd'
down_revision: Union[str, Sequence[str], None] = 'a3f1c7d20e54'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # Los programas ya generados quedan en 0 hasta que se regeneren.
    op.add_column('run_items', sa.Column('surplus', sa.Integer(), server_default='0', nullable=False))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('run_items', 'surplus')
