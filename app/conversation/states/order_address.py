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
        # Save delivery address
        # ---------------------------------------------------------

        context.order_address = text
        context.unrecognized_count = 0

        # ---------------------------------------------------------
        # Move to Order Summary
        # ---------------------------------------------------------

        from app.conversation.states.order_summary import OrderSummaryState

        return Transition(
            OrderSummaryState(),
            (
                "Thanks! Your delivery address has been saved. 📦\n\n"
                "Let me show you your order summary."
            ),
            {
                "order_address": text,
                "unrecognized_count": 0,
            },
            metadata={
                "interactive": {
                    "type": "buttons",
                    "body": "Preparing your order summary...",
                    "buttons": [
                        {
                            "id": "main_menu",
                            "title": "Main Menu",
                        }
                    ],
                }
            },
        )