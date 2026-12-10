"""add public monitor visibility

Revision ID: 2cac4e206c4c
Revises: bfa283f668ed
Create Date: 2026-12-10 05:07:25.168730

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa


revision: str = "2cac4e206c4c"
down_revision: Union[str, Sequence[str], None] = "bfa283f668ed"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "monitors",
        sa.Column(
            "is_public",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.alter_column(
        "monitors",
        "is_public",
        server_default=None,
    )


def downgrade() -> None:
    op.drop_column("monitors", "is_public")
