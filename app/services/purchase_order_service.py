"""Purchase Order Service - transaction orchestration"""
import logging
from datetime import date, datetime
from decimal import Decimal
from typing import List, Optional
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from fastapi import HTTPException, status

from app.services.base_service import BaseService
from app.services.purchase_tour_sample import (
    apply_purchase_tour_template,
    ensure_purchase_tour_sample,
    reject_tour_sample_action,
)
from app.managers.purchase_order_manager import purchase_order_manager
from app.managers.account_invoice_manager import account_invoice_manager
from app.models.purchase_order import PurchaseOrder
from app.models.purchase_order_item import PurchaseOrderItem
from app.models.order_workflow import OrderWorkflow
from app.dao.purchase_order import purchase_order_dao
from app.dao.transfer_order import transfer_order_dao
from app.dao.work_order import work_order_dao
from app.dao.machine import machine_dao
from app.dao.factory import factory_dao
from app.dao.project_component import project_component_dao
from app.models.enums import WorkOrderStatusEnum
from app.schemas.purchase_order import (
    PurchaseOrderCreate, PurchaseOrderUpdate,
    PurchaseOrderItemCreate, PurchaseOrderItemUpdate,
    PurchaseOrderItemSyncRequest,
    ActiveOrderRow,
)
from app.dao.account_invoice import account_invoice_dao
from app.schemas.account_invoice import AccountInvoiceCreate, AccountInvoiceUpdate
from app.models.po_receive_event import PoReceiveEvent, PoReceiveEventItem
from app.managers.po_receive_inventory import post_receive_event_inventory, reverse_po_receive_inventory
from app.schemas.po_receive_event import PoReceiveEventCreate, PoReceiveEventResponse, PoReceiveEventItemResponse
from app.models.purchase_order_return import PurchaseOrderReturn
from app.dao.purchase_order_return import purchase_order_return_dao, purchase_order_return_item_dao
from app.managers.purchase_order_return_manager import purchase_order_return_manager
from app.managers.po_return_inventory import post_purchase_return_inventory
from app.schemas.purchase_order_return import PurchaseOrderReturnCreate
from app.services.approval_notification_service import (
    detect_section_unconfirmed,
    handle_add_approver,
    handle_order_update_notifications,
    notify_invoice_action,
    notify_section_confirm_needed,
)
from app.utils.time import utcnow

logger = logging.getLogger(__name__)


