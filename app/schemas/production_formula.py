"""Production Formula schemas"""
from typing import Optional

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ProductionFormulaBase(BaseModel):
    """Base production formula schema"""
    formula_code: str = Field(..., min_length=1, max_length=50)
    name: str = Field(..., min_length=1, max_length=200)
    description: str | None = None
    version: int = Field(default=1, ge=1)
    is_active: bool = True
    is_default: bool = False
    route_id: Optional[int] = None


class ProductionFormulaCreate(BaseModel):
    """Create a recipe. A private route is created per recipe (or copied from another recipe)."""
    formula_code: str = Field(..., min_length=1, max_length=50)
    name: str = Field(..., min_length=1, max_length=200)
    description: str | None = None
    version: int = Field(default=1, ge=1)
    is_active: bool = True
    is_default: bool = False
    factory_id: int | None = Field(
        None,
        description="Required for a blank recipe. Ignored when copy_from_formula_id is set.",
    )
    copy_from_formula_id: int | None = Field(
        None,
        description="Duplicate path, stages, and stage materials from this recipe.",
    )


class ProductionFormulaCopy(BaseModel):
    formula_code: str = Field(..., min_length=1, max_length=50)
    name: str = Field(..., min_length=1, max_length=200)
    factory_id: int
    description: str | None = None


class ProductionFormulaUpdate(BaseModel):
    """Production formula update schema"""
    name: str | None = Field(None, min_length=1, max_length=200)
    description: str | None = None
    is_active: bool | None = None
    is_default: bool | None = None


class ProductionFormulaInDB(ProductionFormulaBase):
    """Production formula schema as stored in database"""
    model_config = ConfigDict(from_attributes=True)

    id: int
    workspace_id: int
    created_by: int | None = None
    updated_by: int | None = None
    created_at: datetime
    updated_at: datetime


class ProductionFormulaResponse(ProductionFormulaInDB):
    """Production formula response schema"""
