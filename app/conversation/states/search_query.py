"""Handle product search queries."""

from app import data
from app.conversation.state import State
from app.conversation.transition import Transition
from app.conversation.states.main_menu import MainMenuState


class SearchQueryState(State):
    """Search for products or return the user to the main menu."""

    def handle(self, context, message):
        """Return the next transition for a product search query."""
        text = str(message).strip().lower()

        if not text:
            return Transition(
                next_state=SearchQueryState(),
                reply_text="Please type a product name.",
                context_updates={"unrecognized_count": 0},
            )

        if text in {"menu", "main menu", "start", "hi", "hello"}:
            return Transition(
                next_state=MainMenuState(),
                reply_text=data.format_main_menu(),
                context_updates={"unrecognized_count": 0},
            )

        results = data.search_products(text)

        if not results:
            return Transition(
                next_state=SearchQueryState(),
                reply_text=(
                    "Sorry, I couldn't find any matching products. "
                    "Please try another product name."
                ),
                context_updates={"unrecognized_count": 0},
            )

        context.session_data["search_results"] = results
        context.session_data["results_offset"] = 0
        context.session_data["search_query"] = text

        from app.conversation.states.search_results import SearchResultsState

        return Transition(
            next_state=SearchResultsState(),
            reply_text="",
            context_updates={"unrecognized_count": 0},
        )
