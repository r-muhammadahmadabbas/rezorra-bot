"""HandoffState - a human is handling the chat; the bot is muted.

Reached by an explicit agent request, "place an order", or the stuck signal. To
avoid a dead-end in the prototype (there is no live agent answering yet), the
user can get the bot back easily: any menu number or greeting resumes it and
acts on the selection. Free text stays muted (that's what a human would answer).
"""
from __future__ import annotations

from app import data
from app.conversation.state import State
from app.conversation.transition import Transition

RESUME = {"menu", "main menu", "main_menu", "resume", "bot", "start", "back", "0",
          "hi", "hello", "salam", "asalam o alaikum"}


class HandoffState(State):
    def handle(self, context, message: str) -> Transition:
        text = str(message).strip().lower()
        from app.conversation.states.main_menu import MainMenuState, menu_transition, route_menu_text

        # A greeting / "menu" brings the bot back and shows the native menu.
        if text in RESUME:
            return menu_transition(header="Bot re-enabled.", next_state=MainMenuState())

        # A menu tap/number brings the bot back AND acts on that choice.
        routed = route_menu_text(text)
        if routed:
            if routed.next_state is None:      # a "stay in menu" answer
                routed.next_state = MainMenuState()
            return routed

        # Free text: try FAQ first (user might have a quick question while waiting).
        faq = data.match_faq(text)
        if faq:
            return Transition(None, faq.answer + "\n\nYou're still connected to our team.",
                              {"unrecognized_count": 0})

        # No FAQ match: stay muted, a human would reply here.
        return Transition(
            None,
            "You're connected to our team - someone will reply here shortly. "
            "(Use the Main Menu button to talk to the bot again.)",
            metadata={"interactive": {
                "type": "buttons",
                "body": "You're connected to our team - someone will reply here shortly.",
                "buttons": [{"id": "main_menu", "title": "Main Menu"}],
            }},
        )
