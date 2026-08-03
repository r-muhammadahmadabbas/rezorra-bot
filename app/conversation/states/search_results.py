"""Display paginated product search results."""

from app.conversation.state import State
from app.conversation.transition import Transition
from app.conversation.states.main_menu import MainMenuState, menu_transition


RESULTS_PAGE_SIZE = 5

MAIN_MENU_COMMANDS = {
    "menu",
    "main menu",
    "start",
    "hi",
    "hello",
}

BACK_COMMAND = "back"
SHOW_MORE_COMMAND = "show more"


def _page_reply(page: list, has_more: bool) -> str:
    """Format a page of results plus the navigation footer."""
    reply = "\n".join(str(product) for product in page)
    if has_more:
        reply += (
            "\nType SHOW MORE to see more products."
            "\nType BACK to search again."
            "\nType MENU for the main menu."
        )
    else:
        reply += (
            "\nNo more matching products found."
            "\nType BACK to search again."
            "\nType MENU for the main menu."
        )
    return reply


class SearchResultsState(State):
    """Display search results a page at a time."""

    def handle(self, context, message):
        """Return the next page of results or a navigation transition."""
        text = str(message).strip().lower()

        if text in MAIN_MENU_COMMANDS:
            return menu_transition(context=context, next_state=MainMenuState())

        if text == BACK_COMMAND:
            from app.conversation.states.search_query import SearchQueryState

            return Transition(
                next_state=SearchQueryState(),
                reply_text="Please type the name of the product you're looking for.",
                context_updates={"unrecognized_count": 0},
            )

        search_results = context.session_data.get("search_results", [])

        if not search_results:
            return Transition(
                next_state=MainMenuState(),
                reply_text="Your previous search has expired. Please start again.",
                context_updates={"unrecognized_count": 0},
            )

        results_offset = context.session_data.get("results_offset", 0)

        if results_offset != 0 and text != SHOW_MORE_COMMAND:
            # Re-entering mid-pagination (e.g. via RESUME) - show the current
            # page again instead of just asking for SHOW MORE.
            current_page = search_results[max(0, results_offset - RESULTS_PAGE_SIZE):results_offset]
            return Transition(
                next_state=SearchResultsState(),
                reply_text=_page_reply(current_page, results_offset < len(search_results)),
                context_updates={"unrecognized_count": 0},
            )

        page = search_results[results_offset : results_offset + RESULTS_PAGE_SIZE]
        new_offset = results_offset + len(page)
        context.session_data["results_offset"] = new_offset

        return Transition(
            next_state=SearchResultsState(),
            reply_text=_page_reply(page, new_offset < len(search_results)),
            context_updates={"unrecognized_count": 0},
        )