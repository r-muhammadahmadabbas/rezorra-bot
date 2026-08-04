"""StateMachineEngine - coordinates one turn (Dev 3's design).

Asks the current state to handle the message, applies the Transition to the
Context, and returns the full Transition so the caller can read both the
reply text and any interactive-message metadata (Dev 1's native UI layer).
No business logic lives here.
"""
from __future__ import annotations

from app.conversation.context import Context
from app.conversation.transition import Transition


class StateMachineEngine:
    def __init__(self, context: Context) -> None:
        self.context = context

    def process_message(self, message: str) -> Transition:
        current_state = self.context.current_state
        transition = current_state.handle(self.context, message)

        if transition.next_state is not None:
            self.context.current_state = transition.next_state

        for key, value in transition.context_updates.items():
            # Dataclass fields (for example ``unrecognized_count``) belong on
            # Context itself. Journey-specific values are session memory: the
            # product flow publishes ``search_query`` and ``search_offset``
            # here, and navigation reads them back from ``session_data``.
            if key in self.context.__dataclass_fields__:
                setattr(self.context, key, value)
            else:
                self.context.session_data[key] = value

        return transition
