"""Hidden per-workspace expense order used by the expense help tour."""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.dao.account_invoice import account_invoice_dao
from app.managers.account_invoice_manager import account_invoice_manager
from app.models.account import Account
from app.models.attachment import Attachment
from app.models.attachment_link import AttachmentLink
from app.models.discussion import Discussion
from app.models.expense_order import ExpenseOrder
from app.models.order_template import OrderTemplate
from app.models.order_template_item import OrderTemplateItem
from app.models.expense_order_approver import ExpenseOrderApprover
from app.models.expense_order_event import ExpenseOrderEvent
from app.models.expense_order_item import ExpenseOrderItem
from app.models.factory import Factory
from app.models.invoice_payment import InvoicePayment
from app.utils.time import utcnow

TOUR_EXPENSE_NUMBER = "EXP-TOUR-SAMPLE"
TOUR_TEMPLATE_NAME = "Factory utilities"
TOUR_DESCRIPTION = "Factory utilities — tour sample"
TOUR_COMMENT = "Approve, then the draft invoice appears — same rhythm as a real expense order."

TOUR_LINES = (
    {"description": "Electricity", "unit": "month", "qty": Decimal("1"), "price": Decimal("1500.00")},
    {"description": "Water", "unit": "month", "qty": Decimal("2"), "price": Decimal("200.00")},
)


def reject_tour_sample_action(eo: ExpenseOrder, detail: str) -> None:
    if eo.is_tour_sample:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=detail)


def reject_tour_template_action(tpl: OrderTemplate, detail: str) -> None:
    if tpl.is_tour_sample:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=detail)


def get_expense_tour_template(db: Session, *, workspace_id: int) -> OrderTemplate | None:
    return (
        db.query(OrderTemplate)
        .filter(
            OrderTemplate.workspace_id == workspace_id,
            OrderTemplate.is_tour_sample.is_(True),
        )
        .first()
    )


def _seed_tour_template_items(db: Session, *, workspace_id: int, template_id: int) -> None:
    db.query(OrderTemplateItem).filter(
        OrderTemplateItem.order_template_id == template_id,
        OrderTemplateItem.workspace_id == workspace_id,
    ).delete(synchronize_session=False)
    for index, spec in enumerate(TOUR_LINES, start=1):
        line_total = spec["qty"] * spec["price"]
        db.add(
            OrderTemplateItem(
                workspace_id=workspace_id,
                order_template_id=template_id,
                line_number=index,
                description=spec["description"],
                quantity=spec["qty"],
                unit=spec["unit"],
                unit_price=spec["price"],
                line_subtotal=line_total,
            )
        )


def ensure_expense_tour_template(db: Session, *, workspace_id: int, user_id: int) -> OrderTemplate:
    existing = get_expense_tour_template(db, workspace_id=workspace_id)
    if existing is not None:
        return existing

    factory_id = _factory_id(db, workspace_id, user_id)
    account_id = _account_id(db, workspace_id, user_id)

    tpl = OrderTemplate(
        workspace_id=workspace_id,
        template_name=TOUR_TEMPLATE_NAME,
        description=TOUR_DESCRIPTION,
        account_id=account_id,
        expense_category="factory",
        cost_center_id=factory_id,
        is_recurring=False,
        is_tour_sample=True,
        is_active=True,
        requires_approval=True,
        created_by=user_id,
    )
    db.add(tpl)
    db.flush()
    _seed_tour_template_items(db, workspace_id=workspace_id, template_id=tpl.id)
    db.flush()
    db.refresh(tpl)
    return tpl


def reset_expense_tour_template(db: Session, tpl: OrderTemplate, *, user_id: int) -> OrderTemplate:
    if not tpl.is_tour_sample:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Not a tour expense template")

    factory_id = _factory_id(db, tpl.workspace_id, user_id)
    account_id = _account_id(db, tpl.workspace_id, user_id)
    tpl.template_name = TOUR_TEMPLATE_NAME
    tpl.description = TOUR_DESCRIPTION
    tpl.account_id = account_id
    tpl.expense_category = "factory"
    tpl.cost_center_id = factory_id
    tpl.is_recurring = False
    tpl.is_active = True
    tpl.updated_by = user_id
    tpl.updated_at = utcnow()
    _seed_tour_template_items(db, workspace_id=tpl.workspace_id, template_id=tpl.id)
    db.flush()
    db.refresh(tpl)
    return tpl


