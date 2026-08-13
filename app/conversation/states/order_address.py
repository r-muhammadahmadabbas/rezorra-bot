"""Guided order flow: delivery address state.

Dev 1 (Muhammad Ahmad Abbas) owns the WhatsApp-native order capture.
Dev 2 wired the COD summary + confirmation_pending event at the end of this
step — that wiring is preserved.

Finalized 2-attempt ladder (never blocks, never auto-handoffs):
    Attempt 1: free text + lenient check
        valid   → save, show COD summary, move to confirmation
        invalid → re-ask with hint (attempts = 1)
    Attempt 2: re-ask, simpler wording + full template hint (attempts = 2)
    Cap: accept anyway + flag `needs_review` + honest message, move on

The courier needs the *typed* deliverable address, so there is no location-pin
fallback. Flags travel with the order so the human verifying every COD order
can fix a questionable address in one glance.
"""
from __future__ import annotations

from datetime import datetime, timezone

from app.conversation.state import State
from app.conversation.transition import Transition
from app.conversation.validation import (
    log_validation_failure,
    validate_address,
)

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
        # Empty input → gentle re-prompt (never counts)
        # ---------------------------------------------------------

        if not text:
            return _ask_address(
                "Please enter your complete delivery address "
                "so we can continue with your order."
            )

        # ---------------------------------------------------------
        # Attempt 1: lenient validation
        # ---------------------------------------------------------

        if validate_address(text):
            return _accept_address(context, text)

        log_validation_failure(
            "address", text, "invalid_address", context.customer_phone
        )

        attempts = context.order_address_attempts

        # ---------------------------------------------------------
        # Attempt 1 failure: re-ask with a clear hint.
        # ---------------------------------------------------------

        if attempts == 0:
            hint = (
                "Sorry, that doesn't look like a complete address. 🤔\n\n"
                "Please include your house/plot, street, area and city, "
                "for example:\n\"House 12, Street 4, Gulberg III, Lahore\"."
            )
            return Transition(
                None,
                hint,
                {"order_address_attempts": 1},
                metadata={"interactive": {
                    "type": "buttons",
                    "body": hint,
                    "buttons": [{"id": "main_menu", "title": "Main Menu"}],
                }},
            )

        # ---------------------------------------------------------
        # Attempt 2: simpler wording + a full address template hint
        # ---------------------------------------------------------

        if attempts == 1:
            hint2 = (
                "I still couldn't read that as an address. 🤔\n\n"
                "Write it like this:\n"
                "\"House 12, Street 4, Gulberg III, Lahore\" — "
                "house/plot, street, area and city."
            )
            return Transition(
                None,
                hint2,
                {"order_address_attempts": 2},
                metadata={"interactive": {
                    "type": "buttons",
                    "body": hint2,
                    "buttons": [{"id": "main_menu", "title": "Main Menu"}],
                }},
            )

        # ---------------------------------------------------------
        # Cap (2 failures): accept-with-flag, never block or hand off
        # ---------------------------------------------------------

        return _accept_address(context, text, flag=True)


# -------------------------------------------------------------------
# Helpers
# -------------------------------------------------------------------

def _ask_address(body: str) -> Transition:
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


def _accept_address(
    context,
    address: str,
    flag: bool = False,
) -> Transition:
    """Save the address, show the COD summary, move to confirmation.

    Dev 2's confirmation wiring lives on the happy path: order_status=pending,
    confirmation_pending_at + whatsapp_window timestamps, reminder flags reset,
    and an `order_event` the broadcast layer persists.
    """
    from app.conversation.states.order_confirmation import (
        OrderConfirmationState,
    )

    review = list(context.order_needs_review or [])
    if flag and "address" not in review:
        review.append("address")

    now = datetime.now(timezone.utc).isoformat()
    product = context.order_product or "Not provided"
    name = context.order_name or context.customer_name or "Not provided"

    summary = (
        "🛒 *COD Order Summary*\n\n"
        f"*Product:* {product}\n"
        f"*Name:* {name}\n"
        f"*Delivery Address:* {address}\n"
        "*Payment:* Cash on Delivery\n\n"
        "Are these details correct?"
    )

    # Honest cap message so a flagged address is never silently accepted.
    if flag:
        summary = (
            "We'll confirm your exact address with you shortly. 📍\n\n"
            + summary
        )

    return Transition(
        OrderConfirmationState(),
        summary,
        {
            "order_address": address,
            "order_status": "pending",
            "confirmation_pending_at": now,
            "whatsapp_window_started_at": now,
            "reminder_2h_sent": False,
            "reminder_20h_sent": False,
            "order_address_attempts": 0,
            "order_needs_review": review,
            "unrecognized_count": 0,
        },
        metadata={
            "interactive": {
                "type": "buttons",
                "body": summary,
                "buttons": [
                    {"id": "confirm_order", "title": "Yes, Confirm"},
                    {"id": "cancel_order", "title": "No, Cancel"},
                    {"id": "main_menu", "title": "Main Menu"},
                ],
            },
            "order_event": {
                "event": "confirmation_pending",
                "pending_at": now,
                "needs_review": list(review),
            },
        },
    )