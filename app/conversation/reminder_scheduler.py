"""
Reminder Scheduler - Dev 3.

Periodically checks active customer sessions for due
order-confirmation reminders.

Responsibilities:

- Run the reminder check repeatedly.
- Get due reminders from reminder_runner.
- Mark reminders as processed after they are handled.
- Keep the scheduler independent from WhatsApp connectivity.

When the database is configured, pending orders are the durable source of
truth. Offline/mock mode keeps the in-memory runner for local demos.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

from app.conversation import reminder_runner
from app.conversation import session_store
from app.db.engine import get_session_factory
from app.db.services import get_due_pending_orders, mark_reminder_sent
from app.order_management import retry_deferred_order
from app.senders import get_sender
from app.senders.base import Button, Sender

log = logging.getLogger("rezorra.reminder_scheduler")


# =============================================================
# Scheduler configuration
# =============================================================

# How often the scheduler checks for reminders.
# 60 seconds is useful for development/testing.

CHECK_INTERVAL_SECONDS = 60


# =============================================================
# Process due reminders
# =============================================================

async def retry_deferred_orders() -> int:
    """Re-attempt persistence for sessions that deferred a confirmation_pending
    write while the database was temporarily unreachable.

    Runs on the scheduler cadence so orders self-heal once the database is
    back, instead of silently staying unsaved.
    """
    retried = 0
    for context in session_store.get_all().values():
        if not getattr(context, "order_persist_deferred", False):
            continue
        if await retry_deferred_order(context):
            retried += 1
    if retried:
        log.info("persisted %s deferred orders", retried)
    return retried


async def process_due_reminders(sender: Sender | None = None) -> list[dict]:
    """
    Send all due reminders, marking each only after Sender succeeds.
    """

    sender = sender or get_sender()
    await retry_deferred_orders()
    factory = get_session_factory()
    if factory is not None:
        return await _process_database_reminders(sender, factory)

    reminders = reminder_runner.check_all_reminders()

    if not reminders:
        return []

    processed: list[dict] = []

    for reminder in reminders:
        user_id = reminder.get("user_id")
        reminder_type = reminder.get("reminder")

        if not user_id or not reminder_type:
            log.warning(
                "Invalid reminder event: %s",
                reminder,
            )
            continue

        context = session_store.get(user_id)

        if context is None:
            log.warning(
                "Session not found for reminder user=%s",
                user_id,
            )
            continue

        await sender.send_buttons(
            user_id,
            reminder.get("message", "Your order is waiting for confirmation."),
            [
                Button("confirm_order", "Yes, Confirm"),
                Button("cancel_order", "No, Cancel"),
            ],
        )

        # -----------------------------------------------------
        # Mark as processed.
        #
        # This prevents the same reminder from being returned
        # every 60 seconds.
        # -----------------------------------------------------

        reminder_runner.mark_reminder_sent(
            context,
            reminder_type,
        )

        processed.append(reminder)

    return processed


async def _process_database_reminders(sender: Sender, factory) -> list[dict]:
    processed: list[dict] = []
    async with factory() as db:
        orders = await get_due_pending_orders(db)
        for order in orders:
            customer = order.customer
            if customer is None or not customer.whatsapp_number:
                continue

            # At/after 20h the final reminder is the useful one; otherwise send
            # the 2h reminder. Already-sent timestamps prevent duplicates.
            now = datetime.now(timezone.utc)
            if order.reminder_20h_sent_at is None and order.reminder_20h_due_at <= now:
                reminder_type = "20h"
                message = (
                    "Hi! 👋 Your COD order is still waiting for confirmation. "
                    "Please confirm it if you would like us to continue."
                )
            elif order.reminder_2h_sent_at is None and order.reminder_2h_due_at <= now:
                reminder_type = "2h"
                message = (
                    "Hi! 👋 Your COD order is waiting for confirmation. "
                    "Please confirm it to continue processing."
                )
            else:
                continue

            await sender.send_buttons(
                customer.whatsapp_number,
                message,
                [
                    Button("confirm_order", "Yes, Confirm"),
                    Button("cancel_order", "No, Cancel"),
                ],
            )
            await mark_reminder_sent(db, order, reminder_type, sent_at=now)
            if reminder_type == "20h" and order.reminder_2h_sent_at is None:
                # Do not send an obsolete 2h reminder on the next scheduler
                # pass when the service first wakes after the 20h milestone.
                await mark_reminder_sent(db, order, "2h", sent_at=now)
            await db.commit()
            processed.append({
                "type": "order_confirmation_reminder",
                "reminder": reminder_type,
                "user_id": customer.whatsapp_number,
                "order_id": str(order.id),
                "message": message,
            })
    return processed


# =============================================================
# Continuous scheduler
# =============================================================

async def reminder_scheduler_loop(sender: Sender | None = None) -> None:
    """
    Continuously check for due reminders.

    This loop runs until the application shuts down.
    """

    log.info(
        "Reminder scheduler started. Interval=%s seconds",
        CHECK_INTERVAL_SECONDS,
    )

    while True:
        try:
            await process_due_reminders(sender)

        except asyncio.CancelledError:
            log.info("Reminder scheduler stopped.")
            raise

        except Exception:
            log.exception(
                "Error while processing reminders"
            )

        await asyncio.sleep(
            CHECK_INTERVAL_SECONDS
        )


# =============================================================
# Development helper
# =============================================================

async def run_once(sender: Sender | None = None) -> list[dict]:
    """
    Run the reminder check exactly once.

    Useful for testing without starting the continuous loop.
    """

    return await process_due_reminders(sender)
