"""Invoice payment DAO operations"""
from datetime import date
from decimal import Decimal

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.dao.base import BaseDAO
from app.models.invoice_payment import InvoicePayment
from app.models.profile import Profile
from app.schemas.invoice_payment import InvoicePaymentCreate, InvoicePaymentUpdate


class InvoicePaymentDAO(BaseDAO[InvoicePayment, InvoicePaymentCreate, InvoicePaymentUpdate]):
    """DAO operations for InvoicePayment model"""

    def get_by_invoice(
        self, db: Session, *, invoice_id: int, workspace_id: int, skip: int = 0, limit: int = 100
    ) -> list[tuple[InvoicePayment, str | None]]:
        """
        Get all payments for an invoice with creator display name (SECURITY-CRITICAL)

        Returns:
            List of (payment, created_by_name) tuples
        """
        rows = (
            db.query(InvoicePayment, Profile.name.label("created_by_name"))
            .outerjoin(Profile, InvoicePayment.created_by == Profile.id)
            .filter(
                InvoicePayment.workspace_id == workspace_id,
                InvoicePayment.invoice_id == invoice_id,
            )
            .order_by(InvoicePayment.payment_date.desc())
            .offset(skip)
            .limit(limit)
            .all()
        )
        return [(payment, name) for payment, name in rows]

    def get_by_id_and_workspace_with_creator(
        self, db: Session, *, id: int, workspace_id: int
    ) -> tuple[InvoicePayment, str | None] | None:
        """Get payment by ID with creator display name (SECURITY-CRITICAL)"""
        row = (
            db.query(InvoicePayment, Profile.name.label("created_by_name"))
            .outerjoin(Profile, InvoicePayment.created_by == Profile.id)
            .filter(
                InvoicePayment.id == id,
                InvoicePayment.workspace_id == workspace_id,
            )
            .first()
        )
        if row is None:
            return None
        payment, name = row
        return payment, name

    def get_by_date_range(
        self, db: Session, *, workspace_id: int, start_date: date, end_date: date,
        skip: int = 0, limit: int = 100
    ) -> list[InvoicePayment]:
        """
        Get payments within a date range (SECURITY-CRITICAL)

        Args:
            db: Database session
            workspace_id: Workspace ID to filter by
            start_date: Start date (inclusive)
            end_date: End date (inclusive)
            skip: Number of records to skip
            limit: Maximum number of records to return

        Returns:
            List of payments in the date range
        """
        from app.models.account_invoice import AccountInvoice

        return (
            db.query(InvoicePayment)
            .join(AccountInvoice, InvoicePayment.invoice_id == AccountInvoice.id)
            .filter(
                InvoicePayment.workspace_id == workspace_id,
                AccountInvoice.is_tour_sample.is_(False),
                InvoicePayment.payment_date >= start_date,
                InvoicePayment.payment_date <= end_date
            )
            .order_by(InvoicePayment.payment_date.desc())
            .offset(skip)
            .limit(limit)
            .all()
        )

    def get_total_paid_for_invoice(
        self, db: Session, *, invoice_id: int, workspace_id: int
    ) -> Decimal:
        """
        Calculate total amount paid for an invoice (SECURITY-CRITICAL)

        Args:
            db: Database session
            invoice_id: Invoice ID
            workspace_id: Workspace ID to filter by

        Returns:
            Total payment amount
        """
        result = (
            db.query(func.sum(InvoicePayment.payment_amount))
            .filter(
                InvoicePayment.workspace_id == workspace_id,
                InvoicePayment.invoice_id == invoice_id,
                InvoicePayment.is_voided == False,
            )
            .scalar()
        )
        return result if result else Decimal('0.00')

invoice_payment_dao = InvoicePaymentDAO(InvoicePayment)