class PurchaseOrderService(BaseService):
    """Service for purchase order workflows. Handles commit/rollback."""

    def __init__(self):
        super().__init__()
        self.manager = purchase_order_manager
        self.account_invoice_manager = account_invoice_manager

    def _integrity_context(self, exc: IntegrityError) -> tuple[str | None, str | None]:
        orig = getattr(exc, 'orig', None)
        diag = getattr(orig, 'diag', None) if orig else None
        table = getattr(diag, 'table_name', None) if diag else None
        column = getattr(diag, 'column_name', None) if diag else None
        return table, column

    def _handle_item_integrity_error(
        self, exc: IntegrityError, *, phase: str = 'items'
    ) -> None:
        orig = getattr(exc, 'orig', None)
        pgcode = getattr(orig, 'pgcode', None) if orig else None
        err = str(exc).lower()
        orig_err = str(orig).lower() if orig else ''
        combined = f'{err} {orig_err}'
        table, column = self._integrity_context(exc)

        if pgcode == '23514' or 'check constraint' in combined or '23514' in combined:
            if (
                'quantity_ordered' in combined
                or 'quantity_received' in combined
                or ('ordered' in combined and 'received' in combined)
            ):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail='Ordered quantity cannot be less than received quantity',
                ) from exc
            if 'invoice_amount' in combined or 'paid_amount' in combined:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail='Order total cannot be less than amount already paid on the linked invoice',
                ) from exc
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail='Update violates a business rule. Check amounts and quantities.',
            ) from exc

        if pgcode == '23505' or 'unique constraint' in combined or 'duplicate' in combined:
            if table == 'account_invoices' or phase == 'invoice':
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail='A draft invoice for this order already exists',
                ) from exc
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail='That catalog item is already on this purchase order',
            ) from exc

        if pgcode == '23502' or 'not-null constraint' in combined or 'null value' in combined:
            if table in ('account_invoices', 'financial_audit_logs', 'invoice_status_tracker') or phase == 'invoice':
                loc = f' ({table}.{column})' if table and column else ''
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        f'Could not sync the draft invoice for this order{loc}. '
                        'Save the supplier section again, then retry editing items.'
                    ),
                ) from exc
            loc = f' ({table}.{column})' if table and column else ''
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f'Order line data is incomplete{loc}. Refresh the page and try again.'
                ),
            ) from exc

        if pgcode == '23503' or 'foreign key constraint' in combined:
            if table in ('account_invoices', 'financial_audit_logs') or phase == 'invoice':
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail='The selected supplier or linked invoice is invalid. Refresh and try again.',
                ) from exc
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail='A linked catalog item or order reference is missing. Refresh the page and try again.',
            ) from exc

        logger.exception('IntegrityError during PO %s operation (table=%s column=%s)', phase, table, column)
        if phase == 'invoice':
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail='Could not sync the draft invoice after saving items. Refresh and try again.',
            ) from exc
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail='Could not save order items. Refresh the page and try again.',
        ) from exc

    def _build_invoice_items_from_po(self, po: PurchaseOrder) -> list[dict]:
        """Build invoice item dicts from PO line items."""
        items = []
        for po_item in sorted(getattr(po, 'line_items', []) or [], key=lambda x: x.line_number):
            items.append({
                "line_number": po_item.line_number,
                "description": po_item.item_name or f"Item {po_item.item_id}",
                "item_id": po_item.item_id,
                "source_order_item_id": po_item.id,
                "source_order_item_type": "po_item",
                "quantity": po_item.quantity_ordered,
                "unit": po_item.item_unit,
                "unit_price": po_item.unit_price,
                "line_subtotal": po_item.line_subtotal,
            })
        return items

    def _delete_linked_draft_invoice_for_po(
        self,
        db: Session,
        po: PurchaseOrder,
        workspace_id: int,
        user_id: int,
    ) -> None:
        """Drop the auto-draft invoice when base sections are unconfirmed. No-op if none/not draft."""
        if po.invoice_id is None:
            return
        invoice = account_invoice_dao.get_by_id_and_workspace(
            db, id=po.invoice_id, workspace_id=workspace_id
        )
        if not invoice or invoice.invoice_status != 'draft':
            return
        invoice_id = po.invoice_id
        self.account_invoice_manager.delete_invoice(db, invoice_id, workspace_id, user_id)
        self.manager.unlink_invoice_from_po(
            db, po, user_id,
            f'Draft invoice #{invoice_id} deleted',
            event_type='invoice_draft_deleted',
        )

    def sync_draft_invoice_for_tour_sample(
        self,
        db: Session,
        po: PurchaseOrder,
        workspace_id: int,
        user_id: int,
    ) -> int | None:
        """Create/update the tour sample's mock draft invoice (help guide only)."""
        if not po.is_tour_sample:
            return None
        return self._sync_draft_invoice_for_po(
            db, po, workspace_id, user_id, force_create=True, allow_tour_sample=True
        )

    def _sync_draft_invoice_for_po(
        self,
        db: Session,
        po: PurchaseOrder,
        workspace_id: int,
        user_id: int,
        force_create: bool = False,
        allow_tour_sample: bool = False,
    ) -> int | None:
        """Ensure a draft payable invoice exists and mirrors PO supplier, totals, and items.

        When base sections are unconfirmed, deletes the linked auto-draft instead of
        leaving a stale invoice. Returns new invoice id when a draft was created, else None.
        """
        # Tour sample: skip draft until user confirms all base sections (interactive guide).
        if po.is_tour_sample and not allow_tour_sample:
            if not self.manager._base_sections_confirmed(po):
                return None
        if self.manager.is_po_financially_locked(db, po):
            return None
        if not force_create and not self.manager._base_sections_confirmed(po):
            self._delete_linked_draft_invoice_for_po(db, po, workspace_id, user_id)
            return None
        if force_create and not self.manager._base_sections_confirmed(po):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail='Confirm supplier, order details, and items before creating a draft invoice',
            )
        if po.account_id is None:
            return None

        description = f"Purchase order {po.po_number}"
        notes = po.description

        if po.invoice_id is None:
            invoice_in = AccountInvoiceCreate(
                account_id=po.account_id,
                order_id=po.id,
                order_type="purchase_order",
                invoice_type="payable",
                invoice_amount=Decimal("0.00"),  # recalculated after items sync
                invoice_number=None,
                vendor_invoice_number=None,
                invoice_date=po.order_date or date.today(),
                due_date=None,
                description=description,
                notes=notes,
                allow_payments=True,
                payment_locked_reason=None,
            )
            try:
                invoice = self.account_invoice_manager.create_invoice(
                    session=db,
                    invoice_data=invoice_in,
                    workspace_id=workspace_id,
                    user_id=user_id,
                )
            except HTTPException as exc:
                if exc.status_code == status.HTTP_404_NOT_FOUND:
                    db.refresh(po)
                    if po.invoice_id is not None:
                        return None
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        detail='The selected supplier account was not found. Re-select the supplier.',
                    ) from exc
                raise
            po.invoice_id = invoice.id
            po.invoice_ever_linked = True
            if po.is_tour_sample:
                invoice.is_tour_sample = True
            db.flush()
            # Sync items for freshly created invoice
            db.refresh(po)
            self.account_invoice_manager.sync_items_from_list(
                db, invoice, self._build_invoice_items_from_po(po), user_id
            )
            self.manager.log_event(
                db, po.id, workspace_id, 'invoice_draft_created',
                f'Draft invoice #{invoice.id} linked to {po.po_number}',
                user_id, metadata={'invoice_id': invoice.id},
            )
            db.flush()
            return invoice.id

        invoice = account_invoice_dao.get_by_id_and_workspace(
            db, id=po.invoice_id, workspace_id=workspace_id
        )
        if not invoice or invoice.invoice_status != 'draft':
            return None

        new_account_id = po.account_id
        account_changed = invoice.account_id != new_account_id
        notes_changed = (invoice.notes or None) != (notes or None)
        desc_changed = (invoice.description or None) != description

        if account_changed and po.invoice_confirmed:
            po.invoice_confirmed = False
            self.manager.reset_approvals(
                db, po.id, workspace_id, user_id,
                reason='Draft invoice changed after order update',
            )
            notify_section_confirm_needed(
                db,
                workspace_id=workspace_id,
                entity_type='purchase_order',
                entity_id=po.id,
                actor_user_id=user_id,
                order=po,
                reason='Draft invoice changed — approvals reset; re-confirm sections',
            )
            self.manager.log_event(
                db, po.id, workspace_id, 'invoice_unconfirmed',
                'Draft invoice unconfirmed after order sync', user_id,
            )

        invoice_updates: dict = {}
        if account_changed:
            invoice_updates['account_id'] = new_account_id
        if desc_changed:
            invoice_updates['description'] = description
        if notes_changed:
            invoice_updates['notes'] = notes
        if invoice_updates:
            self.account_invoice_manager.update_invoice(
                db, po.invoice_id, AccountInvoiceUpdate(**invoice_updates),
                workspace_id, user_id,
            )

        # Always re-sync items from current PO state
        db.refresh(po)
        self.account_invoice_manager.sync_items_from_list(
            db, invoice, self._build_invoice_items_from_po(po), user_id
        )
        db.flush()

        return None

    def _emit_po_invoice_draft_notification(
        self,
        db: Session,
        po: PurchaseOrder,
        workspace_id: int,
        user_id: int,
        invoice_id: int | None,
    ) -> None:
        if invoice_id is None:
            return
        notify_invoice_action(
            db,
            workspace_id=workspace_id,
            entity_type='purchase_order',
            entity_id=po.id,
            actor_user_id=user_id,
            invoice_id=invoice_id,
            action='draft',
            order=po,
        )

    def create_purchase_order(
        self, db: Session, po_in: PurchaseOrderCreate,
        workspace_id: int, user_id: int
    ) -> PurchaseOrder:
        last_integrity: IntegrityError | None = None
        try:
            for _ in range(5):
                try:
                    record = self.manager.create_purchase_order(
                        db, data=po_in, workspace_id=workspace_id, user_id=user_id
                    )
                    new_invoice_id = self._sync_draft_invoice_for_po(db, record, workspace_id, user_id)
                    self._emit_po_invoice_draft_notification(
                        db, record, workspace_id, user_id, new_invoice_id
                    )
                    self._commit_transaction(db)
                    db.refresh(record)
                    return record
                except IntegrityError as exc:
                    last_integrity = exc
                    self._rollback_transaction(db)
                    err = str(exc).lower()
                    if 'po_number' not in err and 'uq_po_workspace_number' not in err:
                        raise
            if last_integrity:
                err = str(last_integrity).lower()
                if 'po_number' in err or 'uq_po_workspace_number' in err:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="Could not assign a unique PO number. Please try again.",
                    ) from last_integrity
                raise last_integrity
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to create purchase order",
            )
        except HTTPException:
            raise
        except Exception:
            self._rollback_transaction(db)
            raise

    def update_purchase_order(
        self, db: Session, po_id: int, po_in: PurchaseOrderUpdate,
        workspace_id: int, user_id: int
    ) -> PurchaseOrder:
        try:
            po_before = self.manager.get_purchase_order(db, po_id, workspace_id)
            was_ready = self.manager._base_sections_confirmed(po_before)
            update_dict = po_in.model_dump(exclude_unset=True, exclude_none=True)
            section_unconfirmed = detect_section_unconfirmed(
                'purchase_order', po_before, update_dict
            )

            record = self.manager.update_purchase_order(
                db, po_id=po_id, data=po_in, workspace_id=workspace_id, user_id=user_id
            )
            handle_order_update_notifications(
                db,
                workspace_id=workspace_id,
                entity_type='purchase_order',
                entity_id=po_id,
                actor_user_id=user_id,
                order=record,
                was_ready=was_ready,
                section_was_unconfirmed=section_unconfirmed,
            )
            new_invoice_id = self._sync_draft_invoice_for_po(db, record, workspace_id, user_id)
            self._emit_po_invoice_draft_notification(
                db, record, workspace_id, user_id, new_invoice_id
            )
            self._commit_transaction(db)
            db.refresh(record)
            return record
        except IntegrityError as exc:
            self._rollback_transaction(db)
            self._handle_item_integrity_error(exc, phase='invoice')
        except HTTPException:
            self._rollback_transaction(db)
            raise
        except Exception:
            self._rollback_transaction(db)
            raise

    def get_tour_sample(self, db: Session, workspace_id: int, user_id: int) -> PurchaseOrder:
        try:
            po = ensure_purchase_tour_sample(db, workspace_id=workspace_id, user_id=user_id)
            self._commit_transaction(db)
            db.refresh(po)
            self._attach_invoice_payment_status(db, [po])
            return po
        except Exception:
            self._rollback_transaction(db)
            raise

    def reset_tour_sample(self, db: Session, workspace_id: int, user_id: int) -> PurchaseOrder:
        try:
            po = ensure_purchase_tour_sample(db, workspace_id=workspace_id, user_id=user_id)
            apply_purchase_tour_template(db, po, user_id=user_id)
            self._commit_transaction(db)
            db.refresh(po)
            self._attach_invoice_payment_status(db, [po])
            return po
        except Exception:
            self._rollback_transaction(db)
            raise

    def get_purchase_order(self, db: Session, po_id: int, workspace_id: int) -> PurchaseOrder:
        po = self.manager.get_purchase_order(db, po_id, workspace_id)
        self._attach_invoice_payment_status(db, [po])
        if self.manager.sync_po_stage(db, po, workspace_id, None):
            self._commit_transaction(db)
            db.refresh(po)
        return po

    def mark_order_complete(
        self, db: Session, po_id: int, workspace_id: int, user_id: int
    ) -> PurchaseOrder:
        try:
            existing = self.manager.get_purchase_order(db, po_id, workspace_id)
            record = self.manager.mark_order_complete(
                db, po_id=po_id, workspace_id=workspace_id, user_id=user_id
            )
            self._commit_transaction(db)
            db.refresh(record)
            return record
        except HTTPException:
            self._rollback_transaction(db)
            raise
        except Exception:
            self._rollback_transaction(db)
            raise

    def list_purchase_orders(
        self, db: Session, workspace_id: int,
        account_id: Optional[int] = None,
        invoice_id: Optional[int] = None,
        skip: int = 0, limit: int = 100,
        **hub_filters,
    ):
        return self.list_purchase_orders_page(
            db,
            workspace_id,
            skip=skip,
            limit=limit,
            account_id=account_id,
            invoice_id=invoice_id,
            **hub_filters,
        )

    def _hub_filter_kwargs(
        self,
        *,
        account_id: Optional[int] = None,
        invoice_id: Optional[int] = None,
        date_from: Optional[date] = None,
        date_to: Optional[date] = None,
        status_ids: Optional[List[int]] = None,
        factory_id: Optional[int] = None,
        destination_type: Optional[str] = None,
        invoice_filter: Optional[str] = None,
        search: Optional[str] = None,
        exclude_complete: bool = False,
        exclude_voided: bool = False,
    ) -> dict:
        return {
            "account_id": account_id,
            "invoice_id": invoice_id,
            "date_from": date_from,
            "date_to": date_to,
            "status_ids": status_ids,
            "factory_id": factory_id,
            "destination_type": destination_type,
            "invoice_filter": invoice_filter if invoice_filter and invoice_filter != "all" else None,
            "search": search,
            "exclude_complete": exclude_complete,
            "exclude_voided": exclude_voided,
        }

    def _prepare_listed_orders(self, db: Session, workspace_id: int, orders: List[PurchaseOrder]) -> List[PurchaseOrder]:
        self._attach_invoice_payment_status(db, orders)
        self._attach_item_summaries(db, workspace_id, orders)
        stage_changed = any(
            self.manager.sync_po_stage(db, po, workspace_id, None) for po in orders
        )
        if stage_changed:
            self._commit_transaction(db)
        return orders

    def list_purchase_orders_page(
        self,
        db: Session,
        workspace_id: int,
        *,
        skip: int = 0,
        limit: int = 50,
        account_id: Optional[int] = None,
        invoice_id: Optional[int] = None,
        date_from: Optional[date] = None,
        date_to: Optional[date] = None,
        status_ids: Optional[List[int]] = None,
        factory_id: Optional[int] = None,
        destination_type: Optional[str] = None,
        invoice_filter: Optional[str] = None,
        search: Optional[str] = None,
        exclude_complete: bool = False,
        exclude_voided: bool = False,
    ):
        from app.schemas.purchase_order import PurchaseOrderListResponse

        filters = self._hub_filter_kwargs(
            account_id=account_id,
            invoice_id=invoice_id,
            date_from=date_from,
            date_to=date_to,
            status_ids=status_ids,
            factory_id=factory_id,
            destination_type=destination_type,
            invoice_filter=invoice_filter,
            search=search,
            exclude_complete=exclude_complete,
            exclude_voided=exclude_voided,
        )
        total = self.manager.count_purchase_orders_for_hub(db, workspace_id, **filters)
        orders = self.manager.list_purchase_orders_for_hub(
            db, workspace_id, skip=skip, limit=limit, **filters
        )
        orders = self._prepare_listed_orders(db, workspace_id, orders)
        return PurchaseOrderListResponse(
            items=orders,
            total=total,
            skip=skip,
            limit=limit,
            has_more=skip + len(orders) < total,
        )

    def get_purchase_order_hub_stats(
        self,
        db: Session,
        workspace_id: int,
        *,
        account_id: Optional[int] = None,
        invoice_id: Optional[int] = None,
        date_from: Optional[date] = None,
        date_to: Optional[date] = None,
        status_ids: Optional[List[int]] = None,
        factory_id: Optional[int] = None,
        destination_type: Optional[str] = None,
        invoice_filter: Optional[str] = None,
        search: Optional[str] = None,
        exclude_complete: bool = False,
        exclude_voided: bool = False,
    ):
        from app.schemas.purchase_order import PurchaseOrderHubStatsResponse

        filters = self._hub_filter_kwargs(
            account_id=account_id,
            invoice_id=invoice_id,
            date_from=date_from,
            date_to=date_to,
            status_ids=status_ids,
            factory_id=factory_id,
            destination_type=destination_type,
            invoice_filter=invoice_filter,
            search=search,
            exclude_complete=exclude_complete,
            exclude_voided=exclude_voided,
        )
        total_count, total_value, open_count, open_value, not_invoiced_count = (
            self.manager.purchase_order_hub_stats(db, workspace_id, **filters)
        )
        recent = self.manager.list_purchase_orders_recent_for_hub(
            db, workspace_id, limit=10, **filters
        )
        pending = self.manager.purchase_order_pending_highlights_for_hub(
            db, workspace_id, **filters
        )
        from app.services.order_hub_stats_helpers import (
            pending_highlight_from_dict,
            purchase_order_to_recent_summary,
        )

        return PurchaseOrderHubStatsResponse(
            total_count=total_count,
            total_value=total_value,
            open_count=open_count,
            open_value=open_value,
            not_invoiced_count=not_invoiced_count,
            recent_orders=[purchase_order_to_recent_summary(o) for o in recent],
            pending_planning_count=pending["pending_planning_count"],
            pending_planning=[
                pending_highlight_from_dict(x) for x in pending["pending_planning"]
            ],
            missing_invoice_count=pending["missing_invoice_count"],
            missing_invoice=[
                pending_highlight_from_dict(x) for x in pending["missing_invoice"]
            ],
            oldest_drafts=[
                pending_highlight_from_dict(x) for x in pending["oldest_drafts"]
            ],
        )

    @staticmethod
    def _attach_invoice_payment_status(db: Session, orders: List[PurchaseOrder]) -> None:
        """Batch-fetch invoice payment_status and attach as a transient attribute."""
        from app.models.account_invoice import AccountInvoice
        invoice_ids = [o.invoice_id for o in orders if o.invoice_id is not None]
        if not invoice_ids:
            for o in orders:
                o.invoice_payment_status = None
            return
        rows = db.query(AccountInvoice.id, AccountInvoice.payment_status).filter(
            AccountInvoice.id.in_(invoice_ids)
        ).all()
        status_map = {inv_id: ps for inv_id, ps in rows}
        for o in orders:
            o.invoice_payment_status = status_map.get(o.invoice_id)

    @staticmethod
    def _attach_item_summaries(db: Session, workspace_id: int, orders: List[PurchaseOrder]) -> None:
        from decimal import Decimal

        from app.dao.purchase_order import purchase_order_item_dao

        po_ids = [o.id for o in orders]
        summaries = purchase_order_item_dao.summarize_by_purchase_order_ids(
            db, workspace_id=workspace_id, purchase_order_ids=po_ids
        )
        name_previews = purchase_order_item_dao.preview_names_by_purchase_order_ids(
            db, workspace_id=workspace_id, purchase_order_ids=po_ids
        )
        zero = Decimal("0")
        for o in orders:
            summary = summaries.get(o.id)
            if summary is None:
                o.item_count = 0
                o.quantity_ordered_total = zero
                o.quantity_received_total = zero
            else:
                o.item_count = summary["item_count"]
                o.quantity_ordered_total = summary["quantity_ordered_total"]
                o.quantity_received_total = summary["quantity_received_total"]
            o.item_names_preview = name_previews.get(o.id, [])

    def create_receive_event(
        self, db: Session, po_id: int, workspace_id: int, user_id: int,
        data: PoReceiveEventCreate
    ) -> PoReceiveEventResponse:
        """Record a receive batch or quantity correction against a PO."""
        po = self.manager.get_purchase_order(db, po_id, workspace_id)
        if po.voided:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='Cannot receive against a voided purchase order')
        if po.order_completed:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='Cannot receive against a completed purchase order')
        if po.invoice_id is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='Finalize the invoice before recording receiving')
        linked_invoice = account_invoice_dao.get_by_id_and_workspace(db, id=po.invoice_id, workspace_id=workspace_id)
        if not linked_invoice or linked_invoice.invoice_status not in ('confirmed', 'locked'):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='Finalize the invoice before recording receiving')

        item_map = {it.id: it for it in self.manager.item_dao.get_by_order(db, purchase_order_id=po_id, workspace_id=workspace_id)}

        for line in data.items:
            if line.po_item_id not in item_map:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f'Item {line.po_item_id} does not belong to this PO')
            it = item_map[line.po_item_id]
            new_qty = Decimal(str(it.quantity_received or 0)) + line.quantity_delta
            if new_qty < 0:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f'Resulting received quantity for item {line.po_item_id} cannot be negative')
            # A refunded quantity has already been settled — it can't be re-received on top.
            max_receivable = Decimal(str(it.quantity_ordered)) - Decimal(str(it.quantity_refunded or 0))
            if new_qty > max_receivable:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f'Resulting received quantity for item {line.po_item_id} exceeds ordered quantity')

        try:
            event = PoReceiveEvent(
                workspace_id=workspace_id,
                purchase_order_id=po_id,
                event_type=data.event_type,
                rcc=data.rcc.strip() if data.rcc else None,
                received_by=data.received_by.strip() if data.received_by else None,
                correction_note=data.correction_note.strip() if data.correction_note else None,
                performed_by=user_id,
                # Column default is Postgres now(), which follows the DB session
                # timezone. Naive values are later labeled UTC, so a Dhaka server
                # clock shows six hours ahead. Stamp UTC here instead.
                created_at=utcnow(),
            )
            db.add(event)
            db.flush()

            event_item_pairs: list[tuple[PoReceiveEventItem, PurchaseOrderItem]] = []
            for line in data.items:
                event_item = PoReceiveEventItem(
                    receive_event_id=event.id,
                    po_item_id=line.po_item_id,
                    quantity_delta=line.quantity_delta,
                )
                db.add(event_item)
                event_item_pairs.append((event_item, item_map[line.po_item_id]))
                it = item_map[line.po_item_id]
                it.quantity_received = Decimal(str(it.quantity_received or 0)) + line.quantity_delta

            db.flush()

            lines_posted = 0
            if not po.is_tour_sample:
                lines_posted = post_receive_event_inventory(
                    db, po, event_item_pairs, workspace_id, user_id
                )
            if lines_posted > 0:
                dest_label = (
                    'factory storage'
                    if po.destination_type == 'storage'
                    else 'machine inventory'
                    if po.destination_type == 'machine'
                    else 'inventory'
                )
                self.manager.log_event(
                    db,
                    po_id,
                    workspace_id,
                    'inventory_posted',
                    f'{lines_posted} receive line(s) posted to {dest_label}',
                    user_id,
                    metadata={
                        'receive_event_id': event.id,
                        'lines_posted': lines_posted,
                        'destination_type': po.destination_type,
                        'destination_id': po.destination_id,
                    },
                )

            rcc_part = f' RCC: {data.rcc}.' if data.rcc else ''
            by_part = f' Received by: {data.received_by}.' if data.received_by else ''
            total_delta = sum(line.quantity_delta for line in data.items)

            if data.event_type == 'receive':
                desc = f'Received {total_delta} unit(s) across {len(data.items)} item(s).{rcc_part}{by_part}'
                po_event_type = 'received'
            else:
                note_part = f' Note: {data.correction_note}' if data.correction_note else ''
                desc = f'Quantity correction: {total_delta:+g} unit(s) across {len(data.items)} item(s).{note_part}'
                po_event_type = 'quantity_correction'

            meta: dict = {'receive_event_id': event.id}
            if data.rcc:
                meta['rcc'] = data.rcc
            if data.received_by:
                meta['received_by'] = data.received_by
            if data.correction_note:
                meta['correction_note'] = data.correction_note

            self.manager.log_event(db, po_id, workspace_id, po_event_type, desc, user_id, metadata=meta)

            # Check if all items are now fully received → log milestone
            updated_items = self.manager.item_dao.get_by_order(db, purchase_order_id=po_id, workspace_id=workspace_id)
            all_fully_received = bool(updated_items) and all(
                Decimal(str(i.quantity_received or 0)) + Decimal(str(i.quantity_refunded or 0))
                >= Decimal(str(i.quantity_ordered))
                for i in updated_items
            )
            if all_fully_received:
                existing_events = self.manager.event_dao.get_by_order(db, purchase_order_id=po_id, workspace_id=workspace_id)
                already_logged = any(e.event_type == 'all_received' for e in existing_events)
                if not already_logged:
                    self.manager.log_event(db, po_id, workspace_id, 'all_received', 'All items received', user_id)

            self._commit_transaction(db)
            db.refresh(event)

            return self._build_receive_event_response(event)
        except HTTPException:
            self._rollback_transaction(db)
            raise
        except Exception:
            self._rollback_transaction(db)
            raise

    def list_receive_events(
        self, db: Session, po_id: int, workspace_id: int
    ) -> List[PoReceiveEventResponse]:
        self.manager.get_purchase_order(db, po_id, workspace_id)
        events = (
            db.query(PoReceiveEvent)
            .filter(PoReceiveEvent.purchase_order_id == po_id, PoReceiveEvent.workspace_id == workspace_id)
            .order_by(PoReceiveEvent.created_at.desc())
            .all()
        )
        return [self._build_receive_event_response(e) for e in events]

    @staticmethod
    def _build_receive_event_response(event: PoReceiveEvent) -> PoReceiveEventResponse:
        items = []
        for ei in event.items:
            po_item = ei.po_item
            items.append(PoReceiveEventItemResponse(
                id=ei.id,
                receive_event_id=ei.receive_event_id,
                po_item_id=ei.po_item_id,
                po_item_name=po_item.item_name if po_item else None,
                po_item_unit=po_item.item_unit if po_item else None,
                quantity_delta=ei.quantity_delta,
            ))
        return PoReceiveEventResponse(
            id=event.id,
            workspace_id=event.workspace_id,
            purchase_order_id=event.purchase_order_id,
            event_type=event.event_type,
            rcc=event.rcc,
            received_by=event.received_by,
            correction_note=event.correction_note,
            performed_by=event.performed_by,
            performer_name=event.performer.name if event.performer else None,
            created_at=event.created_at,
            items=items,
        )

    # ─── Returns ─────────────────────────────────────────────

    def _attach_return_invoice_for_po(
        self,
        db: Session,
        po: PurchaseOrder,
        ret: PurchaseOrderReturn,
        workspace_id: int,
        user_id: int,
    ) -> None:
        """Create and immediately confirm/lock a receivable credit-note invoice for a PO
        return (no commit). Returns keep the flow simple by skipping the draft step
        entirely — the invoice is final the moment the return starts. Cancelling the
        return (while still pending) voids this invoice instead of reverting it to draft.

        Deliberately not reusing/generalizing _sync_draft_invoice_for_po — that helper is
        tightly coupled to the PO's own single invoice_id slot and re-syncs on every order
        update, neither of which applies to a return's frozen, one-shot invoice.
        """
        invoice_in = AccountInvoiceCreate(
            account_id=po.account_id,
            order_id=po.id,
            order_type='purchase_order',
            invoice_type='receivable',
            invoice_amount=Decimal('0.00'),
            invoice_date=date.today(),
            description=f'Return credit note for {po.po_number} ({ret.return_number})',
            notes=ret.reason,
            allow_payments=True,
        )
        invoice = self.account_invoice_manager.create_invoice(
            session=db, invoice_data=invoice_in, workspace_id=workspace_id, user_id=user_id,
        )
        ret.invoice_id = invoice.id
        db.flush()

        return_items = purchase_order_return_item_dao.get_by_return(
            db, return_id=ret.id, workspace_id=workspace_id
        )
        item_dicts = [
            {
                'line_number': idx,
                'description': ri.item_name or f'Item {ri.item_id}',
                'item_id': ri.item_id,
                'source_order_item_id': ri.po_item_id,
                'source_order_item_type': 'po_item',
                'quantity': ri.quantity_returned,
                'unit': ri.item_unit,
                'unit_price': ri.unit_price or Decimal('0'),
                'line_subtotal': (ri.unit_price or Decimal('0')) * Decimal(str(ri.quantity_returned)),
            }
            for idx, ri in enumerate(return_items, start=1)
        ]
        self.account_invoice_manager.sync_items_from_list(db, invoice, item_dicts, user_id)
        self.account_invoice_manager.confirm_invoice(db, invoice.id, workspace_id, user_id)

    def start_return(
        self, db: Session, po_id: int, workspace_id: int, user_id: int, data: PurchaseOrderReturnCreate,
    ) -> PurchaseOrderReturn:
        """Start a return of previously-received PO items. Opens a receivable credit-note invoice."""
        try:
            po = self.manager.get_purchase_order(db, po_id, workspace_id)
            if po.voided:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail='Cannot return items on a voided purchase order',
                )
            items = self.manager.item_dao.get_by_order(db, purchase_order_id=po_id, workspace_id=workspace_id)
            if not any(Decimal(str(i.quantity_received or 0)) > 0 for i in items):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail='No items have been received yet — nothing to return',
                )

            built_items = purchase_order_return_manager.validate_and_build_items(
                db, purchase_order_id=po_id, workspace_id=workspace_id, data=data
            )

            self.manager.reopen_for_return(db, po, workspace_id, user_id)

            ret = purchase_order_return_dao.create_with_user(
                db, workspace_id=workspace_id, purchase_order_id=po_id, user_id=user_id,
                return_type=data.return_type, reason=data.reason, notes=data.notes,
            )
            for item_dict in built_items:
                purchase_order_return_item_dao.create(
                    db, obj_in={**item_dict, 'workspace_id': workspace_id, 'return_id': ret.id}
                )
            db.flush()

            self._attach_return_invoice_for_po(db, po, ret, workspace_id, user_id)

            total_qty = sum(item['quantity_returned'] for item in built_items)
            self.manager.log_event(
                db, po_id, workspace_id, 'return_started',
                f'Return {ret.return_number} started — {ret.return_type} '
                f'({total_qty} unit(s) across {len(built_items)} item(s))',
                user_id, metadata={'return_id': ret.id, 'invoice_id': ret.invoice_id, 'return_type': ret.return_type},
            )

            self._commit_transaction(db)
            db.refresh(ret)
            return ret
        except HTTPException:
            self._rollback_transaction(db)
            raise
        except Exception:
            self._rollback_transaction(db)
            raise

    def complete_return(
        self, db: Session, po_id: int, return_id: int, workspace_id: int, user_id: int,
    ) -> PurchaseOrderReturn:
        """Complete a pending return: bump returned quantities and post inventory out.

        The return's invoice is already confirmed at start_return — nothing to do with it here.
        """
        try:
            po = self.manager.get_purchase_order(db, po_id, workspace_id)
            ret = purchase_order_return_manager.get_return(db, return_id, po_id, workspace_id)
            if ret.status != 'pending':
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail='Only a pending return can be completed',
                )

            return_items = purchase_order_return_item_dao.get_by_return(
                db, return_id=ret.id, workspace_id=workspace_id
            )
            item_map = {
                it.id: it
                for it in self.manager.item_dao.get_by_order(db, purchase_order_id=po_id, workspace_id=workspace_id)
            }
            is_refund = ret.return_type == 'refund'
            pairs = []
            for ri in return_items:
                po_line = item_map.get(ri.po_item_id)
                if po_line is None:
                    continue
                delta = Decimal(str(ri.quantity_returned))
                po_line.quantity_returned = Decimal(str(po_line.quantity_returned or 0)) + delta
                # Reduce received either way — the goods physically left. 'replace' leaves
                # quantity_ordered untouched so the gap must be re-received; 'refund' also
                # bumps quantity_refunded, which counts toward the fully-received check so
                # nothing further needs to arrive for this quantity.
                po_line.quantity_received = Decimal(str(po_line.quantity_received or 0)) - delta
                if is_refund:
                    po_line.quantity_refunded = Decimal(str(po_line.quantity_refunded or 0)) + delta
                pairs.append((ri, po_line))
            db.flush()

            posted = post_purchase_return_inventory(db, po, pairs, workspace_id, user_id)

            ret.status = 'completed'
            ret.completed_at = utcnow()
            ret.completed_by = user_id
            db.flush()

            total_qty = sum(ri.quantity_returned for ri in return_items)
            gap_note = ' — re-receive to close the gap' if not is_refund else ''
            self.manager.log_event(
                db, po_id, workspace_id, 'return_completed',
                f'Return {ret.return_number} completed — {ret.return_type} '
                f'({total_qty} unit(s), {posted} inventory line(s) posted){gap_note}',
                user_id, metadata={'return_id': ret.id, 'return_type': ret.return_type},
            )

            self._commit_transaction(db)
            db.refresh(ret)
            return ret
        except HTTPException:
            self._rollback_transaction(db)
            raise
        except Exception:
            self._rollback_transaction(db)
            raise

    def void_return(
        self, db: Session, po_id: int, return_id: int, workspace_id: int, user_id: int, void_note: str,
    ) -> PurchaseOrderReturn:
        """Cancel a still-pending return: void its (already-confirmed) invoice and free up
        the quantity it had reserved so a new return can be started for the same items.
        Nothing physical has happened yet for a pending return (no quantity/inventory
        changes), so there's nothing else to reverse.
        """
        try:
            self.manager.get_purchase_order(db, po_id, workspace_id)
            ret = purchase_order_return_manager.get_return(db, return_id, po_id, workspace_id)
            if ret.status != 'pending':
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail='Only a pending return can be cancelled',
                )

            if ret.invoice_id is not None:
                self.account_invoice_manager.void_invoice(db, ret.invoice_id, workspace_id, user_id, void_note)

            ret.status = 'voided'
            purchase_order_return_manager.sync_return_paid(db, ret, workspace_id)
            db.flush()

            self.manager.log_event(
                db, po_id, workspace_id, 'return_voided',
                f'Return {ret.return_number} cancelled — {void_note}',
                user_id, metadata={'return_id': ret.id, 'void_note': void_note},
            )

            self._commit_transaction(db)
            db.refresh(ret)
            return ret
        except HTTPException:
            self._rollback_transaction(db)
            raise
        except Exception:
            self._rollback_transaction(db)
            raise

    def list_returns(self, db: Session, po_id: int, workspace_id: int) -> List[PurchaseOrderReturn]:
        self.manager.get_purchase_order(db, po_id, workspace_id)
        return purchase_order_return_manager.list_returns(db, po_id, workspace_id)

    def get_return(self, db: Session, po_id: int, return_id: int, workspace_id: int) -> PurchaseOrderReturn:
        self.manager.get_purchase_order(db, po_id, workspace_id)
        return purchase_order_return_manager.get_return(db, return_id, po_id, workspace_id)

    def list_active_orders_for_context(
        self,
        db: Session,
        *,
        workspace_id: int,
        machine_id: Optional[int] = None,
        factory_id: Optional[int] = None,
        project_component_id: Optional[int] = None,
    ) -> List[ActiveOrderRow]:
        """
        Active (non-terminal) purchase orders for a destination plus incomplete transfer orders
        touching the same logical location. Exactly one scope id must be provided.
        """
        scopes = sum(1 for x in (machine_id, factory_id, project_component_id) if x is not None)
        if scopes != 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Provide exactly one of machine_id, factory_id, project_component_id",
            )

        if machine_id is not None:
            if machine_dao.get_by_id_and_workspace(db, id=machine_id, workspace_id=workspace_id) is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Machine not found")
            dest_type, dest_id, loc_type, loc_id = "machine", machine_id, "machine", machine_id
        elif factory_id is not None:
            if factory_dao.get_by_id_and_workspace(db, id=factory_id, workspace_id=workspace_id) is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Factory not found")
            dest_type, dest_id, loc_type, loc_id = "storage", factory_id, "storage", factory_id
        else:
            assert project_component_id is not None
            if project_component_dao.get_by_id_and_workspace(
                db, id=project_component_id, workspace_id=workspace_id
            ) is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project component not found")
            dest_type, dest_id, loc_type, loc_id = "project", project_component_id, "project", project_component_id

        pos = purchase_order_dao.list_for_destination(
            db,
            workspace_id=workspace_id,
            destination_type=dest_type,
            destination_id=dest_id,
        )
        tos = transfer_order_dao.list_touching_location_incomplete(
            db,
            workspace_id=workspace_id,
            location_type=loc_type,
            location_id=loc_id,
        )

        wf_ids = {po.order_workflow_id for po in pos if po.order_workflow_id}
        terminal_by_wf: dict[int, int] = {}
        if wf_ids:
            wfs = (
                db.query(OrderWorkflow)
                .filter(
                    OrderWorkflow.workspace_id == workspace_id,
                    OrderWorkflow.id.in_(wf_ids),
                )
                .all()
            )
            for wf in wfs:
                seq = wf.status_sequence or []
                if isinstance(seq, list) and len(seq) > 0:
                    last = seq[-1]
                    if isinstance(last, int):
                        terminal_by_wf[wf.id] = last

        rows: List[ActiveOrderRow] = []

        for po in pos:
            if po.order_workflow_id:
                last_id = terminal_by_wf.get(po.order_workflow_id)
                if last_id is not None and po.current_status_id == last_id:
                    continue
            st = po.current_status
            rows.append(
                ActiveOrderRow(
                    order_kind="purchase",
                    id=po.id,
                    number=po.po_number,
                    summary=po.description,
                    current_status_id=po.current_status_id,
                    status_name=st.name if st else None,
                    created_at=po.created_at,
                    total_amount=po.total_amount,
                )
            )

        for to in tos:
            st = to.current_status
            rows.append(
                ActiveOrderRow(
                    order_kind="transfer",
                    id=to.id,
                    number=to.transfer_number,
                    summary=to.description,
                    current_status_id=to.current_status_id,
                    status_name=st.name if st else None,
                    created_at=to.created_at,
                    total_amount=None,
                )
            )

        # Work orders only ever target a machine or a project component directly (never
        # generic factory storage), so only surface them for those two scopes.
        if machine_id is not None or project_component_id is not None:
            in_flight = (WorkOrderStatusEnum.DRAFT.value, WorkOrderStatusEnum.IN_PROGRESS.value)
            wos = work_order_dao.get_by_workspace(
                db, workspace_id=workspace_id,
                machine_id=machine_id, skip=0, limit=1000,
            )
            for wo in wos:
                if project_component_id is not None and wo.project_component_id != project_component_id:
                    continue
                if wo.status not in in_flight:
                    continue
                rows.append(
                    ActiveOrderRow(
                        order_kind="work",
                        id=wo.id,
                        number=wo.work_order_number,
                        summary=wo.title,
                        current_status_id=None,
                        status_name=wo.status.replace('_', ' ').title(),
                        created_at=wo.created_at,
                        total_amount=wo.cost,
                    )
                )

        rows.sort(key=lambda r: r.created_at, reverse=True)
        return rows

    def delete_purchase_order(self, db: Session, po_id: int, workspace_id: int) -> None:
        try:
            existing = self.manager.get_purchase_order(db, po_id, workspace_id)
            reject_tour_sample_action(existing, "Sample order cannot be deleted.")
            self.manager.delete_purchase_order(db, po_id=po_id, workspace_id=workspace_id)
            self._commit_transaction(db)
        except Exception:
            self._rollback_transaction(db)
            raise

    # ─── Items ─────────────────────────────────────────────────
    def add_item(
        self, db: Session, po_id: int, item_in: PurchaseOrderItemCreate,
        workspace_id: int, user_id: Optional[int] = None
    ) -> PurchaseOrderItem:
        try:
            record = self.manager.add_item(
                db, po_id=po_id, data=item_in, workspace_id=workspace_id, user_id=user_id
            )
            po = self.manager.get_purchase_order(db, po_id, workspace_id)
            po.items_updated_at = utcnow()
            if user_id is not None:
                self._sync_draft_invoice_for_po(db, po, workspace_id, user_id)
            self._commit_transaction(db)
            db.refresh(record)
            return record
        except IntegrityError as exc:
            self._rollback_transaction(db)
            self._handle_item_integrity_error(exc)
        except HTTPException:
            self._rollback_transaction(db)
            raise
        except Exception:
            self._rollback_transaction(db)
            raise

    def update_item(
        self, db: Session, item_id: int, item_in: PurchaseOrderItemUpdate,
        workspace_id: int, user_id: Optional[int] = None
    ) -> PurchaseOrderItem:
        try:
            record = self.manager.update_item(
                db, item_id=item_id, data=item_in, workspace_id=workspace_id, user_id=user_id
            )
            if user_id is not None:
                po = self.manager.get_purchase_order(db, record.purchase_order_id, workspace_id)
                po.items_updated_at = utcnow()
                self._sync_draft_invoice_for_po(db, po, workspace_id, user_id)
            self._commit_transaction(db)
            db.refresh(record)
            return record
        except IntegrityError as exc:
            self._rollback_transaction(db)
            self._handle_item_integrity_error(exc)
        except HTTPException:
            self._rollback_transaction(db)
            raise
        except Exception:
            self._rollback_transaction(db)
            raise

    def remove_item(
        self, db: Session, item_id: int, workspace_id: int, user_id: Optional[int] = None
    ) -> PurchaseOrderItem:
        try:
            record = self.manager.remove_item(
                db, item_id=item_id, workspace_id=workspace_id, user_id=user_id
            )
            if user_id is not None:
                po = self.manager.get_purchase_order(db, record.purchase_order_id, workspace_id)
                po.items_updated_at = utcnow()
                self._sync_draft_invoice_for_po(db, po, workspace_id, user_id)
            self._commit_transaction(db)
            return record
        except IntegrityError as exc:
            self._rollback_transaction(db)
            self._handle_item_integrity_error(exc)
        except HTTPException:
            self._rollback_transaction(db)
            raise
        except Exception:
            self._rollback_transaction(db)
            raise

    def sync_items(
        self,
        db: Session,
        po_id: int,
        sync_in: PurchaseOrderItemSyncRequest,
        workspace_id: int,
        user_id: Optional[int] = None,
    ) -> PurchaseOrder:
        try:
            po = self.manager.sync_items(
                db, po_id=po_id, data=sync_in, workspace_id=workspace_id, user_id=user_id
            )
            self._commit_transaction(db)
            db.refresh(po)
        except IntegrityError as exc:
            self._rollback_transaction(db)
            self._handle_item_integrity_error(exc, phase='items')
        except HTTPException:
            self._rollback_transaction(db)
            raise
        except Exception:
            self._rollback_transaction(db)
            raise

        if user_id is not None and po.account_id is not None:
            try:
                po.items_updated_at = utcnow()
                self._sync_draft_invoice_for_po(db, po, workspace_id, user_id)
                self._commit_transaction(db)
                db.refresh(po)
            except IntegrityError as exc:
                self._rollback_transaction(db)
                self._handle_item_integrity_error(exc, phase='invoice')
            except HTTPException:
                self._rollback_transaction(db)
                raise
            except Exception:
                self._rollback_transaction(db)
                raise

        return po

    def get_items(self, db: Session, po_id: int, workspace_id: int) -> List[PurchaseOrderItem]:
        return self.manager.get_items(db, po_id, workspace_id)

    # ─── Events ────────────────────────────────────────────────
    def list_events(self, db: Session, po_id: int, workspace_id: int):
        return self.manager.list_events(db, po_id=po_id, workspace_id=workspace_id)

    # ─── Approvers ─────────────────────────────────────────────
    def list_approvers(self, db: Session, po_id: int, workspace_id: int):
        return self.manager.list_approvers(db, po_id=po_id, workspace_id=workspace_id)

    def approval_summary_for(self, db: Session, po_id: int, workspace_id: int):
        po = self.manager.get_purchase_order(db, po_id=po_id, workspace_id=workspace_id)
        return self.manager.approval_summary(db, po)

    def add_approver(self, db: Session, po_id: int, user_id: int, workspace_id: int, assigned_by: int):
        try:
            record = self.manager.add_approver(
                db, po_id=po_id, user_id=user_id, workspace_id=workspace_id, assigned_by=assigned_by
            )
            po = self.manager.get_purchase_order(db, po_id, workspace_id)
            handle_add_approver(
                db,
                workspace_id=workspace_id,
                entity_type='purchase_order',
                entity_id=po_id,
                actor_user_id=assigned_by,
                approver_user_id=user_id,
                approver_record_id=record.id,
                order=po,
            )
            self._commit_transaction(db)
            db.refresh(record)
            return record
        except Exception:
            self._rollback_transaction(db)
            raise

    def remove_approver(
        self, db: Session, po_id: int, user_id: int, workspace_id: int, performed_by: Optional[int] = None
    ) -> None:
        try:
            self.manager.remove_approver(
                db, po_id=po_id, user_id=user_id, workspace_id=workspace_id, performed_by=performed_by
            )
            self._commit_transaction(db)
        except Exception:
            self._rollback_transaction(db)
            raise

    def set_approval(self, db: Session, po_id: int, user_id: int, workspace_id: int, approved: bool):
        try:
            record = self.manager.set_approval(
                db, po_id=po_id, user_id=user_id, workspace_id=workspace_id, approved=approved
            )
            self._commit_transaction(db)
            db.refresh(record)
            return record
        except Exception:
            self._rollback_transaction(db)
            raise

    def void_purchase_order(
        self, db: Session, po_id: int, workspace_id: int, user_id: int, void_note: str
    ) -> PurchaseOrder:
        """Permanently void a PO and its linked invoice (bypasses receiving guard)."""
        try:
            po = self.manager.get_purchase_order(db, po_id, workspace_id)
            reject_tour_sample_action(po, "Sample order cannot be voided.")

            if po.voided:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail='Purchase order is already voided',
                )

            po_lines = self.manager.item_dao.get_by_order(
                db, purchase_order_id=po_id, workspace_id=workspace_id
            )
            reversed_count = reverse_po_receive_inventory(
                db, po, po_lines, workspace_id, user_id
            )
            if reversed_count > 0:
                self.manager.log_event(
                    db,
                    po_id,
                    workspace_id,
                    'inventory_reversed',
                    f'{reversed_count} inventory posting(s) reversed for void',
                    user_id,
                    metadata={'reversed_count': reversed_count},
                )

            if po.invoice_id is not None:
                invoice = account_invoice_dao.get_by_id_and_workspace(
                    db, id=po.invoice_id, workspace_id=workspace_id
                )
                if invoice:
                    if invoice.invoice_status == 'confirmed':
                        self.account_invoice_manager.void_invoice(
                            db, po.invoice_id, workspace_id, user_id,
                            f'Purchase order voided: {void_note}',
                        )
                    elif invoice.invoice_status == 'draft':
                        self.account_invoice_manager.delete_invoice(
                            db, po.invoice_id, workspace_id, user_id
                        )
                self.manager.reset_approvals(
                    db, po.id, workspace_id, user_id,
                    reason='Cleared approvals — PO voided',
                )
                self.manager.unlink_invoice_from_po(
                    db, po, user_id,
                    f'Invoice unlinked — PO #{po.po_number} voided',
                    event_type='invoice_voided',
                    extra_metadata={
                        'changes': [{
                            'field': 'void_note',
                            'label': 'Void reason',
                            'from_value': None,
                            'to_value': void_note,
                        }]
                    },
                )

            po.voided = True
            po.void_note = void_note
            po.voided_at = utcnow()
            po.voided_by = user_id
            db.flush()

            self.manager.log_event(
                db, po.id, workspace_id, 'po_voided',
                f'Purchase order #{po.po_number} voided. Reason: {void_note}',
                user_id,
                metadata={'void_note': void_note},
            )

            self._commit_transaction(db)
            db.refresh(po)
            return po
        except Exception:
            self._rollback_transaction(db)
            raise

    def create_invoice_for_purchase_order(
        self, db: Session, po_id: int, workspace_id: int, user_id: int
    ) -> PurchaseOrder:
        """Manually create or re-create a draft invoice for this PO (bypasses auto-draft guard)."""
        try:
            po = self.manager.get_purchase_order(db, po_id=po_id, workspace_id=workspace_id)
            reject_tour_sample_action(po, "Sample order cannot create an invoice.")
            self._sync_draft_invoice_for_po(db, po, workspace_id, user_id, force_create=True)
            db.refresh(po)
            if po.invoice_id is None:
                po = self.manager.get_purchase_order(
                    db, po_id=po_id, workspace_id=workspace_id
                )
            if po.account_id is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail='Assign a supplier before a draft invoice can be created',
                )
            if po.invoice_id is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail='Could not create draft invoice for this purchase order',
                )
            self._commit_transaction(db)
            db.refresh(po)
            return po
        except IntegrityError as exc:
            self._rollback_transaction(db)
            po = self.manager.get_purchase_order(
                db, po_id=po_id, workspace_id=workspace_id
            )
            if po.invoice_id is not None:
                return po
            self._handle_item_integrity_error(exc, phase='invoice')
        except HTTPException:
            self._rollback_transaction(db)
            raise
        except Exception:
            self._rollback_transaction(db)
            raise


purchase_order_service = PurchaseOrderService()
