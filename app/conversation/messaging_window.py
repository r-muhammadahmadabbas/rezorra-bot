"""
WhatsApp messaging window utilities.

Dev 3 owns the conversation/window logic.

Responsibilities:
- Track the WhatsApp 24-hour customer-service window.
- Track the 72-hour order/reminder window.
- Check whether a message can currently be sent.
- Provide reusable time calculations for the reminder engine.

This module does NOT send messages.
It only calculates whether messaging is allowed.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone


# =============================================================
# Window durations
# =============================================================

WHATSAPP_WINDOW_HOURS = 24
ORDER_WINDOW_HOURS = 72

REMINDER_1_HOURS = 2
REMINDER_2_HOURS = 20


# =============================================================
# Messaging Window
# =============================================================

@dataclass
class MessagingWindow:
    """Represents the messaging window for one customer/order."""

    started_at: datetime

    whatsapp_hours: int = WHATSAPP_WINDOW_HOURS
    order_hours: int = ORDER_WINDOW_HOURS

    # ---------------------------------------------------------
    # Expiry times
    # ---------------------------------------------------------

    @property
    def whatsapp_expires_at(self) -> datetime:
        """Return when the 24-hour WhatsApp window expires."""

        return self.started_at + timedelta(
            hours=self.whatsapp_hours
        )

    @property
    def order_expires_at(self) -> datetime:
        """Return when the 72-hour order window expires."""

        return self.started_at + timedelta(
            hours=self.order_hours
        )

    # ---------------------------------------------------------
    # WhatsApp 24-hour window
    # ---------------------------------------------------------

    def whatsapp_is_open(
        self,
        now: datetime | None = None,
    ) -> bool:
        """Return True if the 24-hour window is still open."""

        current_time = _ensure_utc(now)

        return (
            self.started_at
            <= current_time
            < self.whatsapp_expires_at
        )

    # ---------------------------------------------------------
    # 72-hour order window
    # ---------------------------------------------------------

    def order_window_is_open(
        self,
        now: datetime | None = None,
    ) -> bool:
        """Return True if the 72-hour order window is still open."""

        current_time = _ensure_utc(now)

        return (
            self.started_at
            <= current_time
            < self.order_expires_at
        )

    # ---------------------------------------------------------
    # Reminder permission
    # ---------------------------------------------------------

    def can_send_reminder(
        self,
        now: datetime | None = None,
    ) -> bool:
        """
        Return True if a reminder can currently be sent.

        Both windows must still be open:
        1. WhatsApp 24-hour window
        2. Order 72-hour window
        """

        return (
            self.whatsapp_is_open(now)
            and self.order_window_is_open(now)
        )

    # ---------------------------------------------------------
    # Reminder schedule
    # ---------------------------------------------------------

    def reminder_1_at(self) -> datetime:
        """Return scheduled time for the 2-hour reminder."""

        return self.started_at + timedelta(
            hours=REMINDER_1_HOURS
        )

    def reminder_2_at(self) -> datetime:
        """Return scheduled time for the 20-hour reminder."""

        return self.started_at + timedelta(
            hours=REMINDER_2_HOURS
        )

    # ---------------------------------------------------------
    # Reminder due checks
    # ---------------------------------------------------------

    def reminder_1_due(
        self,
        now: datetime | None = None,
    ) -> bool:
        """Return True when the 2-hour reminder is due."""

        current_time = _ensure_utc(now)

        return (
            current_time >= self.reminder_1_at()
            and self.can_send_reminder(current_time)
        )

    def reminder_2_due(
        self,
        now: datetime | None = None,
    ) -> bool:
        """Return True when the 20-hour reminder is due."""

        current_time = _ensure_utc(now)

        return (
            current_time >= self.reminder_2_at()
            and self.can_send_reminder(current_time)
        )


# =============================================================
# Context compatibility helper
# =============================================================

def is_window_valid(
    context,
    now: datetime | None = None,
) -> bool:
    """
    Check whether the customer's current messaging window is valid.

    The reminder runner passes the conversation Context here.

    The Context stores the window start time as:
        whatsapp_window_started_at

    If there is no stored timestamp, messaging is not considered valid.
    """

    started_at = context.whatsapp_window_started_at

    if not started_at:
        return False

    try:
        started_time = datetime.fromisoformat(started_at)
    except (TypeError, ValueError):
        return False

    window = MessagingWindow(
        started_at=_ensure_utc(started_time)
    )

    return window.can_send_reminder(now)


# =============================================================
# Create a new messaging window
# =============================================================

def create_messaging_window(
    started_at: datetime | None = None,
) -> MessagingWindow:
    """Create a new messaging window."""

    return MessagingWindow(
        started_at=_ensure_utc(started_at)
    )


# =============================================================
# Time calculations
# =============================================================

def hours_since(
    started_at: datetime,
    now: datetime | None = None,
) -> float:
    """Return the number of hours elapsed since the window started."""

    current_time = _ensure_utc(now)
    start_time = _ensure_utc(started_at)

    elapsed = current_time - start_time

    return elapsed.total_seconds() / 3600


def hours_until_whatsapp_expiry(
    started_at: datetime,
    now: datetime | None = None,
) -> float:
    """Return remaining hours in the 24-hour window."""

    current_time = _ensure_utc(now)

    expiry = _ensure_utc(started_at) + timedelta(
        hours=WHATSAPP_WINDOW_HOURS
    )

    remaining = expiry - current_time

    return max(
        0.0,
        remaining.total_seconds() / 3600,
    )


def hours_until_order_expiry(
    started_at: datetime,
    now: datetime | None = None,
) -> float:
    """Return remaining hours in the 72-hour order window."""

    current_time = _ensure_utc(now)

    expiry = _ensure_utc(started_at) + timedelta(
        hours=ORDER_WINDOW_HOURS
    )

    remaining = expiry - current_time

    return max(
        0.0,
        remaining.total_seconds() / 3600,
    )


# =============================================================
# Internal helper
# =============================================================

def _ensure_utc(
    value: datetime | None,
) -> datetime:
    """Return a timezone-aware UTC datetime."""

    if value is None:
        return datetime.now(timezone.utc)

    if value.tzinfo is None:
        return value.replace(
            tzinfo=timezone.utc
        )

    return value.astimezone(timezone.utc)