"""Allow multiple distinct UAVs per task, preserving legacy jobs."""
from alembic import op

revision = "35a7e0da82cc"
down_revision = "d63c2ac40d91"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE tasks ADD COLUMN IF NOT EXISTS required_uavs integer NOT NULL DEFAULT 1 CHECK (required_uavs >= 1)")


def downgrade() -> None:
    # Shared with Node. Keep existing mission requirements on rollback.
    pass
