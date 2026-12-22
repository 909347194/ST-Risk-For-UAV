"""Add sensors and mission requirements to the shared fleet schema."""
from alembic import op

revision = "d63c2ac40d91"
down_revision = "c7d2e4a91b58"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE adaptability_results ADD COLUMN IF NOT EXISTS capability_ok boolean")
    op.execute("ALTER TABLE adaptability_results ADD COLUMN IF NOT EXISTS success_prob double precision")
    op.execute("ALTER TABLE adaptability_results ADD COLUMN IF NOT EXISTS utility double precision")
    op.execute("ALTER TABLE uavs ADD COLUMN IF NOT EXISTS airframe_model text")
    op.execute("ALTER TABLE uavs ADD COLUMN IF NOT EXISTS sensors jsonb NOT NULL DEFAULT '{}'::jsonb")
    op.execute("ALTER TABLE tasks ADD COLUMN IF NOT EXISTS allowed_models text[] NOT NULL DEFAULT '{}'")
    op.execute("ALTER TABLE tasks ADD COLUMN IF NOT EXISTS required_sensors jsonb NOT NULL DEFAULT '{}'::jsonb")


def downgrade() -> None:
    # Keep shared columns and device records for Node clients on rolling rollback.
    pass
