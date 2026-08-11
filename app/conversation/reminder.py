"""Order reminder engine.

Dev 3 owns reminder scheduling logic.

Responsibilities:
- Calculate the 2-hour reminder.
- Calculate the 20-hour reminder.
- Check whether a reminder is due.
- Make sure the WhatsApp messaging window is still valid.
- Prevent the same reminder from being generated repeatedly.

This module does not send WhatsApp messages.
It only decides when a reminder should be triggered.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.conversation.messaging_window import MessagingWindow


REMINDER_1_HOURS = 2
REMINDER_2_HOURS = 20


class ReminderEngine:
    """Manage reminders for a pending order."""

    def __init__(self, confirmation_pending_at: str | None):
        self.confirmation_pending_at = confirmation_pending_at

    # -------------------------------------------------------------
    # Start time
    # -------------------------------------------------------------

    def _start_time(self) -> datetime | None:
        """Convert confirmation_pending_at into a UTC datetime."""

        if not self.confirmation_pending_at:
            return None

        try:
            value = datetime.fromisoformat(
                self.confirmation_pending_at
            )
        except ValueError:
            return None

        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)

        return value.astimezone(timezone.utc)

    # -------------------------------------------------------------
    # Messaging window
    # -------------------------------------------------------------

    def _window(self) -> MessagingWindow | None:
        """Create the messaging window for this pending order."""

        start_time = self._start_time()

        if start_time is None:
            return None

        return MessagingWindow(
            started_at=start_time
        )

    # -------------------------------------------------------------
    # Reminder times
    # -------------------------------------------------------------

    def reminder_1_at(self) -> datetime | None:
        """Return the scheduled time for reminder #1."""

        start_time = self._start_time()

        if start_time is None:
            return None

        return start_time + timedelta(
            hours=REMINDER_1_HOURS
        )

    def reminder_2_at(self) -> datetime | None:
        """Return the scheduled time for reminder #2."""

        start_time = self._start_time()

        if start_time is None:
            return None

        return start_time + timedelta(
            hours=REMINDER_2_HOURS
        )

    # -------------------------------------------------------------
    # Due checks
    # -------------------------------------------------------------

    def reminder_1_due(
        self,
        now: datetime | None = None,
    ) -> bool:
        """Check whether the 2-hour reminder is due."""

        reminder_time = self.reminder_1_at()
        window = self._window()

        if reminder_time is None or window is None:
            return False

        current_time = _ensure_utc(now)

        return (
            current_time >= reminder_time
            and window.can_send_reminder(current_time)
        )

    def reminder_2_due(
        self,
        now: datetime | None = None,
    ) -> bool:
        """Check whether the 20-hour reminder is due."""

        reminder_time = self.reminder_2_at()
        window = self._window()

        if reminder_time is None or window is None:
            return False

        current_time = _ensure_utc(now)

        return (
            current_time >= reminder_time
            and window.can_send_reminder(current_time)
        )

    # -------------------------------------------------------------
    # Next reminder
    # -------------------------------------------------------------

    def next_due_reminder(
        self,
        now: datetime | None = None,
    ) -> str | None:
        """Return the next reminder that is currently due.

        Returns:
            "reminder_2h"
            "reminder_20h"
            None
        """

        current_time = _ensure_utc(now)

        if self.reminder_1_due(current_time):
            return "reminder_2h"

        if self.reminder_2_due(current_time):
            return "reminder_20h"

        return None

    # -------------------------------------------------------------
    # Reminder message
    # -------------------------------------------------------------

    def reminder_message(
        self,
        reminder_type: str,
    ) -> str:
        """Return the customer-facing reminder text."""

        if reminder_type == "reminder_2h":
            return (
                "Hi! 👋 Just a quick reminder that your order is "
                "waiting for confirmation.\n\n"
                "Please confirm your order if you'd like us to "
                "continue processing it."
            )

        if reminder_type == "reminder_20h":
            return (
                "Hi! 👋 Your order is still waiting for confirmation.\n\n"
                "If you'd like to proceed, please confirm your order "
                "and we'll continue processing it."
            )

        return ""


# ------------------------------------------------------------------
# Helper
# ------------------------------------------------------------------


def _ensure_utc(value: datetime | None) -> datetime:
    """Return a timezone-aware UTC datetime."""

    if value is None:
        return datetime.now(timezone.utc)

    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)

    return value.astimezone(timezone.utc)