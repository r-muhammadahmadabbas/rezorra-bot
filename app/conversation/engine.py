"""StateMachineEngine - coordinates one conversation turn.

Dev 3 responsibility:
- Ask the current state to handle the message.
- Apply the returned Transition.
- Update Context.
- Track the customer's WhatsApp messaging-window activity.

No state-specific business logic belongs here.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.conversation.context import Context
from app.conversation.transition import Transition


class StateMachineEngine:
    def __init__(self, context: Context) -> None:
        self.context = context

    def process_message(self, message: str) -> Transition:
        # ---------------------------------------------------------
        # 1. Record the customer's message in the transcript
        # ---------------------------------------------------------

        self.context.chat_history.append({
            "role": "customer",
            "text": message,
        })

        # ---------------------------------------------------------
        # 2. Get current state
        # ---------------------------------------------------------

        current_state = self.context.current_state

        # ---------------------------------------------------------
        # 3. Let the state process the message
        # ---------------------------------------------------------

        transition = current_state.handle(
            self.context,
            message,
        )

        # ---------------------------------------------------------
        # 4. Move to next state
        # ---------------------------------------------------------

        if transition.next_state is not None:
            self.context.current_state = transition.next_state

        # ---------------------------------------------------------
        # 5. Apply Context updates
        # ---------------------------------------------------------

        for key, value in transition.context_updates.items():

            # Normal Context dataclass field
            if key in self.context.__dataclass_fields__:
                setattr(
                    self.context,
                    key,
                    value,
                )

            # Journey-specific temporary data
            else:
                self.context.session_data[key] = value

        # ---------------------------------------------------------
        # 6. Record the bot's reply in the transcript
        # ---------------------------------------------------------

        if transition.reply_text:
            self.context.chat_history.append({
                "role": "bot",
                "text": transition.reply_text,
            })

        # Cap to 30 entries (15 full turns) to keep RAM flat.
        if len(self.context.chat_history) > 30:
            self.context.chat_history = self.context.chat_history[-30:]

        # ---------------------------------------------------------
        # 7. Customer interaction starts / refreshes
        #    the WhatsApp customer-service window.
        # ---------------------------------------------------------

        self._record_customer_activity()

        # ---------------------------------------------------------
        # 8. Return complete Transition
        #
        # The handler can use:
        # - reply_text
        # - metadata
        # - next_state
        # ---------------------------------------------------------

        return transition

    def _record_customer_activity(self) -> None:
        """Record the time of the customer's latest interaction.

        This is intentionally kept simple here.

        The separate window engine will later decide whether the
        24-hour messaging window is still valid.
        """

        now = datetime.now(timezone.utc).isoformat()

        self.context.last_customer_message_at = now
        self.context.whatsapp_window_started_at = now
