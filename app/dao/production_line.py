"""Production Line DAO operations"""

from sqlalchemy.orm import Session

from app.dao.base import BaseDAO
from app.models.production_line import ProductionLine
from app.schemas.production_line import ProductionLineCreate, ProductionLineUpdate


class ProductionLineDAO(BaseDAO[ProductionLine, ProductionLineCreate, ProductionLineUpdate]):
    """
    DAO operations for ProductionLine model.
    All methods enforce workspace isolation for security.
    """

    # machine_ids is applied by the manager, not stored on the line row.
    _API_ONLY_FIELDS = frozenset({"machine_ids"})

    def create(self, db: Session, *, obj_in: ProductionLineCreate | dict):
        if isinstance(obj_in, dict):
            data = obj_in
        else:
            data = obj_in.model_dump(by_alias=True)
        data = {key: value for key, value in data.items() if key not in self._API_ONLY_FIELDS}
        return super().create(db, obj_in=data)

    def get_by_workspace(
        self, db: Session, *, workspace_id: int, skip: int = 0, limit: int = 100
    ) -> list[ProductionLine]:
        """
        Get all production lines for a workspace (SECURITY-CRITICAL)

        Args:
            db: Database session
            workspace_id: Workspace ID to filter by
            skip: Number of records to skip
            limit: Maximum number of records to return

        Returns:
            List of production lines
        """
        return (
            db.query(ProductionLine)
            .filter(ProductionLine.workspace_id == workspace_id)
            .offset(skip)
            .limit(limit)
            .all()
        )

    def get_by_factory(
        self, db: Session, *, factory_id: int, workspace_id: int, skip: int = 0, limit: int = 100
    ) -> list[ProductionLine]:
        """
        Get production lines by factory (SECURITY-CRITICAL)

        Args:
            db: Database session
            factory_id: Factory ID
            workspace_id: Workspace ID to filter by
            skip: Number of records to skip
            limit: Maximum number of records to return

        Returns:
            List of production lines at the factory
        """
        return (
            db.query(ProductionLine)
            .filter(
                ProductionLine.workspace_id == workspace_id,
                ProductionLine.factory_id == factory_id
            )
            .offset(skip)
            .limit(limit)
            .all()
        )

    def get_by_machine(
        self, db: Session, *, machine_id: int, workspace_id: int
    ) -> list[ProductionLine]:
        """
        Get production lines attached to a machine (SECURITY-CRITICAL)

        Args:
            db: Database session
            machine_id: Machine ID
            workspace_id: Workspace ID to filter by

        Returns:
            List of production lines attached to machine
        """
        return (
            db.query(ProductionLine)
            .filter(
                ProductionLine.workspace_id == workspace_id,
                ProductionLine.machine_id == machine_id
            )
            .all()
        )

    def get_active_by_workspace(
        self, db: Session, *, workspace_id: int, skip: int = 0, limit: int = 100
    ) -> list[ProductionLine]:
        """
        Get active production lines for a workspace (SECURITY-CRITICAL)

        Args:
            db: Database session
            workspace_id: Workspace ID to filter by
            skip: Number of records to skip
            limit: Maximum number of records to return

        Returns:
            List of active production lines
        """
        return (
            db.query(ProductionLine)
            .filter(
                ProductionLine.workspace_id == workspace_id,
                ProductionLine.is_active == True
            )
            .offset(skip)
            .limit(limit)
            .all()
        )

    def get_by_id_and_workspace(
        self, db: Session, *, id: int, workspace_id: int
    ) -> ProductionLine | None:
        """
        Get production line by ID with workspace validation (SECURITY-CRITICAL)

        Args:
            db: Database session
            id: Production line ID
            workspace_id: Workspace ID to filter by

        Returns:
            Production line or None
        """
        return (
            db.query(ProductionLine)
            .filter(
                ProductionLine.id == id,
                ProductionLine.workspace_id == workspace_id
            )
            .first()
        )


production_line_dao = ProductionLineDAO(ProductionLine)
