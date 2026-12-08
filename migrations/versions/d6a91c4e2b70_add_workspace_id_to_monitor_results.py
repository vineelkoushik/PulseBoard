
"""Add workspace_id to monitor_results"""

from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = "d6a91c4e2b70"
down_revision: Union[str, Sequence[str], None] = "7e80a69775ed"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "monitor_results",
        sa.Column("workspace_id", sa.Integer(), nullable=True),
    )

    op.execute(
        """
        UPDATE monitor_results
        SET workspace_id = monitors.workspace_id
        FROM monitors
        WHERE monitor_results.monitor_id = monitors.id
        """
    )

    op.alter_column(
        "monitor_results",
        "workspace_id",
        existing_type=sa.Integer(),
        nullable=False,
    )

    op.create_foreign_key(
        "fk_monitor_results_workspace_id_workspaces",
        "monitor_results",
        "workspaces",
        ["workspace_id"],
        ["id"],
        ondelete="CASCADE",
    )

    op.create_index(
        "ix_monitor_results_workspace_id",
        "monitor_results",
        ["workspace_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_monitor_results_workspace_id",
        table_name="monitor_results",
    )
    op.drop_constraint(
        "fk_monitor_results_workspace_id_workspaces",
        "monitor_results",
        type_="foreignkey",
    )
    op.drop_column("monitor_results", "workspace_id")