def get_expense_tour_sample(db: Session, *, workspace_id: int) -> ExpenseOrder | None:
    return (
        db.query(ExpenseOrder)
        .filter(
            ExpenseOrder.workspace_id == workspace_id,
            ExpenseOrder.is_tour_sample.is_(True),
        )
        .first()
    )


def ensure_expense_tour_sample(db: Session, *, workspace_id: int, user_id: int) -> ExpenseOrder:
    ensure_expense_tour_template(db, workspace_id=workspace_id, user_id=user_id)
    existing = get_expense_tour_sample(db, workspace_id=workspace_id)
    if existing is not None:
        return existing

    today = utcnow().date()
    factory_id = _factory_id(db, workspace_id, user_id)
    account_id = _account_id(db, workspace_id, user_id)
    total = sum(line["qty"] * line["price"] for line in TOUR_LINES)

    eo = ExpenseOrder(
        workspace_id=workspace_id,
        expense_number=TOUR_EXPENSE_NUMBER,
        is_tour_sample=True,
        account_id=account_id,
        expense_category="factory",
        cost_center_id=factory_id,
        expense_date=today,
        due_date=today + timedelta(days=30),
        subtotal=total,
        total_amount=total,
        required_approvals=1,
        description=TOUR_DESCRIPTION,
        created_by=user_id,
    )
    db.add(eo)
    db.flush()

    for index, spec in enumerate(TOUR_LINES, start=1):
        line_total = spec["qty"] * spec["price"]
        db.add(
            ExpenseOrderItem(
                workspace_id=workspace_id,
                expense_order_id=eo.id,
                line_number=index,
                description=spec["description"],
                quantity=spec["qty"],
                unit=spec["unit"],
                unit_price=spec["price"],
                line_subtotal=line_total,
            )
        )

    db.add(
        ExpenseOrderApprover(
            workspace_id=workspace_id,
            expense_order_id=eo.id,
            user_id=user_id,
            assigned_by=user_id,
            approved=False,
        )
    )
    db.add(
        Discussion(
            workspace_id=workspace_id,
            entity_type="expense_order",
            entity_id=eo.id,
            user_id=user_id,
            message=TOUR_COMMENT,
        )
    )
    db.flush()
    db.refresh(eo)
    return eo


def apply_expense_tour_template(db: Session, eo: ExpenseOrder, *, user_id: int) -> ExpenseOrder:
    """Rewrite the sample from the code template. Does not commit."""
    if not eo.is_tour_sample:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Not a sample expense order")

    tour_tpl = ensure_expense_tour_template(db, workspace_id=eo.workspace_id, user_id=user_id)
    reset_expense_tour_template(db, tour_tpl, user_id=user_id)

    _clear_sample_children(db, eo, user_id=user_id)

    today = utcnow().date()
    factory_id = _factory_id(db, eo.workspace_id, user_id)
    account_id = _account_id(db, eo.workspace_id, user_id)
    total = sum(line["qty"] * line["price"] for line in TOUR_LINES)

    eo.expense_number = TOUR_EXPENSE_NUMBER
    eo.account_id = account_id
    eo.expense_category = "factory"
    eo.cost_center_id = factory_id
    eo.expense_date = today
    eo.due_date = today + timedelta(days=30)
    eo.subtotal = total
    eo.total_amount = total
    eo.required_approvals = 1
    eo.description = TOUR_DESCRIPTION
    eo.invoice_id = None
    eo.voided = False
    eo.void_note = None
    eo.voided_at = None
    eo.voided_by = None
    eo.approved_by = None
    eo.approved_at = None
    eo.completed_by = None
    eo.completed_at = None
    eo.updated_by = user_id
    eo.updated_at = utcnow()
    eo.items_updated_at = None

    for index, spec in enumerate(TOUR_LINES, start=1):
        line_total = spec["qty"] * spec["price"]
        db.add(
            ExpenseOrderItem(
                workspace_id=eo.workspace_id,
                expense_order_id=eo.id,
                line_number=index,
                description=spec["description"],
                quantity=spec["qty"],
                unit=spec["unit"],
                unit_price=spec["price"],
                line_subtotal=line_total,
            )
        )

    db.query(ExpenseOrderApprover).filter(ExpenseOrderApprover.expense_order_id == eo.id).delete(
        synchronize_session=False
    )
    db.add(
        ExpenseOrderApprover(
            workspace_id=eo.workspace_id,
            expense_order_id=eo.id,
            user_id=user_id,
            assigned_by=user_id,
            approved=False,
        )
    )
    db.add(
        Discussion(
            workspace_id=eo.workspace_id,
            entity_type="expense_order",
            entity_id=eo.id,
            user_id=user_id,
            message=TOUR_COMMENT,
        )
    )
    db.flush()
    db.refresh(eo)
    return eo


