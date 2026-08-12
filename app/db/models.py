"""SQLAlchemy models - mirrors Dev 2's Supabase schema (from Rezorra_dev4-week1).

Only the tables the bot reads/writes are declared. Column names and types match
the live tables so queries line up exactly.
"""
from datetime import datetime
import uuid

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import declarative_base, relationship

Base = declarative_base()


class Business(Base):
    __tablename__ = "businesses"
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(String, index=True)
    whatsapp_number = Column(String)
    currency = Column(String)
    cod_enabled = Column(Boolean)
    created_at = Column(DateTime, default=datetime.utcnow)


class Category(Base):
    __tablename__ = "categories"
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    business_id = Column(UUID(as_uuid=True), ForeignKey("businesses.id"))
    name = Column(String)
    description = Column(String)
    created_at = Column(DateTime, default=datetime.utcnow)


class Product(Base):
    __tablename__ = "products"
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    business_id = Column(UUID(as_uuid=True), ForeignKey("businesses.id"))
    category_id = Column(UUID(as_uuid=True), nullable=True)
    name = Column(String, index=True)
    description = Column(String)
    base_price = Column(Float)
    sale_price = Column(Float)
    # Public URLs are required by the WhatsApp product-result presentation.
    # The corresponding Supabase columns must exist before DB-backed catalog
    # loading is enabled in production.
    image_url = Column(String)
    product_url = Column(String)
    is_active = Column(Boolean, default=True)
    tags = Column(ARRAY(String))
    best_for = Column(ARRAY(String))
    created_at = Column(DateTime, default=datetime.utcnow)


class ProductVariant(Base):
    __tablename__ = "product_variants"
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    product_id = Column(UUID(as_uuid=True), ForeignKey("products.id"))
    sku = Column(String)
    size = Column(String)
    color = Column(String)
    stock_quantity = Column(Integer, default=0)
    is_available = Column(Boolean, default=True)


class FAQEntry(Base):
    __tablename__ = "faq_entries"
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    business_id = Column(UUID(as_uuid=True), ForeignKey("businesses.id"))
    intent = Column(String)
    question = Column(String)
    answer = Column(Text)
    keywords = Column(ARRAY(String))
    is_active = Column(Boolean, default=True)


class DeliveryZone(Base):
    __tablename__ = "delivery_zones"
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    business_id = Column(UUID(as_uuid=True), ForeignKey("businesses.id"))
    city = Column(String)
    delivery_fee = Column(Float)
    estimated_days = Column(String)
    cod_available = Column(Boolean, default=True)


class EscalationRule(Base):
    __tablename__ = "escalation_rules"
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    business_id = Column(UUID(as_uuid=True), ForeignKey("businesses.id"))
    rule_name = Column(String)
    keywords = Column(ARRAY(String))
    reason = Column(String)
    is_active = Column(Boolean, default=True)


class MenuOption(Base):
    __tablename__ = "menu_options"
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    business_id = Column(UUID(as_uuid=True), ForeignKey("businesses.id"))
    option_key = Column(String)
    label = Column(String)
    description = Column(String)
    target_intent = Column(String)
    sort_order = Column(Integer)
    is_active = Column(Boolean, default=True)


class Customer(Base):
    """One WhatsApp customer scoped to a merchant business."""

    __tablename__ = "customers"
    __table_args__ = (
        UniqueConstraint(
            "business_id", "whatsapp_number", name="uq_customers_business_whatsapp"
        ),
        Index("ix_customers_business_whatsapp", "business_id", "whatsapp_number"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    business_id = Column(
        UUID(as_uuid=True), ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False
    )
    whatsapp_number = Column(String, nullable=False)
    name = Column(String)
    default_delivery_address = Column(Text)
    last_customer_message_at = Column(DateTime(timezone=True))
    whatsapp_window_started_at = Column(DateTime(timezone=True))
    whatsapp_window_expires_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)
    updated_at = Column(
        DateTime(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False
    )

    orders = relationship("Order", back_populates="customer")


class Order(Base):
    """Durable COD order plus reminder, export and fulfilment bookkeeping."""

    __tablename__ = "orders"
    __table_args__ = (
        CheckConstraint(
            "status in ('pending', 'confirmed', 'cancelled')",
            name="ck_orders_status",
        ),
        CheckConstraint(
            "sheet_export_status in ('pending', 'exported', 'failed', 'not_configured')",
            name="ck_orders_sheet_export_status",
        ),
        Index("ix_orders_business_status_created", "business_id", "status", "created_at"),
        Index("ix_orders_pending_reminder_2h", "status", "reminder_2h_due_at"),
        Index("ix_orders_pending_reminder_20h", "status", "reminder_20h_due_at"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    checkout_key = Column(String, unique=True, nullable=False, index=True)
    business_id = Column(
        UUID(as_uuid=True), ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False
    )
    customer_id = Column(
        UUID(as_uuid=True), ForeignKey("customers.id", ondelete="RESTRICT"), nullable=False
    )
    status = Column(String, nullable=False, default="pending")
    payment_method = Column(String, nullable=False, default="cod")
    delivery_address = Column(Text, nullable=False)
    currency = Column(String, nullable=False, default="PKR")
    subtotal = Column(Numeric(12, 2))
    total = Column(Numeric(12, 2))

    confirmation_pending_at = Column(DateTime(timezone=True), nullable=False)
    confirmed_at = Column(DateTime(timezone=True))
    cancelled_at = Column(DateTime(timezone=True))
    reminder_2h_due_at = Column(DateTime(timezone=True), nullable=False)
    reminder_2h_sent_at = Column(DateTime(timezone=True))
    reminder_20h_due_at = Column(DateTime(timezone=True), nullable=False)
    reminder_20h_sent_at = Column(DateTime(timezone=True))
    whatsapp_window_expires_at = Column(DateTime(timezone=True), nullable=False)

    sheet_export_status = Column(String, nullable=False, default="pending")
    sheet_export_error = Column(Text)
    sheet_exported_at = Column(DateTime(timezone=True))

    # Nullable fulfilment fields let a later courier adapter attach itself
    # without changing the order-capture contract.
    fulfillment_status = Column(String, nullable=False, default="unfulfilled")
    courier_provider = Column(String)
    courier_reference = Column(String)
    fulfillment_metadata = Column(JSONB, nullable=False, default=dict)

    created_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)
    updated_at = Column(
        DateTime(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False
    )

    customer = relationship("Customer", back_populates="orders")
    items = relationship(
        "OrderItem", back_populates="order", cascade="all, delete-orphan"
    )


class OrderItem(Base):
    """Immutable product snapshot for an order; catalog links are optional."""

    __tablename__ = "order_items"
    __table_args__ = (Index("ix_order_items_order_id", "order_id"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    order_id = Column(
        UUID(as_uuid=True), ForeignKey("orders.id", ondelete="CASCADE"), nullable=False
    )
    product_id = Column(
        UUID(as_uuid=True), ForeignKey("products.id", ondelete="SET NULL")
    )
    variant_id = Column(
        UUID(as_uuid=True), ForeignKey("product_variants.id", ondelete="SET NULL")
    )
    product_name = Column(String, nullable=False)
    quantity = Column(Integer, nullable=False, default=1)
    unit_price = Column(Numeric(12, 2))
    item_metadata = Column("metadata", JSONB, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)

    order = relationship("Order", back_populates="items")
