"""Archivo del cargador guardado en el lote, para volver a descargarlo idéntico (R5.4).

Revisión: 8c1f5d2ab604
Creada: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "8c1f5d2ab604"
down_revision: str | Sequence[str] | None = "473ddc01e959"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("lote", sa.Column("archivo", sa.LargeBinary(), nullable=False))


def downgrade() -> None:
    op.drop_column("lote", "archivo")
