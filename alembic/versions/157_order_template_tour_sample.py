"""Hidden expense tour template (Factory utilities)."""
import sqlalchemy as sa
from alembic import op

from app.db.migration_helpers import add_column_if_not_exists, column_exists, drop_column_if_exists

revision = "157_order_template_tour_sample"
down_revision = "156_expense_tour_sample_and_invoice_flag"
branch_labels = None
depends_on = None

OT_INDEX_NAME = "uq_order_templates_tour_sample_workspace"


def upgrade() -> None:
    add_column_if_not_exists(
        "order_templates",
        sa.Column("is_tour_sample", sa.Boolean(), nullable=False, server_default=sa.false()),
    )

    bind = op.get_bind()
    inspector = sa.inspect(bind)
    ot_indexes = {idx["name"] for idx in inspector.get_indexes("order_templates")}
    if OT_INDEX_NAME not in ot_indexes:
        op.create_index(
            OT_INDEX_NAME,
            "order_templates",
            ["workspace_id"],
            unique=True,
            postgresql_where=sa.text("is_tour_sample IS TRUE"),
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    ot_indexes = {idx["name"] for idx in inspector.get_indexes("order_templates")}
    if OT_INDEX_NAME in ot_indexes:
        op.drop_index(OT_INDEX_NAME, table_name="order_templates")
    if column_exists("order_templates", "is_tour_sample"):
        drop_column_if_exists("order_templates", "is_tour_sample")
