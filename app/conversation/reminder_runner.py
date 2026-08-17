"""
Reminder Runner - Dev 3.

Checks all active customer sessions and determines whether an
order-confirmation reminder is due.

Responsibilities:
- Read active sessions from session_store.
- Check pending-confirmation orders.
- Check 2-hour reminder.
- Check 20-hour reminder.
- Check WhatsApp 24-hour window.
- Prevent duplicate reminders.
- Return reminder events for the connectivity/sender layer.

This module does NOT send WhatsApp messages directly.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.conversation import session_store
from app.conversation.cost_router import (
    CostRouter,
    MessageType,
    RoutingStatus,
)
from app.conversation.messaging_window import (
    create_messaging_window,
    is_window_valid,
)


# =============================================================
# Reminder timing
# =============================================================

REMINDER_2_HOURS = timedelta(hours=2)
REMINDER_20_HOURS = timedelta(hours=20)


# =============================================================
# Check one customer
# =============================================================

def check_reminder(context) -> dict | None:
    """
    Check whether one customer's pending order needs a reminder.

    Returns a reminder event dictionary when a reminder is due.

    Returns None when:
    - there is no pending order
    - confirmation timestamp is missing
    - timestamp is invalid
    - WhatsApp window is closed
    - reminder has already been sent
    """

    # ---------------------------------------------------------
    # Order must still be pending confirmation
    # ---------------------------------------------------------

    if context.order_status != "pending":
        return None

    # ---------------------------------------------------------
    # Confirmation pending timestamp is required
    # ---------------------------------------------------------

    if not context.confirmation_pending_at:
        return None

    pending_at = _parse_timestamp(
        context.confirmation_pending_at
    )

    if pending_at is None:
        return None

    # ---------------------------------------------------------
    # Current time
    # ---------------------------------------------------------

    now = datetime.now(timezone.utc)

    elapsed = now - pending_at

    # ---------------------------------------------------------
    # WhatsApp messaging window (legacy fast-path)
    # ---------------------------------------------------------

    if not is_window_valid(context, now):
        return None

    # ---------------------------------------------------------
    # Cost router: the money feature.
    #
    # The CostRouter is the single source of truth for whether an
    # outbound message is currently allowed. It evaluates both the
    # 24-hour WhatsApp customer-service window and the 72-hour order
    # window, and only messages routed as ALLOWED are returned.
    # ---------------------------------------------------------

    # create_messaging_window expects a datetime (Context stores the
    # confirmation timestamp as an ISO string).
    messaging_window = create_messaging_window(
        started_at=pending_at,
    )

    routing = CostRouter().route_message(
        messaging_window=messaging_window,
        message_type=MessageType.REMINDER,
        now=now,
    )

    if routing.status != RoutingStatus.ALLOWED:
        return None

    # ---------------------------------------------------------
    # 2-hour reminder
    # ---------------------------------------------------------

    if (
        elapsed >= REMINDER_2_HOURS
        and not context.reminder_2h_sent
    ):
        return {
            "type": "order_confirmation_reminder",
            "reminder": "2h",
            "user_id": context.customer_phone,
            "message": (
                "Hi! 👋 Just a reminder that your order is "
                "waiting for confirmation. Please confirm "
                "your order to continue."
            ),
        }

    # ---------------------------------------------------------
    # 20-hour reminder
    # ---------------------------------------------------------

    if (
        elapsed >= REMINDER_20_HOURS
        and not context.reminder_20h_sent
    ):
        return {
            "type": "order_confirmation_reminder",
            "reminder": "20h",
            "user_id": context.customer_phone,
            "message": (
                "Hi! 👋 Your order is still waiting for "
                "confirmation. Please confirm your order "
                "if you would like us to continue processing it."
            ),
        }

    return None


# =============================================================
# Check all active customers
# =============================================================

def check_all_reminders() -> list[dict]:
    """
    Check every active customer session.

    Returns a list of reminder events that are currently due.
    """

    reminders: list[dict] = []

    sessions = session_store.get_all()

    for user_id, context in sessions.items():
        reminder = check_reminder(context)

        if reminder is not None:
            reminder["user_id"] = user_id
            reminders.append(reminder)

    return reminders


# =============================================================
# Mark reminder as sent
# =============================================================

def mark_reminder_sent(
    context,
    reminder_type: str,
) -> None:
    """
    Mark a reminder as sent.

    The flags are first-class Context fields and are kept consistent with
    order-confirmation transitions.
    """

    if reminder_type == "2h":
        context.reminder_2h_sent = True

    elif reminder_type == "20h":
        context.reminder_20h_sent = True


# =============================================================
# Timestamp helper
# =============================================================

def _parse_timestamp(
    value: str,
) -> datetime | None:
    """
    Convert an ISO timestamp into a timezone-aware UTC datetime.
    """

    try:
        timestamp = datetime.fromisoformat(value)

        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(
                tzinfo=timezone.utc
            )

        return timestamp.astimezone(timezone.utc)

    except (TypeError, ValueError):
        return None
