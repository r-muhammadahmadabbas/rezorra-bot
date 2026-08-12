"""Async bridge from synchronous conversation order events to persistence."""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone

from app.conversation.transition import Transition
from app.db.engine import get_session_factory
from app.db.services import (
    OrderStatus,
    create_or_update_pending_order,
    get_default_business_id,
    get_latest_pending_order,
    get_order,
    set_order_status,
    upsert_customer,
)
from app.google_sheets import export_confirmed_order


log = logging.getLogger("rezorra.orders")


def _timestamp(value: str | None) -> datetime:
    if not value:
        return datetime.now(timezone.utc)
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


async def record_customer_activity(context) -> None:
    """Persist the latest inbound-message timestamp when DB mode is enabled."""
    factory = get_session_factory()
    if factory is None or not context.customer_phone:
        return
    async with factory() as db:
        business_id = await get_default_business_id(db)
        if business_id is None:
            return
        await upsert_customer(
            db,
            business_id=business_id,
            whatsapp_number=context.customer_phone,
            name=context.customer_name,
            message_at=_timestamp(context.last_customer_message_at),
        )
        await db.commit()


async def process_order_event(context, transition: Transition) -> bool:
    """Persist a state-machine order event; return False on configured DB failure.

    No DATABASE_URL means intentional offline/mock mode and is not treated as a
    failed order.  When a configured database fails, the caller must suppress
    any success reply and hand the customer to a human.
    """
    event = (transition.metadata or {}).get("order_event")
    if not event:
        return True
    factory = get_session_factory()
    if factory is None:
        log.warning("order event is not persisted because DATABASE_URL is unset")
        return True

    try:
        async with factory() as db:
            business_id = await get_default_business_id(db)
            if business_id is None:
                raise RuntimeError("no business row exists")
            if not context.customer_phone:
                raise RuntimeError("customer phone is missing")

            customer = await upsert_customer(
                db,
                business_id=business_id,
                whatsapp_number=context.customer_phone,
                name=context.order_name or context.customer_name,
                delivery_address=context.order_address,
                message_at=_timestamp(context.last_customer_message_at),
            )
            event_name = event.get("event")

            if event_name == "confirmation_pending":
                checkout_key = context.order_checkout_key or str(uuid.uuid4())
                order = await create_or_update_pending_order(
                    db,
                    checkout_key=checkout_key,
                    business_id=business_id,
                    customer_id=customer.id,
                    product_name=context.order_product or context.selected_product or "Unknown product",
                    delivery_address=context.order_address or "",
                    confirmation_pending_at=_timestamp(event.get("pending_at")),
                )
                context.order_checkout_key = checkout_key
                context.order_id = str(order.id)

            elif event_name in {"order_confirmed", "order_cancelled"}:
                order = await get_order(db, context.order_id) if context.order_id else None
                if order is None:
                    order = await get_latest_pending_order(
                        db, business_id=business_id, customer_id=customer.id
                    )
                if order is None:
                    raise RuntimeError("pending order could not be found")
                target = (
                    OrderStatus.CONFIRMED
                    if event_name == "order_confirmed"
                    else OrderStatus.CANCELLED
                )
                order = await set_order_status(
                    db,
                    order.id,
                    target,
                    changed_at=_timestamp(
                        event.get("confirmed_at") or event.get("cancelled_at")
                    ),
                )
                context.order_id = str(order.id)

            else:
                return True

            await db.commit()
            # Confirmation is durable before Sheets is attempted. Export
            # failures are recorded and retried through the admin endpoint.
            if event_name == "order_confirmed":
                order = await get_order(db, context.order_id)
                if order is not None:
                    await export_confirmed_order(db, order)
                    await db.commit()
        return True
    except Exception:
        log.exception("failed to persist order event=%s", event.get("event"))
        return False


async def retry_deferred_order(context) -> bool:
    """Re-attempt persistence of an order whose confirmation_pending write
    was deferred (e.g. the database was temporarily unreachable).

    Returns True when the pending order now exists in the database and the
    context was updated with its id / checkout_key.
    """
    if not getattr(context, "order_persist_deferred", False):
        return True
    if not context.customer_phone or not context.order_product:
        return False

    transition = Transition(
        None,
        "",
        {},
        metadata={"order_event": {
            "event": "confirmation_pending",
            "pending_at": context.confirmation_pending_at
            or datetime.now(timezone.utc).isoformat(),
        }},
    )

    try:
        ok = await process_order_event(context, transition)
    except Exception:
        log.exception("deferred order retry failed user=%s", context.customer_phone)
        return False

    if not ok:
        return False

    context.order_persist_deferred = False
    if "persistence" in (context.order_needs_review or []):
        context.order_needs_review = [
            f for f in context.order_needs_review if f != "persistence"
        ]
    log.info("deferred order persisted user=%s order_id=%s", context.customer_phone, context.order_id)
    return True
