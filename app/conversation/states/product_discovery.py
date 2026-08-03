"""ProductDiscoveryState - 'Tell me what you want' search entry state.

── Dev 4 (Hasnat) — owns this file entirely ────────────────────────────────────
This state is the entry point of the product discovery journey.

Flow:
    Main Menu ('Search for Clothes') ──► ProductDiscoveryState
        Customer types free-text query (e.g. 'blue lawn suit')
            ├─ Results found ──► SearchResultsState (first page shown immediately)
            ├─ No results ──────► Retry prompt (or handoff if stuck)
            ├─ Escalation ──────► HandoffState (with search context attached)
            └─ Back/Menu ───────► MainMenuState

Integration notes for teammates:
  ● Dev 2: Replace data.search_products() body with real pgvector/embedding search.
           The signature (query, offset, limit) → list[Product] stays the same.
  ● Dev 1: Replace _format_product_card() below with sender.send_image_card()
           once send_image() is added to the Sender interface.
  ● Dev 3: This state stores search_query + search_offset in session_data.
           Your resume_transition() in main_menu.py reads those keys.
────────────────────────────────────────────────────────────────────────────────
"""
from __future__ import annotations

from app import data
from app.conversation.state import State
from app.conversation.states import STUCK_THRESHOLD
from app.conversation.transition import Transition

PAGE_SIZE = 3   # Lead: 'show 3 to 5 items, not 30'

# Keywords that always return the user to the main menu
BACK_TRIGGERS = {"menu", "main menu", "main_menu", "back", "wapas", "0"}

RESET = {"unrecognized_count": 0}

# ── Nav button definitions (reused in several places) ────────────────────────
_BTN_MAIN_MENU = {"id": "main_menu",  "title": "Main Menu"}
_BTN_SHOW_MORE = {"id": "show_more",  "title": "Show More 👇"}


class ProductDiscoveryState(State):
    """Receives the customer's free-text query, runs the search, and hands
    the first page of results to SearchResultsState for paginated display."""

    def handle(self, context, message: str) -> Transition:
        text      = str(message).strip()
        text_lower = text.lower()

        # ── Back / Main Menu ────────────────────────────────────────────────
        if text_lower in BACK_TRIGGERS:
            from app.conversation.states.main_menu import MainMenuState, menu_transition
            return menu_transition(next_state=MainMenuState(), context=context)

        # ── Escalation keyword → handoff with search context ─────────────
        if data.is_escalation(text_lower):
            return _handoff_with_context(context)

        # ── Empty / whitespace message → re-ask ───────────────────────────
        if not text:
            return _ask_what_they_want()

        # ── Treat anything else as a new product search query ─────────────
        return _run_search(text, context)


# ── Private helpers ──────────────────────────────────────────────────────────

def _ask_what_they_want() -> Transition:
    """Prompt the customer to describe what they are looking for."""
    body = (
        "Tell me what you're looking for! 🛍️\n\n"
        "Describe it in your own words — for example:\n"
        "\"blue lawn suit\", \"silk shirt\", \"cotton kurti\", \"eid dress\""
    )
    return Transition(
        None,
        body,
        RESET,
        metadata={"interactive": {
            "type": "buttons",
            "body": body,
            "buttons": [_BTN_MAIN_MENU],
        }},
    )


def _run_search(query: str, context) -> Transition:
    """Run data.search_products(), format the first page, go to SearchResultsState."""
    results = data.search_products(query, offset=0, limit=PAGE_SIZE)

    if not results:
        return _no_results(query, context)

    # Peek ahead to see if there is a second page
    has_more = bool(data.search_products(query, offset=len(results), limit=1))
    next_offset = len(results)

    reply   = _format_page(results, query, start_num=1)
    buttons = [_BTN_SHOW_MORE, _BTN_MAIN_MENU] if has_more else [_BTN_MAIN_MENU]

    if not has_more:
        reply += "\n\n✅ That's all the products matching your search."

    from app.conversation.states.search_results import SearchResultsState
    return Transition(
        SearchResultsState(),
        reply,
        {
            **RESET,
            "search_query":  query,
            "search_offset": next_offset,
        },
        metadata={"interactive": {
            "type":    "buttons",
            "body":    reply[:1000],   # WhatsApp body cap: 1024 chars
            "buttons": buttons,
        }},
    )


def _no_results(query: str, context) -> Transition:
    """Zero matches — ask the customer to refine, or hand off if stuck."""
    count = context.unrecognized_count + 1
    if count >= STUCK_THRESHOLD:
        return _handoff_with_context(context, failed_query=query)

    body = (
        f"I couldn't find products matching *\"{query}\"*. 🤔\n\n"
        "Try describing it differently — for example:\n"
        "\"lawn suit\", \"cotton shirt\", \"embroidered kurti\""
    )
    return Transition(
        None,
        body,
        {"unrecognized_count": count,
         "search_query": None, "search_offset": 0},
        metadata={"interactive": {
            "type":    "buttons",
            "body":    f"No results for \"{query}\". Try a different description.",
            "buttons": [_BTN_MAIN_MENU],
        }},
    )


def _handoff_with_context(context, failed_query: str | None = None) -> Transition:
    """Escalate to a human agent and pass the search context so the agent
    knows exactly what the customer was looking for.

    ── Lead's instruction ───────────────────────────────────────────────────
    'On handoff, pass the query + results into the agent view — that context
    is the whole point of the handoff.'
    ─────────────────────────────────────────────────────────────────────────
    """
    from app.conversation.states.handoff import HandoffState

    query = failed_query or context.session_data.get("search_query")
    return Transition(
        HandoffState(),
        "Let me connect you to a team member who can help directly. "
        "They'll reply here shortly. 🙏",
        {**RESET, "search_query": query, "search_offset": 0},
        metadata={
            # Dev 1 / CRM: read this when building the agent dashboard view
            "handoff_context": {
                "search_query": query,
                "reason": "stuck_no_results" if failed_query else "escalation_keyword",
            },
        },
    )


def _format_page(products: list, query: str, start_num: int = 1) -> str:
    """Format a list of Product objects as plain-text cards.

    ── Dev 1 integration note ──────────────────────────────────────────────
    When Dev 1 adds send_image() to the Sender interface, replace each
    product block below with:

        sizes_text = ", ".join(product.sizes) if product.sizes else "N/A"
        await sender.send_image_card(
            user_id,
            image_url=product.image_url,
            caption=f'*{product.name}*\n💰 Rs. {int(product.price)}\n📏 Sizes: {sizes_text}',
            link=product.url,
        )

    Until then, this plain-text version keeps everything working end-to-end.
    ─────────────────────────────────────────────────────────────────────────
    """
    lines = [f"Here are products matching *\"{query}\"*:\n"]
    for i, product in enumerate(products, start=start_num):
        url = product.url or f"https://rezorra.com/search?q={product.name.replace(' ', '+')}"
        sizes = ", ".join(product.sizes) if product.sizes else "N/A"
        lines.append(
            f"*{i}. {product.name}*\n"
            f"   💰 Rs. {int(product.price)}\n"
            f"   📏 Sizes: {sizes}\n"
            f"   🔗 {url}\n"
        )
    return "\n".join(lines)
