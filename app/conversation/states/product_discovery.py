"""ProductDiscoveryState - customer-facing product search flow.

── DEV 4 (Hasnat) ──────────────────────────────────────────────────────────────
This state owns WHAT THE CUSTOMER EXPERIENCES during the product discovery journey.
It does NOT own the search algorithm (Dev 2) or the WhatsApp UI rendering (Dev 1).

Flow:
    1. Bot asks: "Tell me what you want."
    2. Customer types a free-text description (e.g. "blue lawn suit").
    3. This state calls data.search_products(query) to get the top 3 matches.
    4. Results are formatted as plain text cards (Dev 1 will replace this with
       native WhatsApp image cards once their sender is ready).
    5. If there are more results, a "Show More" option is offered.
    6. If no matches are found OR customer types "show more" with no more results,
       the bot prompts to refine OR hands off (if stuck).

Integration points (fill in when teammates finish):
    • Dev 2: Replace data.search_products() body with the real pgvector search.
              The signature stays the same — no changes needed here.
    • Dev 1: Replace _format_product_card() with a call to the real sender
              that fires WhatsApp image messages.
    • Dev 3: Context fields `search_query` and `search_offset` are written here.
             If Dev 3 adds navigation history, this state will benefit for free.
────────────────────────────────────────────────────────────────────────────────
"""
from __future__ import annotations

from app import data
from app.conversation.state import State
from app.conversation.states import STUCK_THRESHOLD
from app.conversation.transition import Transition

# How many products to show per batch (matches the manager's requirement of 3-5)
PAGE_SIZE = 3

# Keywords the customer can type to ask for the next batch of results
SHOW_MORE_TRIGGERS = {"more", "show more", "next", "aur", "aur dikhao", "aur batao"}

# Keywords to go back to the main menu
BACK_TRIGGERS = {"menu", "main menu", "back", "wapas", "0"}

RESET = {"unrecognized_count": 0}


class ProductDiscoveryState(State):
    """Asks the customer what they want, runs the search, and pages through results.

    Context fields this state reads and writes:
        search_query  (str | None)  — the customer's last search query
        search_offset (int)         — how many results have already been shown
        unrecognized_count (int)    — stuck counter (Dev 3's engine resets this)
    """

    def handle(self, context, message: str) -> Transition:
        text = str(message).strip()
        text_lower = text.lower()

        # --- Back / Main Menu ---
        if text_lower in BACK_TRIGGERS:
            from app.conversation.states.main_menu import MainMenuState
            return Transition(
                MainMenuState(),
                data.format_main_menu("Back to the main menu."),
                {**RESET, "search_query": None, "search_offset": 0},
            )

        # --- Escalation keywords (human handoff requested) ---
        if data.is_escalation(text_lower):
            from app.conversation.states.handoff import HandoffState
            return Transition(
                HandoffState(),
                "Connecting you to a team member right away. They'll reply here shortly.",
                {**RESET, "search_query": None, "search_offset": 0},
            )

        # --- "Show More" — continue existing search ---
        if text_lower in SHOW_MORE_TRIGGERS:
            query = _get_search_query(context)
            if not query:
                # No active search — treat like a fresh empty message
                return _ask_what_they_want()
            offset = _get_search_offset(context)
            return _run_search(query, offset, context)

        # --- Empty message ---
        if not text:
            return _ask_what_they_want()

        # --- New search query from the customer ---
        # Reset offset to 0 for a fresh search
        return _run_search(text, 0, context)


# ── Helpers ───────────────────────────────────────────────────────────────────

def _ask_what_they_want() -> Transition:
    """Entry prompt — used when the state is first entered or the message is empty."""
    return Transition(
        None,
        "Tell me what you're looking for! 🛍️\n\n"
        "Describe it in your own words — for example:\n"
        "\"blue lawn suit\", \"silk shirt\", \"cotton trouser\", \"embroidered kurti\"",
        RESET,
        metadata={"buttons": [{"id": "menu", "title": "Main Menu"}]}
    )


def _run_search(query: str, offset: int, context) -> Transition:
    """Run data.search_products(), format the results, and build a Transition."""
    results = data.search_products(query, offset=offset, limit=PAGE_SIZE)

    if not results:
        if offset == 0:
            # First search, zero results — ask them to refine
            return _no_results_response(context, query)
        else:
            # "Show More" but nothing left — tell them politely
            return Transition(
                None,
                "That's all the matching products I could find! 😊\n\n"
                "Try a different description, or type MENU to go back.",
                {**RESET, "search_query": query, "search_offset": offset},
            )

    # We have results — format them
    next_offset = offset + len(results)
    has_more = len(data.search_products(query, offset=next_offset, limit=1)) > 0

    reply = _format_results(results, query, offset)

    if has_more:
        buttons = [
            {"id": "show_more", "title": "Show More"},
            {"id": "menu", "title": "Main Menu"}
        ]
    else:
        reply += "\n\n✅ These are all the matching products."
        buttons = [{"id": "menu", "title": "Main Menu"}]

    return Transition(
        None,
        reply,
        {**RESET, "search_query": query, "search_offset": next_offset},
        metadata={"buttons": buttons}
    )


def _no_results_response(context, query: str) -> Transition:
    """Handle the 'no match' outcome — prompt to refine or trigger handoff if stuck."""
    count = context.unrecognized_count + 1
    if count >= STUCK_THRESHOLD:
        from app.conversation.states.handoff import HandoffState
        return Transition(
            HandoffState(),
            "I'm having trouble finding what you need. Let me connect you to a "
            "team member who can help directly.",
            {**RESET, "search_query": None, "search_offset": 0},
        )
    return Transition(
        None,
        f"I couldn't find a product matching *\"{query}\"*. 🤔\n\n"
        "Try a different description — for example:\n"
        "\"lawn suit\", \"cotton shirt\", \"silk kurti\"",
        {"unrecognized_count": count, "search_query": None, "search_offset": 0},
        metadata={"buttons": [{"id": "menu", "title": "Main Menu"}]}
    )


def _format_results(products: list, query: str, offset: int) -> str:
    """Format a list of Product objects as plain-text cards.

    ── DEV 1 integration note ───────────────────────────────────────────────────
    Replace the body of this function with a call to Dev 1's sender once the
    WhatsApp image-card sender is ready.  The call should look something like:

        await sender.send_product_cards(user_id, products)

    For now this returns a plain-text string that the Transition carries as
    reply_text — the engine sends it as a normal WhatsApp text message.
    ─────────────────────────────────────────────────────────────────────────────
    """
    start = offset + 1
    lines = [f"Here are the products matching *\"{query}\"*:\n"]
    for i, product in enumerate(products, start=start):
        sizes = ", ".join(product.sizes) if product.sizes else "N/A"
        stock_label = "🔴 Low stock" if product.stock <= 10 else "🟢 In stock"
        lines.append(
            f"*{i}. {product.name}*\n"
            f"   💰 Price: Rs. {int(product.price)}\n"
            f"   📏 Sizes: {sizes}\n"
            f"   {stock_label}\n"
        )
    return "\n".join(lines)


def _get_search_query(context) -> str | None:
    """Safely read search_query from the context's session_data or direct attribute."""
    # Try direct attribute first (if Dev 3 adds it to Context dataclass)
    if hasattr(context, "search_query"):
        return context.search_query
    # Fallback to session_data dict
    return context.session_data.get("search_query")


def _get_search_offset(context) -> int:
    """Safely read search_offset from the context."""
    if hasattr(context, "search_offset"):
        return context.search_offset or 0
    return context.session_data.get("search_offset", 0)
