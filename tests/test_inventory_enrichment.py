"""Inventory list responses include catalog tags and SKU."""

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.managers.inventory_manager import InventoryManager
from app.models.enums import InventoryTypeEnum


def _inventory_record(*, item_id: int = 10, inv_id: int = 1) -> SimpleNamespace:
    return SimpleNamespace(
        id=inv_id,
        workspace_id=1,
        item_id=item_id,
        item_name="Yarn",
        item_unit="kg",
        inventory_type=InventoryTypeEnum.STORAGE,
        factory_id=2,
        qty=Decimal("5"),
        avg_price=Decimal("12.5"),
        note=None,
        created_at="2025-01-01T00:00:00",
        created_by=1,
        updated_at=None,
        updated_by=None,
        is_active=True,
        is_deleted=False,
        deleted_at=None,
        deleted_by=None,
    )


def test_inventory_records_to_responses_includes_tags_and_sku() -> None:
    manager = InventoryManager()
    session = MagicMock()
    record = _inventory_record()
    tag = SimpleNamespace(
        id=3,
        name="Raw Material",
        tag_code="raw_material",
        color="#9067c6",
        icon=None,
        is_system_tag=True,
    )

    with patch.object(
        manager,
        "inventory_records_to_responses",
        wraps=manager.inventory_records_to_responses,
    ):
        with patch(
            "app.managers.inventory_manager.item_manager.get_tags_for_items",
            return_value={10: [tag]},
        ):
            session.query.return_value.filter.return_value.all.return_value = [(10, "SKU-001")]

            responses = manager.inventory_records_to_responses(
                session, workspace_id=1, records=[record]
            )

    assert len(responses) == 1
    assert responses[0].item_sku == "SKU-001"
    assert len(responses[0].item_tags) == 1
    assert responses[0].item_tags[0].tag_code == "raw_material"
