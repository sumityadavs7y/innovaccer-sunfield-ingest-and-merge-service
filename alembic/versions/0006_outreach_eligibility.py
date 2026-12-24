"""store outreach eligibility and the reasons on each golden member

Revision ID: 0006_outreach_eligibility
Revises: 0005_gap_closures
Create Date: 2026-12-24

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0006_outreach_eligibility"
down_revision: str | None = "0005_gap_closures"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "golden_members",
        sa.Column("outreach_eligible", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "golden_members",
        sa.Column("eligibility_reasons", sa.JSON(), nullable=False, server_default="[]"),
    )


def downgrade() -> None:
    with op.batch_alter_table("golden_members") as batch:
        batch.drop_column("eligibility_reasons")
        batch.drop_column("outreach_eligible")
