"""Work Order Template Manager - business logic for reusable work order presets"""
from typing import List

from datetime import date

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.dao.work_order_template import (
    work_order_template_approver_dao,
    work_order_template_dao,
    work_order_template_item_dao,
)
from app.dao.work_order_type import work_order_type_dao
from app.dao.workspace_member import workspace_member_dao
from app.managers.base_manager import BaseManager
from app.models.work_order_template import WorkOrderTemplate
from app.models.work_order_template_approver import WorkOrderTemplateApprover
from app.models.work_order_template_item import WorkOrderTemplateItem
from app.schemas.work_order_template import (
    WorkOrderTemplateCreate,
    WorkOrderTemplateItemCreate,
    WorkOrderTemplateItemUpdate,
    WorkOrderTemplateUpdate,
)


class WorkOrderTemplateManager(BaseManager[WorkOrderTemplate]):
    """Manager for work order template business logic."""

    def __init__(self):
        super().__init__(WorkOrderTemplate)
        self.tpl_dao = work_order_template_dao
        self.item_dao = work_order_template_item_dao
        self.approver_dao = work_order_template_approver_dao

    def _replace_approvers(
        self, session: Session, tpl_id: int, workspace_id: int, approver_user_ids: list[int]
    ) -> None:
        self.approver_dao.delete_all_for_template(session, work_order_template_id=tpl_id, workspace_id=workspace_id)
        session.flush()
        for user_id in dict.fromkeys(approver_user_ids):  # de-dupe, keep order
            member = workspace_member_dao.get_by_workspace_and_user(session, workspace_id=workspace_id, user_id=user_id)
            if not member or member.status != 'active':
                continue
            obj = WorkOrderTemplateApprover(workspace_id=workspace_id, work_order_template_id=tpl_id, user_id=user_id)
            session.add(obj)
        session.flush()

    def create_template(
        self, session: Session, data: WorkOrderTemplateCreate,
        workspace_id: int, user_id: int
    ) -> WorkOrderTemplate:
        wo_type = work_order_type_dao.get_by_id_and_workspace(
            session, id=data.work_order_type_id, workspace_id=workspace_id
        )
        if not wo_type:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Work order type with ID {data.work_order_type_id} not found")

        items_data = data.items or []
        approver_ids = data.approver_user_ids or []
        tpl_dict = data.model_dump(exclude={'items', 'approver_user_ids'})
        tpl_dict['workspace_id'] = workspace_id
        tpl_dict['created_by'] = user_id

        tpl = self.tpl_dao.create(session, obj_in=tpl_dict)

        for item_data in items_data:
            item_dict = item_data.model_dump()
            item_dict['workspace_id'] = workspace_id
            item_dict['work_order_template_id'] = tpl.id
            self.item_dao.create(session, obj_in=item_dict)

        if approver_ids:
            self._replace_approvers(session, tpl.id, workspace_id, approver_ids)

        return tpl

    def update_template(
        self, session: Session, tpl_id: int, data: WorkOrderTemplateUpdate,
        workspace_id: int, user_id: int
    ) -> WorkOrderTemplate:
        record = self.tpl_dao.get_by_id_and_workspace(session, id=tpl_id, workspace_id=workspace_id)
        if not record:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Work order template with ID {tpl_id} not found")

        if data.work_order_type_id is not None:
            wo_type = work_order_type_dao.get_by_id_and_workspace(
                session, id=data.work_order_type_id, workspace_id=workspace_id
            )
            if not wo_type:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Work order type with ID {data.work_order_type_id} not found")

        update_dict = data.model_dump(exclude_unset=True, exclude_none=True, exclude={'approver_user_ids'})
        for key in ('shift_id', 'planned_start_time', 'expected_duration_minutes'):
            if key in data.model_fields_set:
                update_dict[key] = getattr(data, key)
        update_dict['updated_by'] = user_id
        result = self.tpl_dao.update(session, db_obj=record, obj_in=update_dict)

        if 'approver_user_ids' in data.model_fields_set:
            self._replace_approvers(session, tpl_id, workspace_id, data.approver_user_ids or [])

        return result

    def get_template(self, session: Session, tpl_id: int, workspace_id: int) -> WorkOrderTemplate:
        record = self.tpl_dao.get_by_id_and_workspace(session, id=tpl_id, workspace_id=workspace_id)
        if not record:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Work order template with ID {tpl_id} not found")
        return record

    def list_templates(
        self, session: Session, workspace_id: int,
        is_active: bool | None = None,
        work_order_type_id: int | None = None,
        skip: int = 0, limit: int = 100
    ) -> list[WorkOrderTemplate]:
        return self.tpl_dao.get_by_workspace(
            session, workspace_id=workspace_id,
            is_active=is_active, work_order_type_id=work_order_type_id,
            skip=skip, limit=limit
        )

    def delete_template(self, session: Session, tpl_id: int, workspace_id: int, user_id: int) -> None:
        record = self.tpl_dao.get_by_id_and_workspace(session, id=tpl_id, workspace_id=workspace_id)
        if not record:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Work order template with ID {tpl_id} not found")
        if not record.is_active:
            return  # Already deactivated — idempotent
        self.tpl_dao.update(session, db_obj=record, obj_in={'is_active': False, 'updated_by': user_id})

    def restore_template(self, session: Session, tpl_id: int, workspace_id: int, user_id: int) -> WorkOrderTemplate:
        record = self.tpl_dao.get_by_id_and_workspace(session, id=tpl_id, workspace_id=workspace_id)
        if not record:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Work order template with ID {tpl_id} not found")
        return self.tpl_dao.update(session, db_obj=record, obj_in={'is_active': True, 'updated_by': user_id})

    # ─── Template Items ────────────────────────────────────────
    def add_item(
        self, session: Session, tpl_id: int, data: WorkOrderTemplateItemCreate, workspace_id: int
    ) -> WorkOrderTemplateItem:
        tpl = self.tpl_dao.get_by_id_and_workspace(session, id=tpl_id, workspace_id=workspace_id)
        if not tpl:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Work order template not found")
        if data.action_type == 'REPLACE' and data.replaced_item_id is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='Select the item being replaced')

        item_dict = data.model_dump()
        item_dict['workspace_id'] = workspace_id
        item_dict['work_order_template_id'] = tpl_id
        return self.item_dao.create(session, obj_in=item_dict)

    def update_item(
        self, session: Session, item_id: int, data: WorkOrderTemplateItemUpdate, workspace_id: int
    ) -> WorkOrderTemplateItem:
        record = self.item_dao.get_by_id_and_workspace(session, id=item_id, workspace_id=workspace_id)
        if not record:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Template item not found")
        update_dict = data.model_dump(exclude_unset=True, exclude_none=True)
        return self.item_dao.update(session, db_obj=record, obj_in=update_dict)

    def remove_item(self, session: Session, item_id: int, workspace_id: int) -> WorkOrderTemplateItem:
        record = self.item_dao.get_by_id_and_workspace(session, id=item_id, workspace_id=workspace_id)
        if not record:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Template item not found")
        session.delete(record)
        session.flush()
        return record

    def get_items(self, session: Session, tpl_id: int, workspace_id: int) -> list[WorkOrderTemplateItem]:
        return self.item_dao.get_by_template(session, work_order_template_id=tpl_id, workspace_id=workspace_id)

    def get_approvers(self, session: Session, tpl_id: int, workspace_id: int) -> list[WorkOrderTemplateApprover]:
        return self.approver_dao.get_by_template(session, work_order_template_id=tpl_id, workspace_id=workspace_id)

    def generate_drafts_for_anchored_range(
        self,
        session: Session,
        *,
        template: WorkOrderTemplate,
        machine_id: int,
        workspace_id: int,
        user_id: int,
    ) -> List:
        """Create draft WOs for every remaining date in an anchored recurring range."""
        from app.managers.work_order_manager import work_order_manager
        from app.schemas.work_order_template import WorkOrderFromTemplateCreate
        from app.utils.work_order_recurrence import advance_next_generation_date

        if (
            template is None
            or not template.is_recurring
            or template.recurrence_end_date is None
        ):
            return []

        created: list = []
        while (
            template.next_generation_date is not None
            and template.next_generation_date <= template.recurrence_end_date
        ):
            planned = template.next_generation_date
            existing = work_order_manager.wo_dao.get_by_machine_date_type(
                session,
                workspace_id=workspace_id,
                machine_id=machine_id,
                planned_date=planned,
                work_order_type_id=template.work_order_type_id,
            )
            if not existing:
                wo = work_order_manager.create_work_order_from_template(
                    session,
                    template_id=template.id,
                    workspace_id=workspace_id,
                    user_id=user_id,
                    overrides=WorkOrderFromTemplateCreate(
                        machine_id=machine_id,
                        planned_date=planned,
                    ),
                )
                created.append(wo)

            template.next_generation_date = advance_next_generation_date(
                from_date=planned,
                recurrence_type=template.recurrence_type,
                recurrence_day=template.recurrence_day,
            )

        session.flush()
        return created

    def _template_window_overlaps_open_order(
        self,
        session: Session,
        *,
        template: WorkOrderTemplate,
        workspace_id: int,
        machine_id: int,
        target_date: date,
    ) -> bool:
        from app.managers.work_order_manager import work_order_manager
        from app.models.enums import WorkOrderStatusEnum
        from app.models.work_order import WorkOrder
        from app.utils.work_order_window import (
            resolve_work_order_window,
            untimed_day_bounds,
            windows_intersect,
        )

        tz_name = work_order_manager._workspace_timezone_name(session, workspace_id)
        candidate = resolve_work_order_window(
            planned_date=target_date,
            planned_start_time=template.planned_start_time,
            expected_duration_minutes=template.expected_duration_minutes,
            tz_name=tz_name,
        )
        if candidate[0] is None or candidate[1] is None:
            candidate = untimed_day_bounds(target_date, tz_name)

        open_orders = (
            session.query(WorkOrder)
            .filter(
                WorkOrder.workspace_id == workspace_id,
                WorkOrder.is_deleted == False,
                WorkOrder.machine_id == machine_id,
                WorkOrder.planned_date == target_date,
                WorkOrder.work_order_type_id == template.work_order_type_id,
                WorkOrder.status.in_([
                    WorkOrderStatusEnum.DRAFT.value,
                    WorkOrderStatusEnum.RECURRING.value,
                    WorkOrderStatusEnum.IN_PROGRESS.value,
                ]),
            )
            .all()
        )
        for order in open_orders:
            if order.planned_start_at is not None and order.planned_end_at is not None:
                bounds = (order.planned_start_at, order.planned_end_at)
            elif order.planned_date is not None:
                bounds = untimed_day_bounds(order.planned_date, tz_name)
            else:
                continue
            if windows_intersect(candidate[0], candidate[1], bounds[0], bounds[1]):
                return True
        return False

    def generate_drafts(
        self,
        session: Session,
        workspace_id: int,
        user_id: int,
        target_date: date,
        factory_section_id: int | None = None,
        factory_id: int | None = None,
    ) -> list:
        """Create draft work orders from recurring/section templates for a target day."""
        from app.managers.work_order_manager import work_order_manager
        from app.models.work_order import WorkOrder
        from app.schemas.work_order_template import WorkOrderFromTemplateCreate
        from app.utils.work_order_generation import resolve_template_machine_ids
        from app.utils.work_order_recurrence import (
            advance_next_generation_date,
            should_advance_template,
        )

        recurring = self.tpl_dao.list_recurring_due(
            session, workspace_id=workspace_id, target_date=target_date,
            factory_section_id=factory_section_id, factory_id=factory_id,
        )
        section_templates: list[WorkOrderTemplate] = []
        if factory_section_id is not None:
            all_active = self.tpl_dao.get_by_workspace(
                session, workspace_id=workspace_id, is_active=True, skip=0, limit=1000,
            )
            section_templates = [
                t for t in all_active
                if t.default_factory_section_id == factory_section_id and t.id not in {r.id for r in recurring}
            ]

        seen_tpl_ids: set[int] = set()
        templates: list[WorkOrderTemplate] = []
        for tpl in recurring + section_templates:
            if tpl.id in seen_tpl_ids:
                continue
            seen_tpl_ids.add(tpl.id)
            templates.append(tpl)

        created: list[WorkOrder] = []
        for tpl in templates:
            if (
                tpl.is_recurring
                and tpl.recurrence_end_date is not None
                and target_date > tpl.recurrence_end_date
            ):
                continue

            machine_ids = resolve_template_machine_ids(
                session,
                template=tpl,
                workspace_id=workspace_id,
                factory_section_id=factory_section_id,
                factory_id=factory_id,
            )

            for mid in machine_ids:
                existing = work_order_manager.wo_dao.get_by_machine_date_type(
                    session,
                    workspace_id=workspace_id,
                    machine_id=mid,
                    planned_date=target_date,
                    work_order_type_id=tpl.work_order_type_id,
                )
                if existing:
                    continue
                wo = work_order_manager.create_work_order_from_template(
                    session,
                    template_id=tpl.id,
                    workspace_id=workspace_id,
                    user_id=user_id,
                    overrides=WorkOrderFromTemplateCreate(
                        machine_id=mid,
                        planned_date=target_date,
                    ),
                )
                created.append(wo)

            if should_advance_template(tpl, target_date):
                tpl.next_generation_date = advance_next_generation_date(
                    from_date=target_date,
                    recurrence_type=tpl.recurrence_type,
                    recurrence_day=tpl.recurrence_day,
                )
                session.flush()

        return created


work_order_template_manager = WorkOrderTemplateManager()
