"""Guided order flow: customer name state.

Dev 3 owns the conversation flow.

Flow:
OrderProductState
        ↓
OrderNameState
        ↓
OrderAddressState

This state:
- Collects customer's name
- Stores it in Context
- Supports Back / Main Menu
- Moves to OrderAddressState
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


class OrderNameState(State):
    """Collect the customer's name for the order."""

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
                "Please enter your name so we can continue with your order.",
                {
                    "unrecognized_count": context.unrecognized_count + 1,
                },
                metadata={
                    "interactive": {
                        "type": "buttons",
                        "body": "Please enter your name.",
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
        # Save customer's name
        # ---------------------------------------------------------

        context.order_name = text
        context.customer_name = text
        context.unrecognized_count = 0

        # ---------------------------------------------------------
        # Move to address state
        # ---------------------------------------------------------

        from app.conversation.states.order_address import OrderAddressState

        return Transition(
            OrderAddressState(),
            (
                f"Thanks, *{text}*! 😊\n\n"
                "Please enter your complete delivery address."
            ),
            {
                "order_name": text,
                "customer_name": text,
                "unrecognized_count": 0,
            },
            metadata={
                "interactive": {
                    "type": "buttons",
                    "body": "Please enter your complete delivery address.",
                    "buttons": [
                        {
                            "id": "main_menu",
                            "title": "Main Menu",
                        }
                    ],
                }
            },
        )