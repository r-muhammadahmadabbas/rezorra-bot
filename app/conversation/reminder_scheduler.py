"""
Reminder Scheduler - Dev 3.

Periodically checks active customer sessions for due
order-confirmation reminders.

Responsibilities:

- Run the reminder check repeatedly.
- Get due reminders from reminder_runner.
- Mark reminders as processed after they are handled.
- Keep the scheduler independent from WhatsApp connectivity.

Important:
This prototype scheduler does NOT directly send WhatsApp messages.
The returned reminder event will later be passed to Dev 1's Sender.
"""

from __future__ import annotations

import asyncio
import logging

from app.conversation import reminder_runner
from app.conversation import session_store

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

async def process_due_reminders() -> list[dict]:
    """
    Check all active sessions and process reminders that are due.

    For now this function only prepares/logs the reminder events.
    Dev 1's WhatsApp Sender will be connected later.
    """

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

        # -----------------------------------------------------
        # Development logging
        # -----------------------------------------------------

        log.info(
            "REMINDER DUE user=%s type=%s",
            user_id,
            reminder_type,
        )

        log.info(
            "REMINDER MESSAGE user=%s message=%s",
            user_id,
            reminder.get("message"),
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


# =============================================================
# Continuous scheduler
# =============================================================

async def reminder_scheduler_loop() -> None:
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
            await process_due_reminders()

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

async def run_once() -> list[dict]:
    """
    Run the reminder check exactly once.

    Useful for testing without starting the continuous loop.
    """

    return await process_due_reminders()