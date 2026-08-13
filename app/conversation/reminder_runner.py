"""
Reminder Runner - Dev 3.

Checks all active customer sessions and determines whether an
order-confirmation reminder is due.

Responsibilities:
- Read active sessions from session_store.
- Check pending-confirmation orders.
- Check 2-hour reminder.
- Check 20-hour reminder.
- Ask CostRouter whether a reminder can be sent.
- Prevent duplicate reminders.
- Return reminder events for the connectivity/sender layer.

This module does NOT send WhatsApp messages directly.

The CostRouter makes the messaging decision.
The Sender layer is responsible for actually sending the message.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.conversation import session_store
from app.conversation.cost_router import (
    RoutingStatus,
    route_reminder,
)
from app.conversation.messaging_window import (
    create_messaging_window,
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
    - CostRouter does not allow the reminder
    - reminder has already been sent
    """

    # ---------------------------------------------------------
    # Order must still be pending confirmation
    # ---------------------------------------------------------

    if context.order_status != "pending_confirmation":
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
    # Create the messaging window.
    #
    # The confirmation-pending time becomes the starting point
    # for the 24-hour and 72-hour messaging windows.
    # ---------------------------------------------------------

    messaging_window = create_messaging_window(
        started_at=pending_at,
    )

    # ---------------------------------------------------------
    # Cost Router
    #
    # The runner does not decide whether a reminder is allowed.
    # CostRouter makes that decision.
    # ---------------------------------------------------------

    routing_decision = route_reminder(
        messaging_window=messaging_window,
        now=now,
    )

    if routing_decision.status != RoutingStatus.ALLOWED:
        return None

    # ---------------------------------------------------------
    # 2-hour reminder
    # ---------------------------------------------------------

    if (
        elapsed >= REMINDER_2_HOURS
        and not context.session_data.get(
            "reminder_2h_sent",
            False,
        )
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
            "route": routing_decision.route,
            "routing_status": routing_decision.status.value,
            "routing_reason": routing_decision.reason,
        }

    # ---------------------------------------------------------
    # 20-hour reminder
    # ---------------------------------------------------------

    if (
        elapsed >= REMINDER_20_HOURS
        and not context.session_data.get(
            "reminder_20h_sent",
            False,
        )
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
            "route": routing_decision.route,
            "routing_status": routing_decision.status.value,
            "routing_reason": routing_decision.reason,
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
            # The session-store key is the authoritative user ID.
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

    The flags are stored inside session_data because reminder
    tracking is journey-specific session information.
    """

    if reminder_type == "2h":
        context.session_data["reminder_2h_sent"] = True

    elif reminder_type == "20h":
        context.session_data["reminder_20h_sent"] = True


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