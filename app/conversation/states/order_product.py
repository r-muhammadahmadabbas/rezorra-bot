"""Guided order flow: product selection state.

Dev 3 owns the conversation flow.

This state:
1. Receives the product the customer wants.
2. Stores it in Context.
3. Starts the guided order journey.
4. Moves the customer to OrderNameState.
5. Supports Back / Main Menu navigation.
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


class OrderProductState(State):
    """Collect the product the customer wants to order."""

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
                "Please tell me which product you would like to order.",
                {
                    "unrecognized_count": context.unrecognized_count + 1,
                },
                metadata={
                    "interactive": {
                        "type": "buttons",
                        "body": "Which product would you like to order?",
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
        # Save selected product
        # ---------------------------------------------------------

        context.order_product = text
        context.selected_product = text
        context.unrecognized_count = 0

        # ---------------------------------------------------------
        # Move to customer-name state
        # ---------------------------------------------------------

        from app.conversation.states.order_name import OrderNameState

        return Transition(
            OrderNameState(),
            (
                f"Great! You selected *{text}*. 🛍️\n\n"
                "Please enter your name for the order."
            ),
            {
                "order_product": text,
                "selected_product": text,
                "unrecognized_count": 0,
            },
            metadata={
                "interactive": {
                    "type": "buttons",
                    "body": "Please enter your name for the order.",
                    "buttons": [
                        {
                            "id": "main_menu",
                            "title": "Main Menu",
                        }
                    ],
                }
            },
        )