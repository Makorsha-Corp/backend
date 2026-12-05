"""Production Formula DAO operations"""

from sqlalchemy.orm import Session

from app.dao.base import BaseDAO
from app.models.production_formula import ProductionFormula
from app.schemas.production_formula import (
    ProductionFormulaCreate,
    ProductionFormulaUpdate,
)


class ProductionFormulaDAO(BaseDAO[ProductionFormula, ProductionFormulaCreate, ProductionFormulaUpdate]):
    """
    DAO operations for ProductionFormula model.
    All methods enforce workspace isolation for security.
    """

    # Create schema fields the recipe row does not store.
    _API_ONLY_FIELDS = frozenset({"factory_id", "copy_from_formula_id"})

    def create(self, db: Session, *, obj_in: ProductionFormulaCreate | dict):
        if isinstance(obj_in, dict):
            data = obj_in
        else:
            data = obj_in.model_dump(by_alias=True)
        data = {key: value for key, value in data.items() if key not in self._API_ONLY_FIELDS}
        return super().create(db, obj_in=data)

    def get_by_workspace(
        self, db: Session, *, workspace_id: int, skip: int = 0, limit: int = 100
    ) -> list[ProductionFormula]:
        """
        Get all production formulas for a workspace (SECURITY-CRITICAL)

        Args:
            db: Database session
            workspace_id: Workspace ID to filter by
            skip: Number of records to skip
            limit: Maximum number of records to return

        Returns:
            List of production formulas
        """
        return (
            db.query(ProductionFormula)
            .filter(ProductionFormula.workspace_id == workspace_id)
            .offset(skip)
            .limit(limit)
            .all()
        )

    def get_by_formula_code(
        self, db: Session, *, formula_code: str, workspace_id: int
    ) -> ProductionFormula | None:
        """
        Get production formula by formula code (SECURITY-CRITICAL)

        Args:
            db: Database session
            formula_code: Formula code (e.g., "YARN-001")
            workspace_id: Workspace ID to filter by

        Returns:
            Production formula or None
        """
        return (
            db.query(ProductionFormula)
            .filter(
                ProductionFormula.workspace_id == workspace_id,
                ProductionFormula.formula_code == formula_code
            )
            .first()
        )

    def get_active_by_workspace(
        self, db: Session, *, workspace_id: int, skip: int = 0, limit: int = 100
    ) -> list[ProductionFormula]:
        """
        Get active production formulas for a workspace (SECURITY-CRITICAL)

        Args:
            db: Database session
            workspace_id: Workspace ID to filter by
            skip: Number of records to skip
            limit: Maximum number of records to return

        Returns:
            List of active production formulas
        """
        return (
            db.query(ProductionFormula)
            .filter(
                ProductionFormula.workspace_id == workspace_id,
                ProductionFormula.is_active == True
            )
            .offset(skip)
            .limit(limit)
            .all()
        )

    def get_default_formulas(
        self, db: Session, *, workspace_id: int
    ) -> list[ProductionFormula]:
        """
        Get all default formulas in a workspace (SECURITY-CRITICAL)

        Args:
            db: Database session
            workspace_id: Workspace ID to filter by

        Returns:
            List of default production formulas
        """
        return (
            db.query(ProductionFormula)
            .filter(
                ProductionFormula.workspace_id == workspace_id,
                ProductionFormula.is_default == True,
                ProductionFormula.is_active == True
            )
            .all()
        )

    def get_by_id_and_workspace(
        self, db: Session, *, id: int, workspace_id: int
    ) -> ProductionFormula | None:
        """
        Get production formula by ID with workspace validation (SECURITY-CRITICAL)

        Args:
            db: Database session
            id: Production formula ID
            workspace_id: Workspace ID to filter by

        Returns:
            Production formula or None
        """
        return (
            db.query(ProductionFormula)
            .filter(
                ProductionFormula.id == id,
                ProductionFormula.workspace_id == workspace_id
            )
            .first()
        )

production_formula_dao = ProductionFormulaDAO(ProductionFormula)
