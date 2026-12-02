"""Production batch stage log schemas"""
from datetime import datetime
from decimal import Decimal
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field

VALID_STAGE_LOG_STATUSES = ("pending", "in_progress", "completed", "skipped")


class ProductionBatchStageLogBase(BaseModel):
    stage_name: str = Field(..., min_length=1, max_length=200)
    stage_order: int = Field(default=0, ge=0)
    production_line_id: int | None = None
    machine_id: int | None = None
    status: str = Field(default="pending", pattern=r"^(pending|in_progress|completed|skipped)$")
    planned_start_at: datetime | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    input_quantity: Decimal | None = Field(None, ge=0)
    output_quantity: Decimal | None = Field(None, ge=0)
    waste_quantity: Decimal | None = Field(None, ge=0)
    notes: str | None = None


class ProductionBatchStageLogCreate(ProductionBatchStageLogBase):
    batch_id: int
    formula_stage_id: int | None = None


class ProductionBatchStageLogUpdate(BaseModel):
    stage_name: str | None = Field(None, min_length=1, max_length=200)
    stage_order: int | None = Field(None, ge=0)
    production_line_id: int | None = None
    machine_id: int | None = None
    expected_duration_minutes: int | None = Field(None, ge=0)
    planned_start_at: datetime | None = None
    status: str | None = Field(None, pattern=r"^(pending|in_progress|completed|skipped)$")
    started_at: datetime | None = None
    completed_at: datetime | None = None
    input_quantity: Decimal | None = Field(None, ge=0)
    output_quantity: Decimal | None = Field(None, ge=0)
    waste_quantity: Decimal | None = Field(None, ge=0)
    notes: str | None = None


class ProductionBatchStageLogInDB(ProductionBatchStageLogBase):
    model_config = ConfigDict(from_attributes=True)

    id: int
    workspace_id: int
    batch_id: int
    formula_stage_id: int | None = None
    route_step_id: int | None = None
    expected_duration_minutes: int | None = None
    expected_output_quantity: Decimal | None = None
    rework_quantity: Decimal | None = None
    rework_of_log_id: int | None = None
    logged_by: int | None = None
    created_at: datetime
    updated_at: datetime


class ProductionBatchStageLogResponse(ProductionBatchStageLogInDB):
    actual_duration_minutes: Optional[int] = None
    yield_pct: Optional[float] = None
    time_efficiency_pct: Optional[float] = None
    throughput_per_hour: Optional[float] = None
    waste_pct: Optional[float] = None


class StageLogStartRequest(BaseModel):
    started_at: Optional[datetime] = None
    machine_id: Optional[int] = None


class StageLogFinishRequest(BaseModel):
    completed_at: Optional[datetime] = None
    input_quantity: Optional[Decimal] = Field(None, ge=0)
    output_quantity: Decimal = Field(..., ge=0)
    waste_quantity: Optional[Decimal] = Field(None, ge=0)
    rework_quantity: Optional[Decimal] = Field(None, ge=0)
    rework_to_log_id: Optional[int] = None
    notes: Optional[str] = None


class StageLogAsPlannedRequest(BaseModel):
    output_quantity: Decimal = Field(..., ge=0)
    input_quantity: Optional[Decimal] = Field(None, ge=0)
    waste_quantity: Optional[Decimal] = Field(None, ge=0)
    notes: Optional[str] = None


class StageLogScheduleMoveRequest(BaseModel):
    production_line_id: int
    planned_start_at: datetime
    machine_id: Optional[int] = None
