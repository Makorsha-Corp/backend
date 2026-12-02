"""Sales delivery model - tracks individual deliveries for sales orders"""
from sqlalchemy import Column, Date, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, Text, Date, UniqueConstraint
from sqlalchemy.orm import relationship

from app.db.base_class import Base
from app.utils.time import utcnow


class SalesDelivery(Base):
    """
    Individual deliveries for sales orders.
    One sales order can have multiple deliveries over time.
    """

    __tablename__ = "sales_deliveries"
    __table_args__ = (
        UniqueConstraint("workspace_id", "delivery_number", name="uq_sales_deliveries_workspace_number"),
    )

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    sales_order_id = Column(Integer, ForeignKey("sales_orders.id", ondelete="CASCADE"), nullable=False, index=True)

    # === REFERENCE ===
    delivery_number = Column(String(100), nullable=False, index=True)
    # Auto-generated: DEL-2025-001

    # === DATES ===
    scheduled_date = Column(Date, nullable=True)
    actual_delivery_date = Column(Date, nullable=True)

    # === STATUS ===
    delivery_status = Column(String(50), nullable=False, default='planned', index=True)
    # 'planned' | 'delivered' | 'cancelled'

    # === SHIPPING ===
    delivery_method_id = Column(Integer, ForeignKey("delivery_methods.id", ondelete="SET NULL"), nullable=True, index=True)
    tracking_number = Column(String(255), nullable=True)

    # === COMPLETION ===
    completion_code = Column(String(100), nullable=True)

    # === NOTES ===
    notes = Column(Text, nullable=True)

    # === AUDIT ===
    created_by = Column(Integer, ForeignKey("profiles.id", ondelete="SET NULL"), nullable=False, index=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)
    updated_by = Column(Integer, ForeignKey("profiles.id", ondelete="SET NULL"), nullable=True)
    updated_at = Column(DateTime, nullable=True, onupdate=utcnow)

    # === RELATIONSHIPS ===
    sales_order = relationship("SalesOrder", backref="deliveries")
    delivery_method = relationship("DeliveryMethod")
    creator = relationship("Profile", foreign_keys=[created_by], backref="created_sales_deliveries")
    updater = relationship("Profile", foreign_keys=[updated_by], backref="updated_sales_deliveries")
    workspace = relationship("Workspace", backref="sales_deliveries")
