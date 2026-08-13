"""Async catalog and durable order-management services.

These run in the async layer only (startup / refresh), never inside a state.
Every function takes an ``AsyncSession`` so callers control transaction
boundaries.  Order writes are idempotent through ``checkout_key``.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from enum import Enum

from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models import (
    Business,
    Category,
    Customer,
    DeliveryZone,
    EscalationRule,
    FAQEntry,
    MenuOption,
    Order,
    OrderItem,
    Product,
    ProductVariant,
)


class OrderStatus(str, Enum):
    PENDING = "pending"
    CONFIRMED = "confirmed"
    CANCELLED = "cancelled"


VALID_ORDER_STATUSES = {status.value for status in OrderStatus}


def _utc(value: datetime | None = None) -> datetime:
    value = value or datetime.now(timezone.utc)
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _status_value(status: OrderStatus | str) -> str:
    value = status.value if isinstance(status, OrderStatus) else str(status).lower()
    if value not in VALID_ORDER_STATUSES:
        raise ValueError(f"unsupported order status: {status}")
    return value


async def get_default_business_id(db: AsyncSession) -> str | None:
    row = (await db.execute(select(Business).limit(1))).scalars().first()
    return str(row.id) if row else None


async def get_menu_options(db: AsyncSession, business_id: str) -> list[MenuOption]:
    stmt = (
        select(MenuOption)
        .where(MenuOption.business_id == business_id, MenuOption.is_active.is_(True))
        .order_by(MenuOption.sort_order)
    )
    return list((await db.execute(stmt)).scalars().all())


async def get_products(db: AsyncSession, business_id: str) -> list[Product]:
    stmt = select(Product).where(
        Product.business_id == business_id, Product.is_active.is_(True)
    )
    return list((await db.execute(stmt)).scalars().all())


async def get_categories(db: AsyncSession, business_id: str) -> list[Category]:
    """All (active) categories for a business, as id -> name mapping data."""
    stmt = (
        select(Category.id, Category.name)
        .where(Category.business_id == business_id)
        .order_by(Category.name)
    )
    return list((await db.execute(stmt)).all())


async def get_variants(db: AsyncSession, product_ids: list[str]) -> list[ProductVariant]:
    if not product_ids:
        return []
    stmt = select(ProductVariant).where(ProductVariant.product_id.in_(product_ids))
    return list((await db.execute(stmt)).scalars().all())


async def get_faqs(db: AsyncSession, business_id: str) -> list[FAQEntry]:
    stmt = select(FAQEntry).where(
        FAQEntry.business_id == business_id, FAQEntry.is_active.is_(True)
    )
    return list((await db.execute(stmt)).scalars().all())


async def get_escalation_rules(db: AsyncSession, business_id: str) -> list[EscalationRule]:
    stmt = select(EscalationRule).where(
        EscalationRule.business_id == business_id, EscalationRule.is_active.is_(True)
    )
    return list((await db.execute(stmt)).scalars().all())


async def get_delivery_zones(db: AsyncSession, business_id: str) -> list[DeliveryZone]:
    stmt = select(DeliveryZone).where(DeliveryZone.business_id == business_id)
    return list((await db.execute(stmt)).scalars().all())


async def upsert_customer(
    db: AsyncSession,
    *,
    business_id: str,
    whatsapp_number: str,
    name: str | None = None,
    delivery_address: str | None = None,
    message_at: datetime | None = None,
) -> Customer:
    """Create or refresh a customer identified by business + WhatsApp number."""
    number = str(whatsapp_number or "").strip()
    if not number:
        raise ValueError("whatsapp_number is required")

    now = _utc(message_at)
    values = {
        "business_id": business_id,
        "whatsapp_number": number,
        "name": name.strip() if name else None,
        "default_delivery_address": delivery_address.strip() if delivery_address else None,
        "last_customer_message_at": now,
        "whatsapp_window_started_at": now,
        "whatsapp_window_expires_at": now + timedelta(hours=24),
        "created_at": now,
        "updated_at": now,
    }
    updates = {
        "last_customer_message_at": now,
        "whatsapp_window_started_at": now,
        "whatsapp_window_expires_at": now + timedelta(hours=24),
        "updated_at": now,
    }
    if name:
        updates["name"] = name.strip()
    if delivery_address:
        updates["default_delivery_address"] = delivery_address.strip()

    statement = (
        pg_insert(Customer)
        .values(**values)
        .on_conflict_do_update(
            constraint="uq_customers_business_whatsapp",
            set_=updates,
        )
        .returning(Customer)
    )
    customer = (await db.execute(statement)).scalars().one()
    await db.flush()
    return customer


async def create_or_update_pending_order(
    db: AsyncSession,
    *,
    checkout_key: str,
    business_id: str,
    customer_id,
    product_name: str,
    delivery_address: str,
    confirmation_pending_at: datetime | None = None,
    product_id=None,
    variant_id=None,
    quantity: int = 1,
    unit_price=None,
    currency: str = "PKR",
) -> Order:
    """Persist one captured checkout, safely handling webhook retries."""
    key = str(checkout_key or "").strip()
    if not key:
        raise ValueError("checkout_key is required")
    if not str(product_name or "").strip():
        raise ValueError("product_name is required")
    if not str(delivery_address or "").strip():
        raise ValueError("delivery_address is required")
    if quantity < 1:
        raise ValueError("quantity must be at least 1")

    order = (
        await db.execute(
            select(Order)
            .options(selectinload(Order.items))
            .where(Order.checkout_key == key)
        )
    ).scalars().first()
    pending_at = _utc(confirmation_pending_at)
    if order is None:
        order = Order(
            checkout_key=key,
            business_id=business_id,
            customer_id=customer_id,
            status=OrderStatus.PENDING.value,
            payment_method="cod",
            delivery_address=delivery_address.strip(),
            currency=currency or "PKR",
            confirmation_pending_at=pending_at,
            reminder_2h_due_at=pending_at + timedelta(hours=2),
            reminder_20h_due_at=pending_at + timedelta(hours=20),
            whatsapp_window_expires_at=pending_at + timedelta(hours=24),
            sheet_export_status="pending",
            created_at=pending_at,
            updated_at=pending_at,
        )
        order.items.append(
            OrderItem(
                product_id=product_id,
                variant_id=variant_id,
                product_name=product_name.strip(),
                quantity=quantity,
                unit_price=unit_price,
            )
        )
        db.add(order)
    elif order.status == OrderStatus.PENDING.value:
        order.customer_id = customer_id
        order.delivery_address = delivery_address.strip()
        order.updated_at = pending_at
        if order.items:
            item = order.items[0]
            item.product_id = product_id
            item.variant_id = variant_id
            item.product_name = product_name.strip()
            item.quantity = quantity
            item.unit_price = unit_price

    await db.flush()
    return order


async def get_order(db: AsyncSession, order_id) -> Order | None:
    return (
        await db.execute(
            select(Order)
            .options(selectinload(Order.customer), selectinload(Order.items))
            .where(Order.id == order_id)
        )
    ).scalars().first()


async def get_latest_pending_order(
    db: AsyncSession, *, business_id: str, customer_id
) -> Order | None:
    return (
        await db.execute(
            select(Order)
            .where(
                Order.business_id == business_id,
                Order.customer_id == customer_id,
                Order.status == OrderStatus.PENDING.value,
            )
            .order_by(Order.created_at.desc())
            .limit(1)
        )
    ).scalars().first()


async def set_order_status(
    db: AsyncSession,
    order_id,
    status: OrderStatus | str,
    *,
    changed_at: datetime | None = None,
) -> Order:
    """Apply the only valid terminal transitions to a pending order."""
    value = _status_value(status)
    order = await get_order(db, order_id)
    if order is None:
        raise LookupError("order not found")
    if order.status == value:
        return order
    if order.status != OrderStatus.PENDING.value or value == OrderStatus.PENDING.value:
        raise ValueError(f"invalid order transition: {order.status} -> {value}")

    now = _utc(changed_at)
    order.status = value
    order.updated_at = now
    if value == OrderStatus.CONFIRMED.value:
        order.confirmed_at = now
        order.sheet_export_status = "pending"
        order.sheet_export_error = None
    else:
        order.cancelled_at = now
    await db.flush()
    return order


async def list_orders(
    db: AsyncSession,
    *,
    business_id: str | None = None,
    status: OrderStatus | str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[Order]:
    if not 1 <= limit <= 200:
        raise ValueError("limit must be between 1 and 200")
    if offset < 0:
        raise ValueError("offset must be non-negative")
    stmt = select(Order).options(
        selectinload(Order.customer), selectinload(Order.items)
    )
    if business_id:
        stmt = stmt.where(Order.business_id == business_id)
    if status is not None:
        stmt = stmt.where(Order.status == _status_value(status))
    stmt = stmt.order_by(Order.created_at.desc()).offset(offset).limit(limit)
    return list((await db.execute(stmt)).scalars().unique().all())


async def get_due_pending_orders(
    db: AsyncSession, *, now: datetime | None = None, limit: int = 100
) -> list[Order]:
    current = _utc(now)
    due = or_(
        (Order.reminder_2h_sent_at.is_(None) & (Order.reminder_2h_due_at <= current)),
        (Order.reminder_20h_sent_at.is_(None) & (Order.reminder_20h_due_at <= current)),
    )
    stmt = (
        select(Order)
        .options(selectinload(Order.customer), selectinload(Order.items))
        .where(
            Order.status == OrderStatus.PENDING.value,
            Order.whatsapp_window_expires_at > current,
            due,
        )
        .order_by(Order.confirmation_pending_at)
        .limit(limit)
    )
    return list((await db.execute(stmt)).scalars().unique().all())


async def mark_reminder_sent(
    db: AsyncSession,
    order: Order,
    reminder_type: str,
    *,
    sent_at: datetime | None = None,
) -> Order:
    now = _utc(sent_at)
    if reminder_type == "2h":
        order.reminder_2h_sent_at = now
    elif reminder_type == "20h":
        order.reminder_20h_sent_at = now
    else:
        raise ValueError("reminder_type must be '2h' or '20h'")
    order.updated_at = now
    await db.flush()
    return order


async def get_unexported_confirmed_orders(
    db: AsyncSession, *, limit: int = 100
) -> list[Order]:
    stmt = (
        select(Order)
        .options(selectinload(Order.customer), selectinload(Order.items))
        .where(
            Order.status == OrderStatus.CONFIRMED.value,
            Order.sheet_export_status.in_(("pending", "failed", "not_configured")),
        )
        .order_by(Order.confirmed_at)
        .limit(limit)
    )
    return list((await db.execute(stmt)).scalars().unique().all())


async def record_sheet_export(
    db: AsyncSession,
    order: Order,
    *,
    status: str,
    error: str | None = None,
    exported_at: datetime | None = None,
) -> Order:
    if status not in {"exported", "failed", "not_configured", "pending"}:
        raise ValueError("invalid sheet export status")
    order.sheet_export_status = status
    order.sheet_export_error = error[:2000] if error else None
    order.sheet_exported_at = _utc(exported_at) if status == "exported" else None
    order.updated_at = _utc()
    await db.flush()
    return order
