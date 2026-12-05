"""Unified inventory ledger DAO

SECURITY: All queries MUST filter by workspace_id.

The unified inventory_ledger table holds transactions for ALL inventory types
(STORAGE, DAMAGED, WASTE, SCRAP). Methods that compute per-bucket state
(`calculate_balance`, `get_latest_entry`) require `inventory_type` because each
(factory_id, item_id, inventory_type) tuple is an independent balance bucket.
"""
from typing import List

from datetime import datetime
from decimal import Decimal
from sqlalchemy import desc, func
from sqlalchemy.orm import Session
from app.dao.base import BaseDAO
from app.models.enums import InventoryTypeEnum
from app.models.inventory_ledger import InventoryLedger
from app.schemas.inventory_ledger import InventoryLedgerCreate, InventoryLedgerUpdate


class InventoryLedgerDAO(BaseDAO[InventoryLedger, InventoryLedgerCreate, InventoryLedgerUpdate]):
    """DAO for unified InventoryLedger model (workspace-scoped)"""

    def get_by_workspace(
        self, db: Session, *, workspace_id: int,
        inventory_type: InventoryTypeEnum | None = None,
        factory_id: int | None = None,
        item_id: int | None = None,
        skip: int = 0, limit: int = 100
    ) -> list[InventoryLedger]:
        """Get ledger entries with optional filters, newest first."""
        query = db.query(InventoryLedger).filter(
            InventoryLedger.workspace_id == workspace_id,
        )
        if inventory_type:
            query = query.filter(InventoryLedger.inventory_type == inventory_type)
        if factory_id is not None:
            query = query.filter(InventoryLedger.factory_id == factory_id)
        if item_id is not None:
            query = query.filter(InventoryLedger.item_id == item_id)
        return query.order_by(desc(InventoryLedger.performed_at)).offset(skip).limit(limit).all()

    def get_by_id_and_workspace(
        self, db: Session, *, id: int, workspace_id: int
    ) -> InventoryLedger | None:
        """Get ledger entry by ID with workspace isolation."""
        return db.query(InventoryLedger).filter(
            InventoryLedger.id == id,
            InventoryLedger.workspace_id == workspace_id,
        ).first()

    def get_by_transaction_type(
        self, db: Session, *, transaction_type: str, workspace_id: int,
        inventory_type: InventoryTypeEnum | None = None,
        factory_id: int | None = None,
        item_id: int | None = None,
        skip: int = 0, limit: int = 100
    ) -> list[InventoryLedger]:
        """Get ledger entries by transaction type, with optional filters."""
        query = db.query(InventoryLedger).filter(
            InventoryLedger.workspace_id == workspace_id,
            InventoryLedger.transaction_type == transaction_type,
        )
        if inventory_type:
            query = query.filter(InventoryLedger.inventory_type == inventory_type)
        if factory_id is not None:
            query = query.filter(InventoryLedger.factory_id == factory_id)
        if item_id is not None:
            query = query.filter(InventoryLedger.item_id == item_id)
        return (
            query.order_by(desc(InventoryLedger.performed_at))
            .offset(skip)
            .limit(limit)
            .all()
        )

    def get_by_date_range(
        self, db: Session, *, workspace_id: int,
        start_date: datetime, end_date: datetime,
        inventory_type: InventoryTypeEnum | None = None,
        factory_id: int | None = None,
        item_id: int | None = None,
        skip: int = 0, limit: int = 100
    ) -> list[InventoryLedger]:
        """Get ledger entries within date range, with optional filters."""
        query = db.query(InventoryLedger).filter(
            InventoryLedger.workspace_id == workspace_id,
            InventoryLedger.performed_at >= start_date,
            InventoryLedger.performed_at <= end_date,
        )
        if inventory_type:
            query = query.filter(InventoryLedger.inventory_type == inventory_type)
        if factory_id is not None:
            query = query.filter(InventoryLedger.factory_id == factory_id)
        if item_id is not None:
            query = query.filter(InventoryLedger.item_id == item_id)
        return (
            query.order_by(desc(InventoryLedger.performed_at))
            .offset(skip)
            .limit(limit)
            .all()
        )

    def get_by_order(
        self, db: Session, *, order_id: int, workspace_id: int
    ) -> list[InventoryLedger]:
        """Get all ledger entries linked to a specific order."""
        return (
            db.query(InventoryLedger)
            .filter(
                InventoryLedger.workspace_id == workspace_id,
                InventoryLedger.order_id == order_id,
            )
            .order_by(InventoryLedger.performed_at)
            .all()
        )

    def get_by_performer(
        self, db: Session, *, performed_by: int, workspace_id: int,
        skip: int = 0, limit: int = 100
    ) -> list[InventoryLedger]:
        """Get ledger entries performed by a specific user."""
        return (
            db.query(InventoryLedger)
            .filter(
                InventoryLedger.workspace_id == workspace_id,
                InventoryLedger.performed_by == performed_by,
            )
            .order_by(desc(InventoryLedger.performed_at))
            .offset(skip)
            .limit(limit)
            .all()
        )

    def calculate_balance(
        self, db: Session, *, factory_id: int, item_id: int,
        inventory_type: InventoryTypeEnum, workspace_id: int
    ) -> tuple[Decimal, Decimal]:
        """Return (qty, total_value) for one (factory, item, inventory_type) bucket.

        Each inventory_type is an independent bucket and must be specified.
        The latest entry is the one with the greatest performed_at, ties broken by
        greatest id. The value is its qty_after x avg_price_after (0.00 when the
        average price is empty). Returns (0, 0.00) when no entries exist yet.
        """
        entry = (
            db.query(InventoryLedger)
            .filter(
                InventoryLedger.workspace_id == workspace_id,
                InventoryLedger.factory_id == factory_id,
                InventoryLedger.item_id == item_id,
                InventoryLedger.inventory_type == inventory_type,
            )
            # Rows written in one save share performed_at; the higher id is the later write.
            .order_by(desc(InventoryLedger.performed_at), desc(InventoryLedger.id))
            .first()
        )
        if entry:
            if entry.avg_price_after is None:
                return (entry.qty_after, Decimal('0.00'))
            return (entry.qty_after, entry.qty_after * entry.avg_price_after)
        return (Decimal("0"), Decimal("0.00"))

    def get_latest_entry(
        self, db: Session, *, factory_id: int, item_id: int,
        inventory_type: InventoryTypeEnum, workspace_id: int
    ) -> InventoryLedger | None:
        """Get the most recent ledger entry for one (factory, item, inventory_type) bucket.

        Most recent = greatest performed_at, ties broken by greatest id.
        """
        return (
            db.query(InventoryLedger)
            .filter(
                InventoryLedger.workspace_id == workspace_id,
                InventoryLedger.factory_id == factory_id,
                InventoryLedger.item_id == item_id,
                InventoryLedger.inventory_type == inventory_type,
            )
            # Rows written in one save share performed_at; the higher id is the later write.
            .order_by(desc(InventoryLedger.performed_at), desc(InventoryLedger.id))
            .first()
        )

    def list_for_source(
        self,
        db: Session,
        *,
        workspace_id: int,
        source_type: str,
        source_id: int,
    ) -> List[InventoryLedger]:
        return (
            db.query(InventoryLedger)
            .filter(
                InventoryLedger.workspace_id == workspace_id,
                InventoryLedger.source_type == source_type,
                InventoryLedger.source_id == source_id,
            )
            .order_by(InventoryLedger.id.asc())
            .all()
        )

    def exists_for_source(
        self,
        db: Session,
        *,
        workspace_id: int,
        source_type: str,
        source_id: int,
    ) -> bool:
        """True if a ledger row already exists for this source (idempotency guard)."""
        return (
            db.query(InventoryLedger.id)
            .filter(
                InventoryLedger.workspace_id == workspace_id,
                InventoryLedger.source_type == source_type,
                InventoryLedger.source_id == source_id,
            )
            .first()
            is not None
        )

    def sum_total_cost_for_source(
        self,
        db: Session,
        *,
        workspace_id: int,
        source_type: str,
        source_id: int,
        transaction_type: str,
    ) -> Decimal:
        """Sum total_cost for ledger rows attributed to one source."""
        total = (
            db.query(func.coalesce(func.sum(InventoryLedger.total_cost), 0))
            .filter(
                InventoryLedger.workspace_id == workspace_id,
                InventoryLedger.source_type == source_type,
                InventoryLedger.source_id == source_id,
                InventoryLedger.transaction_type == transaction_type,
            )
            .scalar()
        )
        return Decimal(str(total or 0))


inventory_ledger_dao = InventoryLedgerDAO(InventoryLedger)
