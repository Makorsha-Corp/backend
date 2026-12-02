"""Account invoice model - financial layer for tracking payables and receivables"""
from decimal import Decimal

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
    case,
)
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from app.db.base_class import Base


class AccountInvoice(Base):
    """
    Account invoice model - represents bills/invoices with accounts.
    Can be payable (you owe them) or receivable (they owe you).

    Lifecycle: draft → confirmed → voided (terminal)
    Full status transition history is in invoice_status_tracker.
    """

    __tablename__ = "account_invoices"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    is_tour_sample = Column(Boolean, nullable=False, default=False, server_default="false")
    account_id = Column(Integer, ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False, index=True)
    order_type = Column(String(30), nullable=True, index=True)   # 'purchase_order' | 'expense_order' | 'sales_order'
    order_id = Column(Integer, nullable=True, index=True)         # no FK — polymorphic
    # Invoice Type
    invoice_type = Column(String(20), nullable=False, index=True)  # 'payable' or 'receivable'

    # Invoice Lifecycle Status
    invoice_status = Column(String(20), nullable=False, default='draft', index=True)  # 'draft', 'confirmed', 'voided'

    # Amounts
    invoice_amount = Column(Numeric(15, 2), nullable=False)
    paid_amount = Column(Numeric(15, 2), nullable=False, default=0)  # Sum of active (non-voided) payments

    @hybrid_property
    def outstanding_amount(self):
        """Outstanding balance; voided invoices always have zero outstanding."""
        if self.invoice_status == 'voided':
            return Decimal('0.00')
        return self.invoice_amount - self.paid_amount

    @outstanding_amount.expression
    def outstanding_amount(cls):
        return case(
            (cls.invoice_status == 'voided', 0),
            else_=cls.invoice_amount - cls.paid_amount,
        )

    # Reference Numbers
    invoice_number = Column(String(100), nullable=True)
    vendor_invoice_number = Column(String(100), nullable=True)

    # Dates
    invoice_date = Column(Date, nullable=False)
    due_date = Column(Date, nullable=True)

    # Payment Status (only meaningful when invoice_status == 'confirmed')
    payment_status = Column(String(20), nullable=False, default='unpaid', index=True)  # 'unpaid', 'partial', 'paid', 'overdue'

    # Admin Controls
    allow_payments = Column(Boolean, nullable=False, default=True)
    payment_locked_reason = Column(Text, nullable=True)

    # Description
    description = Column(Text, nullable=True)
    notes = Column(Text, nullable=True)

    # Receiving / sync tracking
    receiving_started = Column(Boolean, nullable=False, default=False)  # True after PO receiving is recorded
    last_synced_at = Column(DateTime, nullable=True)                     # when items were last pulled from linked order

    # Void note (permanent record of why invoice was voided)
    void_note = Column(Text, nullable=True)

    # Audit
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    created_by = Column(Integer, ForeignKey("profiles.id"), nullable=True)
    updated_at = Column(DateTime, nullable=True, onupdate=func.now())
    updated_by = Column(Integer, ForeignKey("profiles.id"), nullable=True)

    # Relationships
    account = relationship("Account", backref="invoices")
    creator = relationship("Profile", foreign_keys=[created_by], backref="created_invoices")
    updater = relationship("Profile", foreign_keys=[updated_by], backref="updated_invoices")
