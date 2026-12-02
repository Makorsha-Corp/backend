"""Add profiles.ui_language for Bangla UI toggle."""
import sqlalchemy as sa
from alembic import op

from app.db.migration_helpers import add_column_if_not_exists, drop_column_if_exists

revision = "155_profile_ui_language"
down_revision = "154_purchase_order_tour_sample"
branch_labels = None
depends_on = None


def upgrade() -> None:
    add_column_if_not_exists(
        "profiles",
        sa.Column("ui_language", sa.String(length=2), nullable=False, server_default="en"),
    )


def downgrade() -> None:
    drop_column_if_exists("profiles", "ui_language")
