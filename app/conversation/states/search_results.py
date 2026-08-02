"""Display and paginate Dev 2's ranked product-search results."""
from __future__ import annotations

from app import data
from app.conversation.state import State
from app.conversation.transition import Transition
from app.product_search import ProductMatch, SearchPage


RESULTS_PAGE_SIZE = 3

MAIN_MENU_COMMANDS = {
    "menu", "main menu", "main_menu", "start", "hi", "hello",
}
BACK_COMMANDS = {"back", "nav_back"}
SHOW_MORE_COMMANDS = {"show more", "show_more"}


def _product_payload(match: ProductMatch) -> dict:
    product = match.product
    return {
        "id": product.id or "",
        "name": product.name,
        "price": product.price,
        "image_url": product.image_url,
        "product_url": product.product_url,
        "score": round(match.score, 4),
    }


def _format_results(page: SearchPage) -> str:
    lines = ["Here are the closest matches:"]
    for number, match in enumerate(page.results, 1):
        product = match.product
        lines.append(f"\n{number}. *{product.name[:80]}*")
        lines.append(f"Rs. {int(product.price):,}")
        if product.product_url:
            # Keep the interactive body below WhatsApp's 1,024-character cap.
            lines.append(product.product_url[:200])
    return "\n".join(lines)


def _navigation_buttons(page: SearchPage) -> list[dict]:
    buttons = []
    if page.has_more:
        buttons.append({"id": "show_more", "title": "Show More"})
    buttons.extend([
        {"id": "back", "title": "Back"},
        {"id": "main_menu", "title": "Main Menu"},
    ])
    return buttons


def _clear_search(context) -> None:
    for key in ("search_query", "search_results", "search_next_offset", "search_total_matches"):
        context.session_data.pop(key, None)


def search_results_transition(context, page: SearchPage) -> Transition:
    """Persist one result page and render it with tappable navigation."""
    context.session_data["search_query"] = page.query
    context.session_data["search_results"] = page.results
    context.session_data["search_next_offset"] = page.next_offset
    context.session_data["search_total_matches"] = page.total_matches

    reply = _format_results(page)
    if not page.has_more:
        reply += "\n\nNo more close matches are available."

    return Transition(
        next_state=SearchResultsState(),
        reply_text=reply,
        context_updates={"unrecognized_count": 0},
        metadata={
            "products": [_product_payload(match) for match in page.results],
            "interactive": {
                "type": "buttons",
                "body": reply,
                "buttons": _navigation_buttons(page),
            },
        },
    )


class SearchResultsState(State):
    """Continue, restart or leave the active product search."""

    def handle(self, context, message):
        command = str(message).strip().lower()

        if command in MAIN_MENU_COMMANDS:
            from app.conversation.states.main_menu import MainMenuState, menu_transition
            _clear_search(context)
            return menu_transition(next_state=MainMenuState())

        if command in BACK_COMMANDS:
            from app.conversation.states.main_menu import content_transition
            from app.conversation.states.search_query import SearchQueryState
            _clear_search(context)
            return content_transition(
                "Tell me what you want to search for.",
                next_state=SearchQueryState(),
            )

        if command in SHOW_MORE_COMMANDS:
            query = context.session_data.get("search_query", "")
            next_offset = context.session_data.get("search_next_offset")
            if not query or next_offset is None:
                from app.conversation.states.main_menu import content_transition
                return content_transition(
                    "There are no more close matches. You can search again or return to the menu.",
                    next_state=SearchResultsState(),
                    buttons=[
                        {"id": "back", "title": "Back"},
                        {"id": "main_menu", "title": "Main Menu"},
                    ],
                )

            page = data.search_products(
                query, offset=int(next_offset), limit=RESULTS_PAGE_SIZE
            )
            if not page.results:
                context.session_data["search_next_offset"] = None
                from app.conversation.states.main_menu import content_transition
                return content_transition(
                    "There are no more close matches. Try a new search or return to the menu.",
                    next_state=SearchResultsState(),
                    buttons=[
                        {"id": "back", "title": "Back"},
                        {"id": "main_menu", "title": "Main Menu"},
                    ],
                )
            return search_results_transition(context, page)

        from app.conversation.states.main_menu import content_transition
        return content_transition(
            "Use Show More for the next matches, Back for a new search, or Main Menu.",
            next_state=SearchResultsState(),
            buttons=[
                {"id": "show_more", "title": "Show More"},
                {"id": "back", "title": "Back"},
                {"id": "main_menu", "title": "Main Menu"},
            ],
        )
