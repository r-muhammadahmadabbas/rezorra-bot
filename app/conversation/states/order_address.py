"""Guided order flow: delivery address state.

Dev 3 owns the conversation flow.

Flow:
OrderProductState
        ↓
OrderNameState
        ↓
OrderAddressState
        ↓
OrderSummaryState

This state:

- Collects customer's delivery address.
- Stores it in Context.
- Supports Back / Main Menu.
- Moves to OrderSummaryState.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.conversation.state import State
from app.conversation.transition import Transition


MAIN_MENU_TRIGGERS = {
    "menu",
    "main menu",
    "main_menu",
    "back",
    "wapas",
    "0",
}


class OrderAddressState(State):
    """Collect the customer's delivery address."""

    def handle(self, context, message: str) -> Transition:
        text = str(message).strip()
        text_lower = text.lower()

        # ---------------------------------------------------------
        # Back / Main Menu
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
        # Empty input
        # ---------------------------------------------------------

        if not text:
            return Transition(
                None,
                (
                    "Please enter your complete delivery address "
                    "so we can continue with your order."
                ),
                {
                    "unrecognized_count": context.unrecognized_count + 1,
                },
                metadata={
                    "interactive": {
                        "type": "buttons",
                        "body": "Please enter your delivery address.",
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
        if len(text) < 10 or len(text) > 500:
            return Transition(
                None,
                "Please enter a complete delivery address (10 to 500 characters).",
                {"unrecognized_count": context.unrecognized_count + 1},
                metadata={"interactive": {
                    "type": "buttons",
                    "body": "Please enter your complete delivery address.",
                    "buttons": [{"id": "main_menu", "title": "Main Menu"}],
                }},
            )

        # Save delivery address
        # ---------------------------------------------------------

        context.order_address = text
        context.unrecognized_count = 0

        # ---------------------------------------------------------
        # Move to Order Summary
        # ---------------------------------------------------------

        from app.conversation.states.order_confirmation import OrderConfirmationState

        now = datetime.now(timezone.utc).isoformat()
        product = context.order_product or "Not provided"
        name = context.order_name or context.customer_name or "Not provided"
        summary = (
            "🛒 *COD Order Summary*\n\n"
            f"*Product:* {product}\n"
            f"*Name:* {name}\n"
            f"*Delivery Address:* {text}\n"
            "*Payment:* Cash on Delivery\n\n"
            "Are these details correct?"
        )

        return Transition(
            OrderConfirmationState(),
            summary,
            {
                "order_address": text,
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
                    "body": summary,
                    "buttons": [
                        {"id": "confirm_order", "title": "Yes, Confirm"},
                        {"id": "cancel_order", "title": "No, Cancel"},
                        {"id": "main_menu", "title": "Main Menu"},
                    ],
                },
                "order_event": {"event": "confirmation_pending", "pending_at": now},
            },
        )
