"""FAQState - free-text question answering, backed by `app.data`.

Staying in this state between questions is what proves the bot 'remembers' where
the user is: they can ask several questions in a row without resetting to the
welcome. 'menu' returns to the main menu; repeated misses hand off. Every answer
carries a Main Menu button so the user is never stuck.
"""
from __future__ import annotations

from app import data
from app.conversation.state import State
from app.conversation.states import STUCK_THRESHOLD
from app.conversation.states.main_menu import content_transition
from app.conversation.transition import Transition

BACK_WORDS = {"menu", "main menu", "main_menu", "back", "0"}


class FAQState(State):
    def handle(self, context, message: str) -> Transition:
        text = str(message).strip().lower()

        if not text:
            return content_transition(
                "Please type your question, or use the Main Menu button below.")

        if text in BACK_WORDS:
            from app.conversation.states.main_menu import MainMenuState, menu_transition
            return menu_transition(header="Back to the menu.", next_state=MainMenuState())

        faq = data.match_faq(text)
        if faq:
            return content_transition(
                faq.answer + "\n\nAsk another question, or use the Main Menu button below.",
            )

        count = context.unrecognized_count + 1
        if count >= STUCK_THRESHOLD:
            from app.conversation.states.handoff import HandoffState
            return Transition(
                HandoffState(),
                "I couldn't find an answer to that. Let me connect you to a team "
                "member who can help.",
                {"unrecognized_count": 0},
            )
        # Keep the stuck counter moving: content_transition resets it, so we
        # build this one manually with the incremented count.
        return Transition(
            None,
            "I couldn't find that in our FAQs. Try rephrasing (e.g. \"delivery\", "
            "\"COD\", \"returns\"), or use the Main Menu button below.",
            {"unrecognized_count": count},
            metadata={"interactive": {
                "type": "buttons",
                "body": "I couldn't find that in our FAQs. Try rephrasing (e.g. "
                        "\"delivery\", \"COD\", \"returns\").",
                "buttons": [{"id": "main_menu", "title": "Main Menu"}],
            }},
        )
