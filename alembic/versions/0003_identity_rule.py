"""record the rule that created each identity link

Revision ID: 0003_identity_rule
Revises: 0002_sunfield_schema
Create Date: 2026-12-24

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0003_identity_rule"
down_revision: str | None = "0002_sunfield_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "identity_links",
        sa.Column(
            "rule",
            sa.String(length=32),
            nullable=False,
            server_default="source_member_id",
        ),
    )


def downgrade() -> None:
    with op.batch_alter_table("identity_links") as batch:
        batch.drop_column("rule")
