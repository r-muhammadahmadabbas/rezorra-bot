"""Guided order flow: final order confirmation state.

Dev 3 owns the conversation flow.

Responsibilities:
- Handle final order confirmation.
- Handle order cancellation.
- Close the pending-confirmation state.
- Clear reminder scheduling after confirmation/cancellation.
- Keep Main Menu navigation available.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.conversation.state import State
from app.conversation.transition import Transition


MAIN_MENU_TRIGGERS = {
    "menu",
    "main menu",
    "main_menu",
    "0",
}


CONFIRM_TRIGGERS = {
    "confirm",
    "confirm order",
    "confirm_order",
    "yes",
    "yes please",
    "haan",
    "han",
    "ji",
    "place order",
}


CANCEL_TRIGGERS = {
    "cancel",
    "cancel order",
    "cancel_order",
    "no",
    "no thanks",
    "nahi",
    "nahin",
}


class OrderConfirmationState(State):
    """Handle the final confirmation step of the guided order."""

    def handle(self, context, message: str) -> Transition:
        text = str(message).strip()
        text_lower = text.lower()

        # ---------------------------------------------------------
        # Main Menu
        # ---------------------------------------------------------

        if text_lower in MAIN_MENU_TRIGGERS:
            from app.conversation.states.main_menu import (
                MainMenuState,
                menu_transition,
            )

            return menu_transition(
                next_state=MainMenuState(),
                context=context,
            )

        # ---------------------------------------------------------
        # Confirm Order
        # ---------------------------------------------------------

        if text_lower in CONFIRM_TRIGGERS:
            return self._confirm_order(context)

        # ---------------------------------------------------------
        # Cancel Order
        # ---------------------------------------------------------

        if text_lower in CANCEL_TRIGGERS:
            return self._cancel_order(context)

        # ---------------------------------------------------------
        # Empty input
        # ---------------------------------------------------------

        if not text:
            return self._show_confirmation_prompt(context)

        # ---------------------------------------------------------
        # Unknown input
        # ---------------------------------------------------------

        return Transition(
            None,
            (
                "Please choose *Confirm Order* or *Cancel Order* "
                "to continue."
            ),
            {
                "unrecognized_count": context.unrecognized_count + 1,
            },
            metadata={
                "interactive": {
                    "type": "buttons",
                    "body": "Please confirm your order.",
                    "buttons": [
                        {
                            "id": "confirm_order",
                            "title": "Confirm Order",
                        },
                        {
                            "id": "cancel_order",
                            "title": "Cancel Order",
                        },
                        {
                            "id": "main_menu",
                            "title": "Main Menu",
                        },
                    ],
                }
            },
        )

    # -------------------------------------------------------------
    # Confirm Order
    # -------------------------------------------------------------

    def _confirm_order(self, context) -> Transition:
        """Mark the order as confirmed and stop reminders."""

        now = datetime.now(timezone.utc).isoformat()

        return Transition(
            None,
            (
                "🎉 *Order confirmed successfully!*\n\n"
                "Thank you for your order. Our team will review "
                "your details and contact you shortly.\n\n"
                "Your order is now being processed."
            ),
            {
                "order_status": "confirmed",

                # The order is no longer waiting for confirmation.
                "confirmation_pending_at": None,

                # Stop future reminder processing.
                "reminder_2h_sent": True,
                "reminder_20h_sent": True,

                "unrecognized_count": 0,
            },
            metadata={
                "interactive": {
                    "type": "buttons",
                    "body": "Your order has been confirmed.",
                    "buttons": [
                        {
                            "id": "main_menu",
                            "title": "Main Menu",
                        },
                    ],
                },
                "order_event": {
                    "event": "order_confirmed",
                    "confirmed_at": now,
                    "needs_review": list(context.order_needs_review or []),
                },
            },
        )

    # -------------------------------------------------------------
    # Cancel Order
    # -------------------------------------------------------------

    def _cancel_order(self, context) -> Transition:
        """Cancel the current guided order and stop reminders."""

        now = datetime.now(timezone.utc).isoformat()

        return Transition(
            None,
            (
                "Your order has been cancelled. ❌\n\n"
                "You can start a new order anytime from the Main Menu."
            ),
            {
                "order_status": "cancelled",

                # The order is no longer waiting for confirmation.
                "confirmation_pending_at": None,

                # Prevent future reminders.
                "reminder_2h_sent": True,
                "reminder_20h_sent": True,

                "unrecognized_count": 0,
            },
            metadata={
                "interactive": {
                    "type": "buttons",
                    "body": "Order cancelled.",
                    "buttons": [
                        {
                            "id": "main_menu",
                            "title": "Main Menu",
                        },
                    ],
                },
                "order_event": {
                    "event": "order_cancelled",
                    "cancelled_at": now,
                },
            },
        )

    # -------------------------------------------------------------
    # Confirmation Prompt
    # -------------------------------------------------------------

    def _show_confirmation_prompt(self, context) -> Transition:
        """Show the final confirmation options."""

        product = context.order_product or "Not provided"

        name = (
            context.order_name
            or context.customer_name
            or "Not provided"
        )

        address = context.order_address or "Not provided"

        summary = (
            "🛍️ *Please Confirm Your Order*\n\n"
            f"*Product:* {product}\n"
            f"*Name:* {name}\n"
            f"*Delivery Address:* {address}\n\n"
            "Are these details correct?"
        )

        return Transition(
            None,
            summary,
            {
                "unrecognized_count": 0,
            },
            metadata={
                "interactive": {
                    "type": "buttons",
                    "body": "Are your order details correct?",
                    "buttons": [
                        {
                            "id": "confirm_order",
                            "title": "Confirm Order",
                        },
                        {
                            "id": "cancel_order",
                            "title": "Cancel Order",
                        },
                        {
                            "id": "main_menu",
                            "title": "Main Menu",
                        },
                    ],
                }
            },
        )