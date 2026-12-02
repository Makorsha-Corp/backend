"""Work Order Service - transaction orchestration"""
from typing import List

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.dao.account_invoice import account_invoice_dao
from app.dao.work_order_assignee import work_order_assignee_dao
from app.dao.work_order_completer import work_order_completer_dao
from app.managers.account_invoice_manager import account_invoice_manager
from app.managers.work_order_manager import work_order_manager
from app.models.enums import (
    MachineEventTypeEnum,
    WorkOrderPriorityEnum,
    WorkOrderStatusEnum,
)
from app.models.profile import Profile
from app.models.work_order import WorkOrder
from app.models.work_order_approver import WorkOrderApprover
from app.models.work_order_event import WorkOrderEvent
from app.models.work_order_item import WorkOrderItem
from app.schemas.work_order_item import WorkOrderItemCreate, WorkOrderItemUpdate, WorkOrderItemResponse
from app.schemas.work_order_program import WorkOrderProgramCreate
from app.models.work_order_program import WorkOrderProgram
from app.schemas.account_invoice import AccountInvoiceCreate
from app.schemas.work_order import (
    ApprovalSummaryResponse,
    BulkDeleteFutureRecurrenceDraftsResponse,
    WorkOrderApproverResponse,
    WorkOrderApproversList,
    WorkOrderCreate,
    WorkOrderResponse,
    WorkOrderSheetBundle,
    WorkOrderSheetDailyCountsResponse,
    WorkOrderSheetEntryCreate,
    WorkOrderSheetListResponse,
    WorkOrderUpdate,
)
from app.schemas.work_order_item import (
    WorkOrderItemCreate,
    WorkOrderItemResponse,
    WorkOrderItemUpdate,
)
from app.schemas.work_order_template import WorkOrderFromTemplateCreate
from app.services.approval_notification_service import (
    handle_add_approver,
    notify_invoice_action,
    notify_section_confirm_needed,
)
from app.services.base_service import BaseService


@dataclass(frozen=True)
class _WorkOrderEnrichment:
    assignee_map: dict[int, list[int]]
    completer_map: dict[int, list[int]]
    profile_names: dict[int, str | None]


