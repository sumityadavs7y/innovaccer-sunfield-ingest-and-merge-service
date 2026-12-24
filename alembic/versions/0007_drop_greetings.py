"""drop the greetings table left by the hello app

Revision ID: 0007_drop_greetings
Revises: 0006_outreach_eligibility
Create Date: 2026-12-24

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0007_drop_greetings"
down_revision: str | None = "0006_outreach_eligibility"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_table("greetings")


def downgrade() -> None:
    op.create_table(
        "greetings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
