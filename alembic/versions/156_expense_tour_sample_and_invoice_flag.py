"""Expense tour sample + flag tour invoices for accounts exclusion."""
import sqlalchemy as sa
from alembic import op

from app.db.migration_helpers import add_column_if_not_exists, column_exists, drop_column_if_exists

revision = "156_expense_tour_sample_and_invoice_flag"
down_revision = "155_profile_ui_language"
branch_labels = None
depends_on = None

EO_INDEX_NAME = "uq_expense_orders_tour_sample_workspace"


def upgrade() -> None:
    add_column_if_not_exists(
        "expense_orders",
        sa.Column("is_tour_sample", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    add_column_if_not_exists(
        "account_invoices",
        sa.Column("is_tour_sample", sa.Boolean(), nullable=False, server_default=sa.false()),
    )

    bind = op.get_bind()
    inspector = sa.inspect(bind)
    eo_indexes = {idx["name"] for idx in inspector.get_indexes("expense_orders")}
    if EO_INDEX_NAME not in eo_indexes:
        op.create_index(
            EO_INDEX_NAME,
            "expense_orders",
            ["workspace_id"],
            unique=True,
            postgresql_where=sa.text("is_tour_sample IS TRUE"),
        )

    op.execute(
        """
        UPDATE account_invoices ai
        SET is_tour_sample = TRUE
        FROM purchase_orders po
        WHERE po.invoice_id = ai.id AND po.is_tour_sample IS TRUE
        """
    )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    eo_indexes = {idx["name"] for idx in inspector.get_indexes("expense_orders")}
    if EO_INDEX_NAME in eo_indexes:
        op.drop_index(EO_INDEX_NAME, table_name="expense_orders")
    if column_exists("expense_orders", "is_tour_sample"):
        drop_column_if_exists("expense_orders", "is_tour_sample")
    if column_exists("account_invoices", "is_tour_sample"):
        drop_column_if_exists("account_invoices", "is_tour_sample")
