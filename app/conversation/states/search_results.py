"""SearchResultsState - paginated product search results display.

── Dev 3 (Zain) owns navigation logic │ Dev 4 (Hasnat) owns product formatting ──

This state is entered after ProductDiscoveryState runs the first search and
sends the first page. Every subsequent customer action (Show More / Back /
Main Menu) is handled here.

Session data keys (set by ProductDiscoveryState, read here):
    search_query  (str)  — the customer's original query
    search_offset (int)  — index of the NEXT result to fetch

Lead's rules enforced here:
  ● 3 products per page (PAGE_SIZE = 3)
  ● query + product IDs cached, live details re-fetched on every display
    (price/stock go stale — never cache full product objects)
  ● Main Menu button on every single screen
  ● Back returns to the search prompt, not the main menu
"""
from __future__ import annotations

from app import data
from app.conversation.state import State
from app.conversation.transition import Transition
from app.conversation.states.main_menu import (
    MainMenuState,
    content_transition,
    menu_transition,
)

PAGE_SIZE = 3

MAIN_MENU_COMMANDS = {"menu", "main menu", "main_menu", "0"}
SHOW_MORE_TRIGGERS = {"show more", "show_more", "more", "next",
                      "aur", "aur dikhao", "aur batao"}
BACK_TRIGGERS      = {"back", "wapas", "try again", "new search",
                      "search again", "dobara"}

_BTN_MAIN_MENU = {"id": "main_menu", "title": "Main Menu"}
_BTN_SHOW_MORE = {"id": "show_more", "title": "Show More 👇"}
_BTN_BACK      = {"id": "back",      "title": "Search Again"}


class SearchResultsState(State):
    """Handles pagination after the first page is displayed by ProductDiscoveryState."""

    def handle(self, context, message: str) -> Transition:
        text       = str(message).strip()
        text_lower = text.lower()

        # ── Main Menu ────────────────────────────────────────────────────
        if text_lower in MAIN_MENU_COMMANDS:
            return menu_transition(next_state=MainMenuState(), context=context)

        # ── Back → return to search prompt ───────────────────────────────
        if text_lower in BACK_TRIGGERS:
            from app.conversation.states.product_discovery import ProductDiscoveryState
            return content_transition(
                "Tell me what you're looking for! 🛍️\n\n"
                "Describe it in your own words — for example:\n"
                "\"blue lawn suit\", \"silk shirt\", \"cotton kurti\", \"eid dress\"",
                next_state=ProductDiscoveryState(),
                buttons=[_BTN_MAIN_MENU],
            )

        # ── Show More (button tap or text) ───────────────────────────────
        if text_lower in SHOW_MORE_TRIGGERS:
            return _next_page(context)

        # ── Unknown input — gently redirect to buttons ───────────────────
        query  = context.session_data.get("search_query", "")
        offset = context.session_data.get("search_offset", 0)
        has_more = bool(data.search_products(query, offset=offset, limit=1)) if query else False

        buttons = [_BTN_SHOW_MORE, _BTN_MAIN_MENU] if has_more else [_BTN_BACK, _BTN_MAIN_MENU]
        return Transition(
            None,
            "Use the buttons below, or type a new product name to start a fresh search.",
            {"unrecognized_count": context.unrecognized_count + 1},
            metadata={"interactive": {
                "type":    "buttons",
                "body":    "What would you like to do?",
                "buttons": buttons,
            }},
        )


# ── Helpers ──────────────────────────────────────────────────────────────────

def page_cards_payload(products: list, has_more: bool) -> dict:
    """Interactive 'cards' payload: one image card per product + nav buttons.

    Used by ProductDiscoveryState (first page), SearchResultsState (Show More)
    and MainMenuState (resume) so every product page looks identical.
    """
    cards = []
    for p in products:
        sizes = ", ".join(p.sizes) if p.sizes else "N/A"
        url = p.url or f"https://rezorra.com/search?q={p.name.replace(' ', '+')}"
        cards.append({
            "image_url": p.image_url or "",
            "caption": f"*{p.name}*\n💰 Rs. {int(p.price)}\n📏 Sizes: {sizes}",
            "link": url,
        })
    buttons = ([{"id": "show_more", "title": "Show More 👇"},
                {"id": "main_menu", "title": "Main Menu"}]
               if has_more else
               [{"id": "main_menu", "title": "Main Menu"}])
    return {"type": "cards", "cards": cards, "buttons": buttons}


def _next_page(context) -> Transition:
    """Fetch and display the next batch of results for the stored query.

    Re-fetches live from data.search_products() every time so price/stock
    are always fresh (Lead: 'don't cache full product details').
    """
    query  = context.session_data.get("search_query")
    offset = context.session_data.get("search_offset", 0)

    # Guard: no active search (e.g. session expired after restart)
    if not query:
        from app.conversation.states.product_discovery import ProductDiscoveryState
        return content_transition(
            "Your search has expired. Tell me what you're looking for! 🛍️",
            next_state=ProductDiscoveryState(),
            buttons=[_BTN_MAIN_MENU],
        )

    # Re-fetch live results at current offset
    results = data.search_products(query, offset=offset, limit=PAGE_SIZE)

    if not results:
        return content_transition(
            "✅ You've seen all matching products!\n\n"
            "Type a new product name to search again, or tap Main Menu.",
            buttons=[_BTN_MAIN_MENU],
        )

    has_more    = bool(data.search_products(query, offset=offset + len(results), limit=1))
    next_offset = offset + len(results)

    reply = _format_page(results, query, offset + 1)
    if not has_more:
        reply += "\n\n✅ That's all the products matching your search."

    return Transition(
        SearchResultsState(),
        reply,
        {"unrecognized_count": 0, "search_offset": next_offset},
        metadata={"interactive": page_cards_payload(results, has_more)},
    )


def _format_page(products: list, query: str, start_num: int = 1) -> str:
    """Format a batch of Product objects as plain-text cards.

    ── Dev 1 integration note ──────────────────────────────────────────────
    The Lead asked for 'each item as an image, with name, price, and a link
    to that product on the real website'. Once Dev 1 adds send_image() to
    the Sender interface, replace each product block below with:

        sizes_text = ", ".join(product.sizes) if product.sizes else "N/A"
        await sender.send_image_card(
            user_id,
            image_url = product.image_url,
            caption   = f'*{product.name}*\n💰 Rs. {int(product.price)}\n📏 Sizes: {sizes_text}',
            link      = product.url,
        )

    The product.url and image_url fields are populated from the DB.
    Until then, this plain-text version keeps the end-to-end flow working.
    ─────────────────────────────────────────────────────────────────────────
    """
    lines = [f"Results for *\"{query}\"*:\n"]
    for i, product in enumerate(products, start=start_num):
        url = (product.url
               or f"https://rezorra.com/search?q={product.name.replace(' ', '+')}")
        sizes = ", ".join(product.sizes) if product.sizes else "N/A"
        lines.append(
            f"*{i}. {product.name}*\n"
            f"   💰 Rs. {int(product.price)}\n"
            f"   📏 Sizes: {sizes}\n"
            f"   🔗 {url}\n"
        )
    return "\n".join(lines)