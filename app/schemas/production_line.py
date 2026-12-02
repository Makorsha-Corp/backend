"""Production Line schemas"""

from pydantic import BaseModel, ConfigDict, Field
from typing import List, Optional


class ProductionLineMachineBrief(BaseModel):
    id: int
    name: str
    is_running: bool
    latest_status_type: str | None = None


class ProductionLineMachineStatusSummary(BaseModel):
    total: int = 0
    running: int = 0
    idle: int = 0


class ProductionLineBase(BaseModel):
    """Base production line schema"""
    factory_id: int
    machine_id: int | None = None
    name: str = Field(..., min_length=1, max_length=200)
    description: str | None = None
    is_active: bool = True


class ProductionLineCreate(ProductionLineBase):
    """Production line creation schema (workspace_id and created_by injected by service)"""
    machine_ids: list[int] | None = None


class ProductionLineUpdate(BaseModel):
    """Production line update schema"""
    machine_id: int | None = None
    machine_ids: list[int] | None = None
    name: str | None = Field(None, min_length=1, max_length=200)
    description: str | None = None
    is_active: bool | None = None


class ProductionLineInDB(ProductionLineBase):
    """Production line schema as stored in database"""
    model_config = ConfigDict(from_attributes=True)

    id: int
    workspace_id: int
    created_by: int | None = None
    updated_by: int | None = None


class ProductionLineResponse(ProductionLineInDB):
    """Production line response schema"""
    machine_ids: list[int] = Field(default_factory=list)
    machines: list[ProductionLineMachineBrief] = Field(default_factory=list)
    machine_status_summary: ProductionLineMachineStatusSummary = Field(
        default_factory=ProductionLineMachineStatusSummary
    )