def _clear_sample_children(db: Session, eo: ExpenseOrder, *, user_id: int) -> None:
    if eo.invoice_id is not None:
        invoice = account_invoice_dao.get_by_id_and_workspace(
            db, id=eo.invoice_id, workspace_id=eo.workspace_id
        )
        # Unlink first so the order row does not keep a FK to an invoice we delete.
        eo.invoice_id = None
        db.flush()
        if invoice:
            db.query(InvoicePayment).filter(
                InvoicePayment.invoice_id == invoice.id,
                InvoicePayment.workspace_id == eo.workspace_id,
            ).delete(synchronize_session=False)
            # Payment rows are gone, but paid_amount stays on the invoice.
            # revert_to_draft rejects any paid_amount > 0 and rolls the reset back.
            if invoice.invoice_status == "confirmed":
                invoice.paid_amount = Decimal("0")
                invoice.payment_status = "unpaid"
                db.flush()
                account_invoice_manager.revert_to_draft(
                    session=db,
                    invoice_id=invoice.id,
                    workspace_id=eo.workspace_id,
                    user_id=user_id,
                )
            if invoice.invoice_status == "draft":
                account_invoice_manager.delete_invoice(
                    db, invoice.id, eo.workspace_id, user_id
                )

    db.query(ExpenseOrderItem).filter(ExpenseOrderItem.expense_order_id == eo.id).delete(
        synchronize_session=False
    )
    db.query(ExpenseOrderApprover).filter(ExpenseOrderApprover.expense_order_id == eo.id).delete(
        synchronize_session=False
    )
    db.query(ExpenseOrderEvent).filter(ExpenseOrderEvent.expense_order_id == eo.id).delete(
        synchronize_session=False
    )
    db.query(Discussion).filter(
        Discussion.workspace_id == eo.workspace_id,
        Discussion.entity_type == "expense_order",
        Discussion.entity_id == eo.id,
    ).delete(synchronize_session=False)

    link_rows = (
        db.query(AttachmentLink)
        .filter(
            AttachmentLink.workspace_id == eo.workspace_id,
            AttachmentLink.entity_type == "expense_order",
            AttachmentLink.entity_id == eo.id,
        )
        .all()
    )
    attachment_ids = [link.attachment_id for link in link_rows]
    for link in link_rows:
        db.delete(link)
    if attachment_ids:
        db.query(Attachment).filter(Attachment.id.in_(attachment_ids)).update(
            {Attachment.is_deleted: True, Attachment.deleted_at: utcnow()},
            synchronize_session=False,
        )
    db.flush()


def _factory_id(db: Session, workspace_id: int, user_id: int) -> int:
    factory = (
        db.query(Factory)
        .filter(
            Factory.workspace_id == workspace_id,
            Factory.is_deleted.is_(False),
        )
        .order_by(Factory.id.asc())
        .first()
    )
    if factory is not None:
        return factory.id
    created = Factory(
        workspace_id=workspace_id,
        name="Tour sample mill",
        abbreviation="TSM",
        created_by=user_id,
        is_active=True,
        is_deleted=False,
    )
    db.add(created)
    db.flush()
    return created.id


def _account_id(db: Session, workspace_id: int, user_id: int) -> int:
    account = (
        db.query(Account)
        .filter(
            Account.workspace_id == workspace_id,
            Account.is_deleted.is_(False),
        )
        .order_by(Account.id.asc())
        .first()
    )
    if account is not None:
        return account.id
    created = Account(
        workspace_id=workspace_id,
        name="Sample utility",
        created_by=user_id,
        is_active=True,
        is_deleted=False,
        allow_invoices=True,
    )
    db.add(created)
    db.flush()
    return created.id
