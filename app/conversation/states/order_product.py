"""Guided order flow: product selection state.

Dev 1 (Muhammad Ahmad Abbas) owns the WhatsApp-native order capture.

Flow (finalized design):
    Main Menu ("Place an order") ──► OrderProductState
        Customer types a product description
            ├─ Search matches → native list of matching products → tap one
            ├─ No matches ────────► gentle re-prompt (non-catalog fallback
            │                       is deferred until the PM spec lands)
            └─ Back / Main Menu ──► MainMenuState

The product step reuses the existing search stack (data.search_products), so
the customer sees the same relevant products they already know from discovery,
and selects simply by tapping a native WhatsApp list row.
"""
from __future__ import annotations

from app import data
from app.conversation.state import State
from app.conversation.transition import Transition
from app.conversation.validation import log_validation_failure

MAIN_MENU_TRIGGERS = {
    "menu",
    "main menu",
    "main_menu",
    "back",
    "wapas",
    "0",
}

# WhatsApp list messages support up to 10 rows; show the top matches.
SEARCH_LIMIT = 5


def _option_key(product) -> str:
    """Stable row id for a product offered in the selection list."""
    return product.id or product.name


def _option_name_key(product) -> str:
    """Normalized product name for tap matching.

    Accepts both catalog product objects and the plain strings stored in
    `order_product_options` (which is what handle() actually passes here).
    """
    if isinstance(product, str):
        return product.strip().lower()
    return str(product.name).strip().lower()


class OrderProductState(State):
    """Collect the product the customer wants to order (search → tap)."""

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
        # Empty input → gentle re-prompt (never counts, never advances)
        # ---------------------------------------------------------

        if not text:
            return _ask_product()

        # ---------------------------------------------------------
        # Tap on a product we offered → save it, move to name step
        # ---------------------------------------------------------

        options = context.session_data.get("order_product_options") or {}
        for key, name in options.items():
            if text == key or text_lower == _option_name_key(name):
                return _accept_product(
                    context,
                    product_name=name,
                    selected_id=text,
                )

        # ---------------------------------------------------------
        # Anything else → reuse the existing search stack
        # ---------------------------------------------------------

        results = data.search_products(
            text,
            offset=0,
            limit=SEARCH_LIMIT,
        )

        if results:
            return _offer_matches(context, results)

        log_validation_failure(
            "product", text, "no_search_match", context.customer_phone
        )
        return _no_match(text)


# -------------------------------------------------------------------
# Helpers
# -------------------------------------------------------------------

def _ask_product() -> Transition:
    """Re-ask the single product question (gentle, no counting)."""
    body = "Which product would you like to order? 🛍️"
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


def _offer_matches(context, results) -> Transition:
    """Store the candidates and show a native list to select one from."""
    options = {}
    rows = []
    for product in results:
        key = _option_key(product)
        options[key] = product.name
        rows.append({
            "id": key,
            "title": str(product.name)[:24],
            "description": f"Rs. {int(product.price)}",
        })

    body = (
        "Here are matching products — tap the one you'd like to order 👇"
    )
    return Transition(
        None,
        body,
        {
            "unrecognized_count": 0,
            "order_product_options": options,
        },
        metadata={"interactive": {
            "type": "list",
            "body": body,
            "button_label": "Select",
            "rows": rows,
        }},
    )


def _no_match(query: str) -> Transition:
    """No catalog match → re-prompt (fallback for non-catalog items is
    deferred until the PM spec, so we never invent a product or hand off)."""
    body = (
        f"I couldn't find a product matching *\"{query}\"*. 🤔\n\n"
        "Try describing it differently, for example:\n"
        "\"lawn suit\", \"cotton shirt\", \"embroidered kurti\""
    )
    return Transition(
        None,
        body,
        {"unrecognized_count": 0},
        metadata={"interactive": {
            "type": "buttons",
            "body": f"No results for \"{query}\". Try a different name.",
            "buttons": [{"id": "main_menu", "title": "Main Menu"}],
        }},
    )


def _accept_product(context, product_name: str, selected_id: str) -> Transition:
    """Tap accepted → store the canonical catalog name, reset the form."""
    from app.conversation.states.order_name import OrderNameState

    return Transition(
        OrderNameState(),
        f"Great! You selected *{product_name}*. 🛍️\n\n"
        "Please enter your name for the order.",
        {
            "order_product": product_name,
            "selected_product": product_name,
            "order_product_options": None,
            # Fresh form: reset per-field ladders and review flags.
            "order_name_attempts": 0,
            "order_address_attempts": 0,
            "order_needs_review": [],
            "unrecognized_count": 0,
        },
        metadata={"interactive": {
            "type": "buttons",
            "body": "Please enter your name for the order.",
            "buttons": [{"id": "main_menu", "title": "Main Menu"}],
        }},
    )