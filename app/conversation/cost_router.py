"""Cost routing logic for future messaging decisions.

Dev 3 owns the routing decision layer.

Responsibilities:

- Decide whether an outbound message is currently allowed.
- Check the WhatsApp 24-hour messaging window.
- Check the 72-hour order window when the message is related to an order.
- Classify the purpose of the outbound message.
- Return a clear routing decision for the Sender layer.

This module does NOT send WhatsApp messages.

The actual sending remains the responsibility of Dev 1's Sender.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from app.conversation.messaging_window import MessagingWindow


# =============================================================
# Message types
# =============================================================


class MessageType(str, Enum):
    """Purpose of an outbound message."""

    CUSTOMER_SERVICE = "customer_service"
    ORDER_UPDATE = "order_update"
    REMINDER = "reminder"
    NOTIFICATION = "notification"


# =============================================================
# Routing status
# =============================================================


class RoutingStatus(str, Enum):
    """Result of the routing decision."""

    ALLOWED = "allowed"
    WINDOW_EXPIRED = "window_expired"
    ROUTE_UNAVAILABLE = "route_unavailable"


# =============================================================
# Routing decision
# =============================================================


@dataclass(frozen=True)
class RoutingDecision:
    """Result returned by the cost router.

    The router decides what should happen.
    It does not actually send the message.
    """

    status: RoutingStatus
    route: str
    message_type: MessageType
    reason: str

    @property
    def allowed(self) -> bool:
        """Return True when the message is allowed to proceed."""

        return self.status == RoutingStatus.ALLOWED


# =============================================================
# Cost Router
# =============================================================


class CostRouter:
    """Decide the appropriate outbound messaging route.

    This is intentionally kept simple for the prototype.

    Future versions can add:

    - message pricing
    - template cost
    - provider availability
    - business priority
    - customer preferences
    - delivery success rate
    - fallback providers
    """

    DEFAULT_ROUTE = "whatsapp"

    def route_message(
        self,
        messaging_window: MessagingWindow,
        message_type: MessageType,
        now: datetime | None = None,
    ) -> RoutingDecision:
        """Return a routing decision for an outbound message."""

        # -----------------------------------------------------
        # Customer-service messages
        #
        # These require the normal 24-hour WhatsApp window.
        # -----------------------------------------------------

        if message_type == MessageType.CUSTOMER_SERVICE:
            if not messaging_window.whatsapp_is_open(now):
                return RoutingDecision(
                    status=RoutingStatus.WINDOW_EXPIRED,
                    route=self.DEFAULT_ROUTE,
                    message_type=message_type,
                    reason="The 24-hour WhatsApp messaging window has expired.",
                )

            return RoutingDecision(
                status=RoutingStatus.ALLOWED,
                route=self.DEFAULT_ROUTE,
                message_type=message_type,
                reason="The 24-hour WhatsApp messaging window is open.",
            )

        # -----------------------------------------------------
        # Order messages
        #
        # Order-related messages require both the WhatsApp
        # window and the 72-hour order window.
        # -----------------------------------------------------

        if message_type == MessageType.ORDER_UPDATE:
            if not messaging_window.whatsapp_is_open(now):
                return RoutingDecision(
                    status=RoutingStatus.WINDOW_EXPIRED,
                    route=self.DEFAULT_ROUTE,
                    message_type=message_type,
                    reason="The 24-hour WhatsApp messaging window has expired.",
                )

            if not messaging_window.order_window_is_open(now):
                return RoutingDecision(
                    status=RoutingStatus.WINDOW_EXPIRED,
                    route=self.DEFAULT_ROUTE,
                    message_type=message_type,
                    reason="The 72-hour order messaging window has expired.",
                )

            return RoutingDecision(
                status=RoutingStatus.ALLOWED,
                route=self.DEFAULT_ROUTE,
                message_type=message_type,
                reason="Both the 24-hour and 72-hour messaging windows are open.",
            )

        # -----------------------------------------------------
        # Reminder messages
        #
        # Reminders must satisfy both windows.
        # This directly supports the Dev 3 requirement that
        # reminders are only sent while messaging is valid.
        # -----------------------------------------------------

        if message_type == MessageType.REMINDER:
            if not messaging_window.can_send_reminder(now):
                return RoutingDecision(
                    status=RoutingStatus.WINDOW_EXPIRED,
                    route=self.DEFAULT_ROUTE,
                    message_type=message_type,
                    reason=(
                        "Reminder cannot be sent because the valid "
                        "messaging window is closed."
                    ),
                )

            return RoutingDecision(
                status=RoutingStatus.ALLOWED,
                route=self.DEFAULT_ROUTE,
                message_type=message_type,
                reason=(
                    "Reminder is allowed because both the 24-hour "
                    "and 72-hour windows are open."
                ),
            )

        # -----------------------------------------------------
        # Generic notifications
        #
        # For the prototype, notifications use the normal
        # WhatsApp customer-service window.
        # -----------------------------------------------------

        if message_type == MessageType.NOTIFICATION:
            if not messaging_window.whatsapp_is_open(now):
                return RoutingDecision(
                    status=RoutingStatus.WINDOW_EXPIRED,
                    route=self.DEFAULT_ROUTE,
                    message_type=message_type,
                    reason="The 24-hour WhatsApp messaging window has expired.",
                )

            return RoutingDecision(
                status=RoutingStatus.ALLOWED,
                route=self.DEFAULT_ROUTE,
                message_type=message_type,
                reason="The 24-hour WhatsApp messaging window is open.",
            )

        # -----------------------------------------------------
        # Defensive fallback
        # -----------------------------------------------------

        return RoutingDecision(
            status=RoutingStatus.ROUTE_UNAVAILABLE,
            route=self.DEFAULT_ROUTE,
            message_type=message_type,
            reason="No routing rule is available for this message type.",
        )


# =============================================================
# Convenience helpers
# =============================================================


def can_route_message(
    messaging_window: MessagingWindow,
    message_type: MessageType,
    now: datetime | None = None,
) -> bool:
    """Return True if the message can currently be routed."""

    decision = CostRouter().route_message(
        messaging_window=messaging_window,
        message_type=message_type,
        now=now,
    )

    return decision.allowed


def route_reminder(
    messaging_window: MessagingWindow,
    now: datetime | None = None,
) -> RoutingDecision:
    """Return the routing decision for a reminder."""

    return CostRouter().route_message(
        messaging_window=messaging_window,
        message_type=MessageType.REMINDER,
        now=now,
    )