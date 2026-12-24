"""merge audit trail: one row per change to a golden member

Revision ID: 0008_merge_audit
Revises: 0007_drop_greetings
Create Date: 2026-12-24

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0008_merge_audit"
down_revision: str | None = "0007_drop_greetings"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "merge_audit",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column(
            "golden_member_id", sa.Integer(), sa.ForeignKey("golden_members.id"), nullable=False
        ),
        sa.Column("change", sa.String(length=16), nullable=False),
        sa.Column("field", sa.String(length=64), nullable=True),
        sa.Column("before_hash", sa.String(length=64), nullable=True),
        sa.Column("after_hash", sa.String(length=64), nullable=True),
        sa.Column("snapshot_date", sa.Date(), nullable=True),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_merge_audit_tenant_id", "merge_audit", ["tenant_id"])
    op.create_index("ix_merge_audit_golden_member_id", "merge_audit", ["golden_member_id"])


def downgrade() -> None:
    op.drop_index("ix_merge_audit_golden_member_id", table_name="merge_audit")
    op.drop_index("ix_merge_audit_tenant_id", table_name="merge_audit")
    op.drop_table("merge_audit")
