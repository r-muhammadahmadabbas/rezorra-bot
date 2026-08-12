"""Guided order flow: customer name state.

Dev 1 (Muhammad Ahmad Abbas) owns the WhatsApp-native order capture.

Finalized 2-attempt ladder (never blocks, never auto-handoffs):
    Attempt 1: free text + lenient check
        valid   → save, move to address
        invalid → re-ask with hint (attempts = 1)
    Attempt 2: confirmation echo — "Is your name 'X'?"
        [Yes, use it]  → accept the echoed value, move on
        [No, retype]   → re-ask once more
        (any) invalid  → accept-with-flag, move on (cap reached)

When a field is accepted-with-flag, the value is saved to Context and
marked in `order_needs_review` so the human verifying the COD order can
fix it in one glance. The customer is never blocked or handed off.
"""
from __future__ import annotations

from app.conversation.state import State
from app.conversation.transition import Transition
from app.conversation.validation import (
    log_validation_failure,
    validate_name,
)

MAIN_MENU_TRIGGERS = {
    "menu",
    "main menu",
    "main_menu",
    "back",
    "wapas",
    "0",
}

# Echo-confirm answer buttons: the tap id comes back as the message.
ECHO_YES_ID = "echo_yes"
ECHO_NO_ID = "echo_no"

# Free-text confirmations (typed "yes"/"haan" etc.)
ECHO_YES_TRIGGERS = {
    "yes", "y", "haan", "han", "ji", "theek hai", "confirm",
}
ECHO_NO_TRIGGERS = {
    "no", "n", "nahi", "nahin", "no thanks", "retype", "new",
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
        # Echo-confirm already pending (we asked "Is your name 'X'?")
        # ---------------------------------------------------------

        pending_echo = context.session_data.get("order_name_echo")

        if pending_echo:
            return self._handle_echo(
                context,
                pending_echo,
                text,
                text_lower,
            )

        # ---------------------------------------------------------
        # Empty input → gentle re-prompt (never counts)
        # ---------------------------------------------------------

        if not text:
            return _ask_name(
                "Please enter your name so we can continue with your order."
            )

        # ---------------------------------------------------------
        # Attempt 1: lenient validation
        # ---------------------------------------------------------

        if validate_name(text):
            return _accept_name(context, text)

        log_validation_failure(
            "name", text, "invalid_name", context.customer_phone
        )

        if context.order_name_attempts == 0:
            # First failure → re-ask with hint.
            hint = (
                "Sorry, that doesn't look like a name. 🤔\n\n"
                "Please enter your name using letters only "
                "(e.g. \"Ali Raza\", \"A. Khan\")."
            )
            return Transition(
                None,
                hint,
                {"order_name_attempts": 1},
                metadata={"interactive": {
                    "type": "buttons",
                    "body": hint,
                    "buttons": [{"id": "main_menu", "title": "Main Menu"}],
                }},
            )

        # ---------------------------------------------------------
        # Attempt 2 (cap): confirmation echo instead of re-asking
        # ---------------------------------------------------------

        context.session_data["order_name_echo"] = text

        return Transition(
            None,
            f"Is your name *{text}*?",
            {"order_name_attempts": 2},
            metadata={"interactive": {
                "type": "buttons",
                "body": f"Is your name \"{text}\"?",
                "buttons": [
                    {"id": ECHO_YES_ID, "title": "✅ Yes, use it"},
                    {"id": ECHO_NO_ID, "title": "✏️ No, retype"},
                ],
            }},
        )

    # -----------------------------------------------------------------
    # Echo-confirm continuation
    # -----------------------------------------------------------------

    def _handle_echo(
        self,
        context,
        pending_echo: str,
        text: str,
        text_lower: str,
    ) -> Transition:
        """Resolve the confirmation-echo turn: yes / retype / new input."""

        # Yes → accept the echoed value (it failed validation, so flag it).
        if text == ECHO_YES_ID or text_lower in ECHO_YES_TRIGGERS:
            return _accept_name(
                context,
                pending_echo,
                flag=True,
            )

        # No → drop the value, re-ask the free-text question once more.
        if text == ECHO_NO_ID or text_lower in ECHO_NO_TRIGGERS:
            context.session_data["order_name_echo"] = None
            body = (
                "Please enter your name again using letters only "
                "(e.g. \"Ali Raza\", \"A. Khan\")."
            )
            return Transition(
                None,
                body,
                {"order_name_attempts": 1},
                metadata={"interactive": {
                    "type": "buttons",
                    "body": body,
                    "buttons": [{"id": "main_menu", "title": "Main Menu"}],
                }},
            )

        # Anything else typed at the echo prompt: accept-with-flag if it is
        # still not a name, otherwise accept cleanly. Never loop forever.
        if validate_name(text):
            return _accept_name(context, text)

        log_validation_failure(
            "name", text, "invalid_name_after_echo", context.customer_phone
        )
        return _accept_name(context, text, flag=True)


# -------------------------------------------------------------------
# Helpers
# -------------------------------------------------------------------

def _ask_name(body: str) -> Transition:
    return Transition(
        None,
        body,
        {"unrecognized_count": 0},
        metadata={"interactive": {
            "type": "buttons",
            "body": body,
            "buttons": [{"id": "main_menu", "title": "Main Menu"}],
        }},
    )


def _accept_name(
    context,
    name: str,
    flag: bool = False,
) -> Transition:
    """Save the name, then move to the address step."""
    from app.conversation.states.order_address import OrderAddressState

    review = list(context.order_needs_review or [])
    if flag and "name" not in review:
        review.append("name")

    return Transition(
        OrderAddressState(),
        (
            f"Thanks, *{name}*! 😊\n\n"
            "Please enter your complete delivery address."
        ),
        {
            "order_name": name,
            "customer_name": name,
            "order_name_attempts": 0,
            "order_name_echo": None,
            "order_needs_review": review,
            "unrecognized_count": 0,
        },
        metadata={"interactive": {
            "type": "buttons",
            "body": "Please enter your complete delivery address.",
            "buttons": [{"id": "main_menu", "title": "Main Menu"}],
        }},
    )