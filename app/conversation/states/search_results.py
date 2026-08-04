"""Paginated product search results with native navigation and image cards.

Dev 3 owns navigation, Dev 4 owns product-flow formatting, and Dev 2 provides
the ranked ``data.search_products(query, offset, limit)`` contract.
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
from app.conversation.states.product_discovery import (
    PAGE_SIZE,
    _BTN_MAIN_MENU,
    _BTN_SHOW_MORE,
    _BTN_BACK,
    _BTN_BROWSE_CATEGORY,
    _format_page,
    _format_range,
)

MAIN_MENU_COMMANDS = {"menu", "main menu", "main_menu", "0"}
SHOW_MORE_TRIGGERS = {
    "show more", "show_more", "more", "next", "aur", "aur dikhao", "aur batao",
}
BACK_TRIGGERS = {
    "back", "wapas", "try again", "new search", "search again", "dobara",
}


class SearchResultsState(State):
    """Handle pagination after ProductDiscoveryState displays page one."""

    def handle(self, context, message: str) -> Transition:
        text = str(message).strip()
        text_lower = text.lower()

        if text_lower in MAIN_MENU_COMMANDS:
            return menu_transition(next_state=MainMenuState(), context=context)

        if text_lower in BACK_TRIGGERS:
            from app.conversation.states.product_discovery import ProductDiscoveryState
            return content_transition(
                "Tell me what you're looking for! 🛍️\n\n"
                "Describe it in your own words — for example:\n"
                "\"blue lawn suit\", \"silk shirt\", \"cotton kurti\", \"eid dress\"",
                next_state=ProductDiscoveryState(),
                buttons=[_BTN_MAIN_MENU],
            )

        if text_lower in SHOW_MORE_TRIGGERS:
            return _next_page(context)

        # Anything non-empty is a genuine new search query, not a stuck input:
        # the user is describing a new product. Reset state and run it.
        if text:
            from app.conversation.states.product_discovery import _run_search
            context.unrecognized_count = 0
            return _run_search(text, context)

        # Empty input: re-prompt with the available navigation buttons only.
        query = context.session_data.get("search_query", "")
        offset = context.session_data.get("search_offset", 0)
        has_more = bool(
            data.search_products(query, offset=offset, limit=1)
        ) if query else False
        buttons = (
            [_BTN_SHOW_MORE, _BTN_MAIN_MENU]
            if has_more else [_BTN_BACK, _BTN_MAIN_MENU]
        )
        return Transition(
            None,
            "Use the buttons below, or type a new product name to start a fresh search.",
            {"unrecognized_count": context.unrecognized_count + 1},
            metadata={"interactive": {
                "type": "buttons",
                "body": "What would you like to do?",
                "buttons": buttons,
            }},
        )


def page_cards_payload(products: list, has_more: bool) -> dict:
    """Build one image card per product plus navigation buttons."""
    cards = []
    for product in products:
        url = product.url or (
            f"https://rezorra.com/search?q={product.name.replace(' ', '+')}"
        )
        sizes = ", ".join(product.sizes) if product.sizes else "N/A"
        colors = ", ".join(product.colors) if product.colors else ""
        stock_tag = "In stock" if product.stock > 0 else "Out of stock"
        caption_parts = [f"*{product.name}*"]
        if product.category:
            caption_parts.append(f"📂 {product.category}")
        if colors:
            caption_parts.append(f"🎨 Colors: {colors}")
        caption_parts.append(f"💰 Rs. {int(product.price)}")
        caption_parts.append(f"📏 Sizes: {sizes}")
        caption_parts.append(f"📦 {stock_tag} ({product.stock})")
        caption = "\n".join(caption_parts)
        cards.append({
            "image_url": product.image_url or "",
            "caption": caption,
            "link": url,
        })
    buttons = (
        [_BTN_SHOW_MORE, _BTN_MAIN_MENU]
        if has_more else [_BTN_MAIN_MENU]
    )
    return {"type": "cards", "cards": cards, "buttons": buttons}


def _next_page(context) -> Transition:
    """Fetch the next ranked page using the stored query and live catalog."""
    query = context.session_data.get("search_query")
    category = context.session_data.get("search_category")
    offset = context.session_data.get("search_offset", 0)

    if not query:
        from app.conversation.states.product_discovery import ProductDiscoveryState
        return content_transition(
            "Your search has expired. Tell me what you're looking for! 🛍️",
            next_state=ProductDiscoveryState(),
            buttons=[_BTN_BROWSE_CATEGORY, _BTN_MAIN_MENU],
        )

    results = data.search_products(query, offset=offset, limit=PAGE_SIZE, category=category)
    if not results:
        return content_transition(
            "✅ You've seen all matching products!\n\n"
            "Type a new product name to search again, or tap Main Menu.",
            buttons=[_BTN_BROWSE_CATEGORY, _BTN_MAIN_MENU],
        )

    has_more = bool(
        data.search_products(query, offset=offset + len(results), limit=1, category=category)
    )
    next_offset = offset + len(results)
    reply = _format_page(results, query, offset + 1)
    reply = _format_range(offset + 1, results, None) + reply
    if not has_more:
        reply += "\n\n✅ That's all the products matching your search."

    return Transition(
        SearchResultsState(),
        reply,
        {"unrecognized_count": 0, "search_offset": next_offset},
        metadata={"interactive": page_cards_payload(results, has_more)},
    )


def _format_page(products: list, query: str, start_num: int = 1) -> str:
    """Format a text fallback for clients that cannot render image cards."""
    lines = [f"Results for *\"{query}\"*:\n"]
    for index, product in enumerate(products, start=start_num):
        url = product.url or (
            f"https://rezorra.com/search?q={product.name.replace(' ', '+')}"
        )
        sizes = ", ".join(product.sizes) if product.sizes else "N/A"
        lines.append(
            f"*{index}. {product.name}*\n"
            f"   💰 Rs. {int(product.price)}\n"
            f"   📏 Sizes: {sizes}\n"
            f"   🔗 {url}\n"
        )
    return "\n".join(lines)
