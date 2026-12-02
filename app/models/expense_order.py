"""Expense order model - for direct expenses without inventory impact"""
from datetime import date

from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship

from app.db.base_class import Base
from app.utils.time import utcnow


class ExpenseOrder(Base):
    """
    Expense orders for direct expenses that don't involve inventory.
    Examples: utilities, services, rent, payroll, maintenance, etc.
    Can be one-time or generated from recurring templates.
    """

    __tablename__ = "expense_orders"
    __table_args__ = (
        UniqueConstraint('workspace_id', 'expense_number', name='uq_eo_workspace_number'),
    )

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)

    # === REFERENCE ===
    expense_number = Column(String(100), nullable=False, index=True)
    # Auto-generated: EXP-2025-001
    is_tour_sample = Column(Boolean, nullable=False, default=False, server_default="false")

    # === TEMPLATE LINKAGE ===
    order_template_id = Column(Integer, ForeignKey("order_templates.id", ondelete="SET NULL"), nullable=True, index=True)
    # Nullable - only set if generated from recurring template

    # === ACCOUNT ===
    account_id = Column(Integer, ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=True, index=True)
    # Nullable - can have mixed accounts in line items, or single account here

    # === CATEGORIZATION ===
    expense_category = Column(String(100), nullable=False, index=True)
    # 'factory', 'department', or 'other'

    # === ALLOCATION ===
    cost_center_id = Column(Integer, nullable=True)
    # References factories.id or departments.id depending on expense_category; null when 'other'

    # === DATES ===
    expense_date = Column(Date, nullable=False, default=date.today)  # When expense occurred
    due_date = Column(Date, nullable=True)  # When payment is due

    # === TOTALS (calculated from line items) ===
    subtotal = Column(Numeric(15, 2), nullable=False, default=0)  # Sum of all line_subtotals
    total_amount = Column(Numeric(15, 2), nullable=False, default=0)  # Same as subtotal (no tax at line level)

    # === APPROVALS ===
    required_approvals = Column(Integer, nullable=True)

    # === INVOICE LINKAGE ===
    invoice_id = Column(Integer, ForeignKey("account_invoices.id", ondelete="SET NULL"), nullable=True, index=True)
    # Nullable - invoice created after approval

    # === VOID ===
    voided = Column(Boolean, nullable=False, default=False)
    void_note = Column(Text, nullable=True)
    voided_at = Column(DateTime, nullable=True)
    voided_by = Column(Integer, ForeignKey("profiles.id", ondelete="SET NULL"), nullable=True)
    production_batch_id = Column(
        Integer, ForeignKey("production_batches.id", ondelete="SET NULL"), nullable=True, index=True
    )

    # === DESCRIPTION & NOTES ===
    description = Column(Text, nullable=True)

    # === AUDIT ===
    created_by = Column(Integer, ForeignKey("profiles.id", ondelete="SET NULL"), nullable=False, index=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)
    updated_by = Column(Integer, ForeignKey("profiles.id", ondelete="SET NULL"), nullable=True)
    updated_at = Column(DateTime, nullable=True, onupdate=utcnow)
    items_updated_at = Column(DateTime, nullable=True)
    approved_by = Column(Integer, ForeignKey("profiles.id", ondelete="SET NULL"), nullable=True)
    approved_at = Column(DateTime, nullable=True)
    completed_by = Column(Integer, ForeignKey("profiles.id", ondelete="SET NULL"), nullable=True)
    completed_at = Column(DateTime, nullable=True)

    # === RELATIONSHIPS ===
    template = relationship("OrderTemplate", backref="generated_expense_orders")
    account = relationship("Account", backref="expense_orders")
    invoice = relationship("AccountInvoice", backref="expense_orders")
    creator = relationship("Profile", foreign_keys=[created_by], backref="created_expense_orders")
    updater = relationship("Profile", foreign_keys=[updated_by], backref="updated_expense_orders")
    approver = relationship("Profile", foreign_keys=[approved_by], backref="approved_expense_orders")
    completer = relationship("Profile", foreign_keys=[completed_by], backref="completed_expense_orders")
    approvers = relationship(
        "ExpenseOrderApprover",
        back_populates="expense_order",
        cascade="all, delete-orphan",
    )

    @property
    def order_completed(self) -> bool:
        return self.completed_at is not None
