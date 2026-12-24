"""idempotent ingest: clearer run counters, content uniqueness for rows

Revision ID: 0004_idempotent_ingest
Revises: 0003_identity_rule
Create Date: 2026-12-24

"""

import hashlib
import json
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0004_idempotent_ingest"
down_revision: str | None = "0003_identity_rule"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _content_hash(payload: object) -> str:
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()


def upgrade() -> None:
    with op.batch_alter_table("ingest_runs") as batch:
        batch.alter_column("members_seen", new_column_name="observations_added")
        batch.alter_column("claims_seen", new_column_name="claims_added")
        batch.alter_column("rejected", new_column_name="dead_lettered")
        for name in (
            "files_loaded",
            "files_skipped",
            "duplicates_skipped",
            "golden_created",
            "golden_updated",
        ):
            batch.add_column(sa.Column(name, sa.Integer(), nullable=False, server_default="0"))

    with op.batch_alter_table("member_observations") as batch:
        batch.create_unique_constraint(
            "uq_member_observation_content",
            ["tenant_id", "snapshot_date", "content_hash"],
        )

    op.add_column("dead_letters", sa.Column("content_hash", sa.String(length=64), nullable=True))
    bind = op.get_bind()
    rows = bind.execute(sa.text("SELECT id, payload FROM dead_letters")).fetchall()
    for row_id, payload in rows:
        if isinstance(payload, str):
            payload = json.loads(payload)
        bind.execute(
            sa.text("UPDATE dead_letters SET content_hash = :h WHERE id = :i"),
            {"h": _content_hash(payload), "i": row_id},
        )
    with op.batch_alter_table("dead_letters") as batch:
        batch.alter_column("content_hash", existing_type=sa.String(length=64), nullable=False)
        batch.create_unique_constraint("uq_dead_letter_content", ["tenant_id", "content_hash"])


def downgrade() -> None:
    with op.batch_alter_table("dead_letters") as batch:
        batch.drop_constraint("uq_dead_letter_content", type_="unique")
        batch.drop_column("content_hash")

    with op.batch_alter_table("member_observations") as batch:
        batch.drop_constraint("uq_member_observation_content", type_="unique")

    with op.batch_alter_table("ingest_runs") as batch:
        for name in (
            "golden_updated",
            "golden_created",
            "duplicates_skipped",
            "files_skipped",
            "files_loaded",
        ):
            batch.drop_column(name)
        batch.alter_column("dead_lettered", new_column_name="rejected")
        batch.alter_column("claims_added", new_column_name="claims_seen")
        batch.alter_column("observations_added", new_column_name="members_seen")
