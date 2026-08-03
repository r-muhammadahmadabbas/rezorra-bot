"""GreetingState - the first turn. Welcomes the user and shows the native menu."""
from __future__ import annotations

from app.conversation.state import State
from app.conversation.transition import Transition


class GreetingState(State):
    def handle(self, context, message: str) -> Transition:
        from app.conversation.states.main_menu import MainMenuState, menu_transition, route_menu_text

        text = str(message).strip().lower()

        # If the user immediately taps a menu row (or types a number), route
        # directly instead of showing the welcome message first.
        routed = route_menu_text(text)
        if routed:
            if routed.next_state is None:
                routed.next_state = MainMenuState()
            return routed

        name = f" {context.customer_name}" if context.customer_name else ""
        header = f"Welcome to Rezorra{name}! Your online clothing store."
        return Transition(
            next_state=MainMenuState(),
            reply_text=header,
            metadata={"interactive": _welcome_list(header)},
        )


def _welcome_list(header: str) -> dict:
    """Native list for the first turn - same menu, welcome message as body."""
    from app.conversation.states.main_menu import menu_list_payload
    return menu_list_payload(
        header="Rezorra",
        body=f"{header}\n\nWhat would you like to do?",
    )
