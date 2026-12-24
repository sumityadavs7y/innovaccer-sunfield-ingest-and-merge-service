"""record which claim closed each open gap

Revision ID: 0005_gap_closures
Revises: 0004_idempotent_ingest
Create Date: 2026-12-24

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0005_gap_closures"
down_revision: str | None = "0004_idempotent_ingest"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "gap_closures",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column(
            "golden_member_id", sa.Integer(), sa.ForeignKey("golden_members.id"), nullable=False
        ),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("claim_event_id", sa.Integer(), sa.ForeignKey("claim_events.id"), nullable=False),
        sa.Column("service_date", sa.Date(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("golden_member_id", "code", name="uq_gap_closure_gap"),
    )
    op.create_index("ix_gap_closures_tenant_id", "gap_closures", ["tenant_id"])
    op.create_index("ix_gap_closures_golden_member_id", "gap_closures", ["golden_member_id"])


def downgrade() -> None:
    op.drop_index("ix_gap_closures_golden_member_id", table_name="gap_closures")
    op.drop_index("ix_gap_closures_tenant_id", table_name="gap_closures")
    op.drop_table("gap_closures")
