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

RESUME = {
    "menu",
    "main menu",
    "main_menu",
    "bot",
    "start",
    "back",
    "0",
    "hi",
    "hello",
    "salam",
    "asalam o alaikum",
}

# NOTE: "resume" is intentionally NOT in RESUME.
# It is handled separately and returns the user to the previous search.


class HandoffState(State):
    def handle(self, context, message: str) -> Transition:
        text = str(message).strip().lower()

        from app.conversation.states.main_menu import (
            MainMenuState,
            menu_transition,
            resume_transition,
            route_menu_text,
        )

        # Resume previous search
        if text == "resume":
            return resume_transition(context)

        # Return to bot + show menu
        if text in RESUME:
            return menu_transition(
                header="Bot re-enabled.",
                next_state=MainMenuState(),
                context=context,
            )

        # Menu selection
        routed = route_menu_text(text)
        if routed:
            if routed.next_state is None:
                routed.next_state = MainMenuState()
            return routed

        # FAQ while waiting
        faq = data.match_faq(text)
        if faq:
            return Transition(
                None,
                faq.answer + "\n\nYou're still connected to our team.",
                {"unrecognized_count": 0},
            )

        # Stay muted
        return Transition(
            None,
            "You're connected to our team - someone will reply here shortly. "
            "(Use the Main Menu button to talk to the bot again.)",
            {"unrecognized_count": 0},
            metadata={
                "interactive": {
                    "type": "buttons",
                    "body": "You're connected to our team - someone will reply here shortly.",
                    "buttons": [
                        {
                            "id": "main_menu",
                            "title": "Main Menu",
                        }
                    ],
                }
            },
        )