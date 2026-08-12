"""Guided order flow: order summary state.

Dev 3 owns the conversation flow.

Flow:
OrderProductState
        ↓
OrderNameState
        ↓
OrderAddressState
        ↓
OrderSummaryState
        ↓
OrderConfirmationState

This state:

- Reads the collected order information from Context.
- Shows the customer a complete order summary.
- Moves the order into pending-confirmation status.
- Records the confirmation pending timestamp.
- Allows the customer to confirm or edit the order.
- Supports Main Menu navigation.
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


BACK_TRIGGERS = {
    "back",
    "wapas",
    "edit",
    "edit order",
}


CONFIRM_TRIGGERS = {
    "confirm",
    "confirm order",
    "yes",
    "haan",
    "han",
    "place order",
}


class OrderSummaryState(State):
    """Display the collected order information before confirmation."""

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
        # Back / Edit
        # ---------------------------------------------------------

        if text_lower in BACK_TRIGGERS:
            from app.conversation.states.order_address import (
                OrderAddressState,
            )

            return Transition(
                OrderAddressState(),
                "Please enter your delivery address again.",
                {
                    "unrecognized_count": 0,
                },
                metadata={
                    "interactive": {
                        "type": "buttons",
                        "body": "Update your delivery address.",
                        "buttons": [
                            {
                                "id": "main_menu",
                                "title": "Main Menu",
                            }
                        ],
                    }
                },
            )

        # ---------------------------------------------------------
        # Confirm / Continue
        # ---------------------------------------------------------

        if text_lower in CONFIRM_TRIGGERS:
            return self._start_confirmation(context)

        # ---------------------------------------------------------
        # Empty input
        # ---------------------------------------------------------

        if not text:
            return self._show_summary(context)

        # ---------------------------------------------------------
        # Unknown input
        # ---------------------------------------------------------

        return Transition(
            None,
            (
                "Please review your order and choose "
                "\"Confirm Order\" or \"Edit\"."
            ),
            {
                "unrecognized_count": context.unrecognized_count + 1,
            },
            metadata={
                "interactive": {
                    "type": "buttons",
                    "body": "Please choose an option.",
                    "buttons": [
                        {
                            "id": "confirm_order",
                            "title": "Confirm Order",
                        },
                        {
                            "id": "edit_order",
                            "title": "Edit",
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
    # Start confirmation
    # -------------------------------------------------------------

    def _start_confirmation(self, context) -> Transition:
        """Move the order into pending-confirmation status.

        The timestamp is important because the reminder engine uses
        it to calculate the 2-hour and 20-hour reminder times.
        """

        now = datetime.now(timezone.utc).isoformat()

        return Transition(
            self._confirmation_state(),
            (
                "Your order details are ready. ✅\n\n"
                "Please confirm your order to continue."
            ),
            {
                "order_status": "pending",
                "confirmation_pending_at": now,
                "whatsapp_window_started_at": now,
                "reminder_2h_sent": False,
                "reminder_20h_sent": False,
                "unrecognized_count": 0,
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
                },
                "order_event": {
                    "event": "confirmation_pending",
                    "pending_at": now,
                },
            },
        )

    # -------------------------------------------------------------
    # Confirmation state
    # -------------------------------------------------------------

    @staticmethod
    def _confirmation_state():
        """Import lazily to avoid circular imports."""

        from app.conversation.states.order_confirmation import (
            OrderConfirmationState,
        )

        return OrderConfirmationState()

    # -------------------------------------------------------------
    # Summary helper
    # -------------------------------------------------------------

    def _show_summary(self, context) -> Transition:
        """Build and display the current order summary."""

        product = context.order_product or "Not provided"

        name = (
            context.order_name
            or context.customer_name
            or "Not provided"
        )

        address = context.order_address or "Not provided"

        summary = (
            "🛍️ *Order Summary*\n\n"
            f"*Product:* {product}\n"
            f"*Name:* {name}\n"
            f"*Delivery Address:* {address}\n\n"
            "Please confirm these details to continue."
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
                    "body": "Are these order details correct?",
                    "buttons": [
                        {
                            "id": "confirm_order",
                            "title": "Confirm Order",
                        },
                        {
                            "id": "edit_order",
                            "title": "Edit",
                        },
                        {
                            "id": "main_menu",
                            "title": "Main Menu",
                        },
                    ],
                }
            },
        )
