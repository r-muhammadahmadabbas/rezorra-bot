"""Collect a free-text product request and run Dev 2's ranked search."""

from app import data
from app.conversation.state import State
from app.conversation.states.main_menu import MainMenuState, content_transition, menu_transition


class SearchQueryState(State):
    """Search for products or return the user to the main menu."""

    def handle(self, context, message):
        """Return the next transition for a product search query."""
        query = str(message).strip()
        command = query.lower()

        if not query:
            return content_transition(
                "Tell me what you want. For example: blue T-shirt without a collar.",
                next_state=SearchQueryState(),
            )

        if command in {"menu", "main menu", "main_menu", "start", "hi", "hello"}:
            return menu_transition(next_state=MainMenuState())

        from app.conversation.states.search_results import (
            RESULTS_PAGE_SIZE,
            search_results_transition,
        )

        page = data.search_products(query, limit=RESULTS_PAGE_SIZE)
        if page.no_match:
            return content_transition(
                "I couldn't find a close enough match. Please describe the item "
                "another way, including its colour, style or occasion.",
                next_state=SearchQueryState(),
            )

        return search_results_transition(context, page)