class WorkOrderService(BaseService):
    """Service for work order workflows. Handles commit/rollback."""

    def __init__(self):
        super().__init__()
        self.manager = work_order_manager
        self.account_invoice_manager = account_invoice_manager

    def _load_work_order_enrichment(
        self, db: Session, orders: list[WorkOrder],
    ) -> _WorkOrderEnrichment:
        if not orders:
            return _WorkOrderEnrichment({}, {}, {})

        wo_ids = [wo.id for wo in orders]
        assignee_map: dict[int, list[int]] = {wo_id: [] for wo_id in wo_ids}
        completer_map: dict[int, list[int]] = {wo_id: [] for wo_id in wo_ids}

        by_workspace: dict[int, list[int]] = {}
        for wo in orders:
            by_workspace.setdefault(wo.workspace_id, []).append(wo.id)

        for workspace_id, workspace_wo_ids in by_workspace.items():
            for wo_id, user_ids in work_order_assignee_dao.get_user_ids_by_orders(
                db, work_order_ids=workspace_wo_ids, workspace_id=workspace_id,
            ).items():
                assignee_map[wo_id] = user_ids
            for wo_id, user_ids in work_order_completer_dao.get_user_ids_by_orders(
                db, work_order_ids=workspace_wo_ids, workspace_id=workspace_id,
            ).items():
                completer_map[wo_id] = user_ids

        profile_ids: set[int] = set()
        for wo in orders:
            if wo.started_by is not None:
                profile_ids.add(wo.started_by)
            if wo.completed_by is not None and not wo.completed_by_names:
                profile_ids.add(wo.completed_by)

        profile_names: dict[int, str | None] = {}
        if profile_ids:
            rows = db.query(Profile).filter(Profile.id.in_(profile_ids)).all()
            profile_names = {p.id: p.name for p in rows}

        return _WorkOrderEnrichment(
            assignee_map=assignee_map,
            completer_map=completer_map,
            profile_names=profile_names,
        )

    def _to_work_order_response(
        self,
        db: Session,
        wo: WorkOrder,
        *,
        enrichment: _WorkOrderEnrichment | None = None,
    ) -> WorkOrderResponse:
        if enrichment is None:
            enrichment = self._load_work_order_enrichment(db, [wo])

        base = WorkOrderResponse.model_validate(wo)
        updates: dict = {
            'assignee_user_ids': enrichment.assignee_map.get(wo.id, []),
            'completer_user_ids': enrichment.completer_map.get(wo.id, []),
        }
        if wo.started_by is not None:
            updates['started_by_name'] = enrichment.profile_names.get(wo.started_by)
        if wo.completed_by_names:
            updates['completed_by_name'] = wo.completed_by_names
        elif wo.completed_by is not None:
            updates['completed_by_name'] = enrichment.profile_names.get(wo.completed_by)
        return base.model_copy(update=updates)

    def _to_work_order_responses(
        self, db: Session, orders: list[WorkOrder],
    ) -> list[WorkOrderResponse]:
        if not orders:
            return []
        enrichment = self._load_work_order_enrichment(db, orders)
        return [
            self._to_work_order_response(db, wo, enrichment=enrichment)
            for wo in orders
        ]

    def create_work_order(
        self, db: Session, wo_in: WorkOrderCreate,
        workspace_id: int, user_id: int
    ) -> WorkOrder:
        try:
            record = self.manager.create_work_order(db, data=wo_in, workspace_id=workspace_id, user_id=user_id)
            self._commit_transaction(db)
            db.refresh(record)
            return record
        except Exception:
            self._rollback_transaction(db)
            raise

    def create_work_order_from_template(
        self, db: Session, template_id: int, overrides: WorkOrderFromTemplateCreate,
        workspace_id: int, user_id: int
    ) -> WorkOrder:
        try:
            record = self.manager.create_work_order_from_template(
                db, template_id=template_id, workspace_id=workspace_id, user_id=user_id, overrides=overrides,
            )
            self._commit_transaction(db)
            db.refresh(record)
            return record
        except Exception:
            self._rollback_transaction(db)
            raise

    def update_work_order(
        self, db: Session, wo_id: int, wo_in: WorkOrderUpdate,
        workspace_id: int, user_id: int
    ) -> WorkOrder:
        try:
            record = self.manager.update_work_order(db, wo_id=wo_id, data=wo_in, workspace_id=workspace_id, user_id=user_id)
            if bool(getattr(record, '_approvals_reset', False)):
                notify_section_confirm_needed(
                    db, workspace_id=workspace_id, entity_type='work_order', entity_id=wo_id,
                    actor_user_id=user_id, order=record,
                    reason='Approvals were reset — order details changed; re-approve when ready',
                )
            self._commit_transaction(db)
            db.refresh(record)
            return record
        except Exception:
            self._rollback_transaction(db)
            raise

    def get_work_order(self, db: Session, wo_id: int, workspace_id: int) -> WorkOrder:
        return self.manager.get_work_order(db, wo_id, workspace_id)

    def list_work_orders(
        self, db: Session, workspace_id: int,
        work_order_type_id: int | None = None,
        wo_status: WorkOrderStatusEnum | None = None,
        priority: WorkOrderPriorityEnum | None = None,
        factory_id: int | None = None,
        machine_id: int | None = None,
        work_order_template_id: int | None = None,
        planned_date_from: date | None = None,
        planned_date_to: date | None = None,
        skip: int = 0, limit: int = 100
    ) -> list[WorkOrder]:
        return self.manager.list_work_orders(
            db, workspace_id=workspace_id,
            work_order_type_id=work_order_type_id, wo_status=wo_status, priority=priority,
            factory_id=factory_id, machine_id=machine_id,
            work_order_template_id=work_order_template_id,
            planned_date_from=planned_date_from, planned_date_to=planned_date_to,
            skip=skip, limit=limit
        )

    def bulk_delete_future_recurrence_drafts(
        self,
        db: Session,
        *,
        workspace_id: int,
        user_id: int,
        work_order_template_id: int,
        machine_id: int,
        after_date: date | None = None,
    ) -> BulkDeleteFutureRecurrenceDraftsResponse:
        try:
            deleted_ids = self.manager.bulk_delete_future_recurrence_drafts(
                db,
                workspace_id=workspace_id,
                user_id=user_id,
                work_order_template_id=work_order_template_id,
                machine_id=machine_id,
                after_date=after_date,
            )
            self._commit_transaction(db)
            return BulkDeleteFutureRecurrenceDraftsResponse(
                deleted_count=len(deleted_ids),
                deleted_ids=deleted_ids,
            )
        except Exception:
            self._rollback_transaction(db)
            raise

    def sheet_entry(
        self, db: Session, data: WorkOrderSheetEntryCreate,
        workspace_id: int, user_id: int,
    ) -> WorkOrder:
        try:
            record = self.manager.sheet_entry(db, data=data, workspace_id=workspace_id, user_id=user_id)
            self._commit_transaction(db)
            db.refresh(record)
            return record
        except Exception:
            self._rollback_transaction(db)
            raise

    def create_work_order_program(
        self,
        db: Session,
        *,
        data: WorkOrderProgramCreate,
        workspace_id: int,
        user_id: int,
    ) -> WorkOrderProgram:
        try:
            program = self.manager.create_work_order_program(
                db, data=data, workspace_id=workspace_id, user_id=user_id
            )
            self._commit_transaction(db)
            db.refresh(program)
            return program
        except Exception:
            self._rollback_transaction(db)
            raise

    def stop_work_order_program(
        self,
        db: Session,
        *,
        program_id: int,
        workspace_id: int,
        user_id: int,
    ) -> WorkOrderProgram:
        try:
            program = self.manager.stop_work_order_program(
                db, program_id, workspace_id, user_id
            )
            self._commit_transaction(db)
            db.refresh(program)
            return program
        except Exception:
            self._rollback_transaction(db)
            raise

    def get_work_order_programs(
        self, db: Session, *, workspace_id: int, factory_id: int
    ) -> List[WorkOrderProgram]:
        return self.manager.get_work_order_programs(
            db, workspace_id=workspace_id, factory_id=factory_id
        )

    def program_work_order_counts(
        self, db: Session, *, program_ids: List[int], workspace_id: int
    ) -> dict[int, int]:
        return self.manager.count_work_orders_for_programs(
            db, program_ids=program_ids, workspace_id=workspace_id
        )

    def program_work_orders(
        self, db: Session, *, program_ids: List[int], workspace_id: int
    ) -> List[WorkOrder]:
        return self.manager.work_orders_for_programs(
            db, program_ids=program_ids, workspace_id=workspace_id
        )

    def list_sheet_bundles(
        self, db: Session, workspace_id: int,
        factory_id: int | None = None,
        machine_id: int | None = None,
        planned_date_from: date | None = None,
        planned_date_to: date | None = None,
        status: WorkOrderStatusEnum | None = None,
        status_scope: str | None = None,
        work_order_type_id: int | None = None,
        priority: WorkOrderPriorityEnum | None = None,
        exclude_completed: bool = False,
        search: str | None = None,
        skip: int = 0,
        limit: int = 50,
    ) -> WorkOrderSheetListResponse:
        total = self.manager.count_sheet_orders(
            db,
            workspace_id=workspace_id,
            factory_id=factory_id,
            machine_id=machine_id,
            planned_date_from=planned_date_from,
            planned_date_to=planned_date_to,
            status=status,
            status_scope=status_scope,
            work_order_type_id=work_order_type_id,
            priority=priority,
            exclude_completed=exclude_completed,
            search=search,
        )
        orders = self.manager.list_sheet_orders(
            db, workspace_id=workspace_id,
            factory_id=factory_id, machine_id=machine_id,
            planned_date_from=planned_date_from, planned_date_to=planned_date_to,
            status=status,
            status_scope=status_scope,
            work_order_type_id=work_order_type_id,
            priority=priority,
            exclude_completed=exclude_completed,
            search=search,
            skip=skip, limit=limit,
        )
        enriched_orders = {
            response.id: response
            for response in self._to_work_order_responses(db, orders)
        }
        bundles: list[WorkOrderSheetBundle] = []
        for wo in orders:
            items = self.manager.get_items(db, wo.id, workspace_id)
            approver_rows = self.manager.list_approvers(db, wo.id, workspace_id)
            approved_count, required, met = self.manager.approval_summary(db, wo)
            bundles.append(WorkOrderSheetBundle(
                order=enriched_orders[wo.id],
                items=[WorkOrderItemResponse.model_validate(i) for i in items],
                approvers=WorkOrderApproversList(
                    approvers=[
                        WorkOrderApproverResponse(
                            id=a.id,
                            workspace_id=a.workspace_id,
                            work_order_id=a.work_order_id,
                            user_id=a.user_id,
                            user_name=profile.name if profile else None,
                            user_email=profile.email if profile else None,
                            user_position=position,
                            assigned_by=a.assigned_by,
                            assigned_at=a.assigned_at,
                            approver_slot=getattr(a, 'approver_slot', None),
                            approved=a.approved,
                            approved_at=a.approved_at,
                        )
                        for a, profile, position in approver_rows
                    ],
                    summary=ApprovalSummaryResponse(approved_count=approved_count, required=required, met=met),
                ),
            ))
        return WorkOrderSheetListResponse(
            items=bundles,
            total=total,
            skip=skip,
            limit=limit,
            has_more=skip + len(bundles) < total,
        )

    def sheet_daily_counts(
        self,
        db: Session,
        workspace_id: int,
        factory_id: int | None = None,
        machine_id: int | None = None,
        planned_date_from: date | None = None,
        planned_date_to: date | None = None,
        status: WorkOrderStatusEnum | None = None,
        work_order_type_id: int | None = None,
        priority: WorkOrderPriorityEnum | None = None,
    ) -> WorkOrderSheetDailyCountsResponse:
        counts = self.manager.sheet_daily_counts(
            db,
            workspace_id=workspace_id,
            factory_id=factory_id,
            machine_id=machine_id,
            planned_date_from=planned_date_from,
            planned_date_to=planned_date_to,
            status=status,
            work_order_type_id=work_order_type_id,
            priority=priority,
        )
        return WorkOrderSheetDailyCountsResponse(counts=counts)

    def delete_work_order(self, db: Session, wo_id: int, workspace_id: int, user_id: int) -> WorkOrder:
        try:
            record = self.manager.delete_work_order(db, wo_id=wo_id, workspace_id=workspace_id, user_id=user_id)
            self._commit_transaction(db)
            db.refresh(record)
            return record
        except Exception:
            self._rollback_transaction(db)
            raise

    # ─── Lifecycle ───────────────────────────────────────────────
    def start_work_order(self, db: Session, wo_id: int, workspace_id: int, user_id: int) -> WorkOrder:
        try:
            record = self.manager.start_work_order(db, wo_id=wo_id, workspace_id=workspace_id, user_id=user_id)
            self._commit_transaction(db)
            db.refresh(record)
            return record
        except Exception:
            self._rollback_transaction(db)
            raise

    def complete_work_order(
        self, db: Session, wo_id: int, workspace_id: int, user_id: int,
        completion_notes: str | None = None,
        machine_status: str | None = None,
        completed_by: int | None = None,
        completed_by_names: str | None = None,
        completed_by_user_ids: list[int] | None = None,
    ) -> WorkOrder:
        try:
            wo = self.manager.get_work_order(db, wo_id, workspace_id)
            if wo.status == WorkOrderStatusEnum.COMPLETED.value:
                return wo
            if wo.status != WorkOrderStatusEnum.IN_PROGRESS.value:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='Work order must be in progress before it can be completed')

            if wo.account_id is not None:
                if not wo.invoice_id:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail='No invoice linked — create an invoice for this external work before completing',
                    )
                invoice = account_invoice_dao.get_by_id_and_workspace(db, id=wo.invoice_id, workspace_id=workspace_id)
                if not invoice:
                    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='Linked invoice not found')
                if invoice.invoice_status == 'voided':
                    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='Linked invoice was voided — cannot complete this order')
                if invoice.invoice_status == 'draft':
                    invoice = self.account_invoice_manager.confirm_invoice(
                        session=db, invoice_id=invoice.id, workspace_id=workspace_id, user_id=user_id,
                    )
                    notify_invoice_action(
                        db, workspace_id=workspace_id, entity_type='work_order', entity_id=wo_id,
                        actor_user_id=user_id, invoice_id=invoice.id, action='confirmed', order=wo,
                    )

            record = self.manager.finalize_completion(
                db, wo, user_id,
                completion_notes=completion_notes,
                machine_status=MachineEventTypeEnum(machine_status) if machine_status else None,
                completed_by_user_id=completed_by,
                completed_by_names=completed_by_names,
                completed_by_user_ids=completed_by_user_ids,
            )
            self._commit_transaction(db)
            db.refresh(record)
            return record
        except Exception:
            self._rollback_transaction(db)
            raise

    def complete_work_order_as_planned(
        self, db: Session, wo_id: int, workspace_id: int, user_id: int,
        completion_notes: str | None = None,
        machine_status: str | None = None,
        completed_by: int | None = None,
        completed_by_names: str | None = None,
        completed_by_user_ids: list[int] | None = None,
    ) -> WorkOrder:
        try:
            wo = self.manager.get_work_order(db, wo_id, workspace_id)
            if wo.status == WorkOrderStatusEnum.COMPLETED.value:
                return wo

            if wo.account_id is not None:
                if not wo.invoice_id:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail='No invoice linked — create an invoice for this external work before completing',
                    )
                invoice = account_invoice_dao.get_by_id_and_workspace(db, id=wo.invoice_id, workspace_id=workspace_id)
                if not invoice:
                    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='Linked invoice not found')
                if invoice.invoice_status == 'voided':
                    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='Linked invoice was voided — cannot complete this order')
                if invoice.invoice_status == 'draft':
                    invoice = self.account_invoice_manager.confirm_invoice(
                        session=db, invoice_id=invoice.id, workspace_id=workspace_id, user_id=user_id,
                    )
                    notify_invoice_action(
                        db, workspace_id=workspace_id, entity_type='work_order', entity_id=wo_id,
                        actor_user_id=user_id, invoice_id=invoice.id, action='confirmed', order=wo,
                    )

            record = self.manager.complete_as_planned(
                db, wo_id, workspace_id, user_id,
                completion_notes=completion_notes,
                machine_status=MachineEventTypeEnum(machine_status) if machine_status else None,
                completed_by_user_id=completed_by,
                completed_by_names=completed_by_names,
                completed_by_user_ids=completed_by_user_ids,
            )
            self._commit_transaction(db)
            db.refresh(record)
            return record
        except Exception:
            self._rollback_transaction(db)
            raise

    def void_work_order(self, db: Session, wo_id: int, workspace_id: int, user_id: int, void_note: str) -> WorkOrder:
        try:
            wo = self.manager.get_work_order(db, wo_id, workspace_id)
            if wo.invoice_id is not None:
                invoice = account_invoice_dao.get_by_id_and_workspace(db, id=wo.invoice_id, workspace_id=workspace_id)
                if invoice and invoice.invoice_status == 'draft':
                    self.account_invoice_manager.delete_invoice(db, wo.invoice_id, workspace_id, user_id)
                    old_invoice_id = wo.invoice_id
                    wo.invoice_id = None
                    db.flush()
                    self.manager.log_event(
                        db, wo.id, workspace_id, 'invoice_voided',
                        f'Invoice unlinked — work order {wo.work_order_number} voided', user_id,
                        metadata={'invoice_id': old_invoice_id},
                    )

            record = self.manager.void_work_order(db, wo_id=wo_id, workspace_id=workspace_id, user_id=user_id, void_note=void_note)
            self._commit_transaction(db)
            db.refresh(record)
            return record
        except Exception:
            self._rollback_transaction(db)
            raise

    # ─── Invoice ─────────────────────────────────────────────────
    def create_invoice_for_work_order(self, db: Session, wo_id: int, workspace_id: int, user_id: int) -> WorkOrder:
        try:
            wo = self.manager.get_work_order(db, wo_id, workspace_id)
            if wo.invoice_id is not None:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Invoice already exists for this work order")
            account_id = self.manager.resolve_invoice_account_id(wo)

            invoice_in = AccountInvoiceCreate(
                account_id=account_id,
                order_id=wo.id,
                order_type="work_order",
                invoice_type="payable",
                invoice_amount=Decimal("0.00"),
                invoice_number=None,
                vendor_invoice_number=None,
                invoice_date=date.today(),
                due_date=wo.end_date,
                description=f"Auto-created from work order {wo.work_order_number}",
                notes=wo.description,
                allow_payments=True,
                payment_locked_reason=None,
            )
            try:
                invoice = self.account_invoice_manager.create_invoice(
                    session=db, invoice_data=invoice_in, workspace_id=workspace_id, user_id=user_id,
                )
            except HTTPException as exc:
                if exc.status_code == status.HTTP_404_NOT_FOUND:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        detail="Cannot create invoice: selected account was not found in this workspace",
                    ) from exc
                raise

            wo.invoice_id = invoice.id
            db.flush()

            self.account_invoice_manager.sync_items_from_list(
                db, invoice,
                [{
                    "line_number": 1,
                    "description": wo.title,
                    "item_id": None,
                    "source_order_item_id": None,
                    "source_order_item_type": "wo_labor",
                    "quantity": Decimal(1),
                    "unit": None,
                    "unit_price": wo.cost or Decimal(0),
                    "line_subtotal": wo.cost or Decimal(0),
                }],
                user_id,
            )

            self.manager.log_event(
                db, wo.id, workspace_id, 'invoice_created',
                f'Invoice #{invoice.id} created from work order', user_id,
                metadata={'invoice_id': invoice.id},
            )
            notify_invoice_action(
                db, workspace_id=workspace_id, entity_type='work_order', entity_id=wo_id,
                actor_user_id=user_id, invoice_id=invoice.id, action='draft', order=wo,
            )
            self._commit_transaction(db)
            db.refresh(wo)
            return wo
        except Exception:
            self._rollback_transaction(db)
            raise

    # ─── Approvers ───────────────────────────────────────────────
    def list_approvers(
        self, db: Session, wo_id: int, workspace_id: int
    ) -> list[tuple[WorkOrderApprover, Profile | None, str | None]]:
        return self.manager.list_approvers(db, wo_id, workspace_id)

    def approval_summary_for(self, db: Session, wo_id: int, workspace_id: int) -> tuple[int, int, bool]:
        wo = self.manager.get_work_order(db, wo_id, workspace_id)
        return self.manager.approval_summary(db, wo)

    def add_approver(
        self, db: Session, wo_id: int, user_id: int, workspace_id: int, assigned_by: int,
        approver_slot: str | None = None,
    ) -> WorkOrderApprover:
        try:
            record = self.manager.add_approver(
                db, wo_id=wo_id, user_id=user_id, workspace_id=workspace_id,
                assigned_by=assigned_by, approver_slot=approver_slot,
            )
            wo = self.manager.get_work_order(db, wo_id, workspace_id)
            handle_add_approver(
                db, workspace_id=workspace_id, entity_type='work_order', entity_id=wo_id,
                actor_user_id=assigned_by, approver_user_id=user_id, approver_record_id=record.id, order=wo,
            )
            self._commit_transaction(db)
            db.refresh(record)
            return record
        except Exception:
            self._rollback_transaction(db)
            raise

    def remove_approver(self, db: Session, wo_id: int, user_id: int, workspace_id: int, performed_by: int) -> None:
        try:
            self.manager.remove_approver(db, wo_id=wo_id, user_id=user_id, workspace_id=workspace_id, performed_by=performed_by)
            self._commit_transaction(db)
        except Exception:
            self._rollback_transaction(db)
            raise

    def approve_as_me(self, db: Session, wo_id: int, user_id: int, workspace_id: int) -> WorkOrderApprover:
        try:
            record = self.manager.set_approval(db, wo_id=wo_id, user_id=user_id, workspace_id=workspace_id, approved=True)
            self._commit_transaction(db)
            db.refresh(record)
            return record
        except Exception:
            self._rollback_transaction(db)
            raise

    def unapprove_as_me(self, db: Session, wo_id: int, user_id: int, workspace_id: int) -> WorkOrderApprover:
        try:
            record = self.manager.set_approval(db, wo_id=wo_id, user_id=user_id, workspace_id=workspace_id, approved=False)
            self._commit_transaction(db)
            db.refresh(record)
            return record
        except Exception:
            self._rollback_transaction(db)
            raise

    # ─── Events ──────────────────────────────────────────────────
    def list_events(self, db: Session, wo_id: int, workspace_id: int) -> list[tuple[WorkOrderEvent, Profile | None]]:
        return self.manager.list_events(db, wo_id, workspace_id)

    # ─── Work Order Items ───────────────────────────────────────
    def add_item(self, db: Session, item_in: WorkOrderItemCreate, workspace_id: int, user_id: int) -> WorkOrderItem:
        try:
            record = self.manager.add_item(db, data=item_in, workspace_id=workspace_id, user_id=user_id)
            self._commit_transaction(db)
            db.refresh(record)
            return record
        except Exception:
            self._rollback_transaction(db)
            raise

    def update_item(self, db: Session, item_id: int, item_in: WorkOrderItemUpdate, workspace_id: int, user_id: int) -> WorkOrderItem:
        try:
            record = self.manager.update_item(db, item_id=item_id, data=item_in, workspace_id=workspace_id, user_id=user_id)
            self._commit_transaction(db)
            db.refresh(record)
            return record
        except Exception:
            self._rollback_transaction(db)
            raise

    def remove_item(self, db: Session, item_id: int, workspace_id: int, user_id: int) -> WorkOrderItem:
        try:
            record = self.manager.remove_item(db, item_id=item_id, workspace_id=workspace_id, user_id=user_id)
            self._commit_transaction(db)
            return record
        except Exception:
            self._rollback_transaction(db)
            raise

    def get_items(self, db: Session, wo_id: int, workspace_id: int) -> list[WorkOrderItem]:
        return self.manager.get_items(db, wo_id, workspace_id)


work_order_service = WorkOrderService()
