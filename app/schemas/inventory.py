"""Unified inventory schemas (STORAGE, DAMAGED, WASTE, SCRAP)"""
from typing import List

from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import InventoryTypeEnum


class InventoryItemTagSummary(BaseModel):
    """Catalog tag summary embedded on inventory list rows."""

    id: int
    name: str
    tag_code: str
    color: str | None = None
    icon: str | None = None
    is_system_tag: bool = False


class InventoryCreate(BaseModel):
    """Create inventory record"""
    item_id: int
    inventory_type: InventoryTypeEnum
    factory_id: int
    qty: Decimal = 0
    avg_price: Decimal | None = None
    note: str | None = None


class InventoryUpdate(BaseModel):
    """Update inventory record"""
    qty: Decimal | None = None
    avg_price: Decimal | None = None
    note: str | None = None


class InventoryResponse(BaseModel):
    """Inventory response"""
    id: int
    workspace_id: int
    item_id: int
    item_name: str | None = None
    item_unit: str | None = None
    item_sku: str | None = None
    item_tags: List[InventoryItemTagSummary] = Field(default_factory=list)
    inventory_type: InventoryTypeEnum
    factory_id: int
    qty: Decimal
    avg_price: Decimal | None = None
    note: str | None = None

    created_at: datetime
    created_by: int | None = None
    updated_at: datetime | None = None
    updated_by: int | None = None

    is_active: bool
    is_deleted: bool
    deleted_at: datetime | None = None
    deleted_by: int | None = None

    model_config = ConfigDict(from_attributes=True)


class InventoryListResponse(BaseModel):
    """Paginated inventory list for Storage and other list views."""
    items: list[InventoryResponse] = Field(default_factory=list)
    total: int = 0
    skip: int = 0
    limit: int = 0
    has_more: bool = False


class InventoryStatsByTypeRow(BaseModel):
    inventory_type: InventoryTypeEnum
    unique_item_count: int = 0
    total_qty: Decimal = 0


class InventoryStatsResponse(BaseModel):
    records: int = 0
    total_qty: Decimal = 0
    estimated_value: Decimal = Decimal("0")
    by_type: list[InventoryStatsByTypeRow] = Field(default_factory=list)
