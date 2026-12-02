"""Production formula stage schemas"""
from typing import Optional

from decimal import Decimal
from pydantic import BaseModel, ConfigDict, Field


class ProductionFormulaStageBase(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    stage_order: int = Field(..., ge=1)
    production_line_id: int | None = None
    machine_id: int | None = None
    expected_duration_minutes: int | None = Field(None, ge=0)
    expected_output_quantity: Decimal | None = Field(None, ge=0)
    expected_output_item_id: int | None = None
    notes: str | None = None
    is_used: bool = True


class RecipeRouteStepAdd(BaseModel):
    production_line_id: int
    name: str | None = None
    factory_id: int | None = Field(
        None,
        description="Required when this recipe has no private route yet (legacy rows).",
    )


class ProductionFormulaStageCreate(ProductionFormulaStageBase):
    formula_id: int


class ProductionFormulaStageUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=200)
    stage_order: int | None = Field(None, ge=1)
    production_line_id: int | None = None
    machine_id: int | None = None
    expected_duration_minutes: int | None = Field(None, ge=0)
    expected_output_quantity: Decimal | None = Field(None, ge=0)
    expected_output_item_id: int | None = None
    notes: str | None = None
    is_used: bool | None = None


class ProductionFormulaStageInDB(ProductionFormulaStageBase):
    model_config = ConfigDict(from_attributes=True)

    id: int
    workspace_id: int
    formula_id: int
    route_step_id: Optional[int] = None


class ProductionFormulaStageResponse(ProductionFormulaStageInDB):
    pass
