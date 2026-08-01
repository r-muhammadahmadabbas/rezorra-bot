"""Display paginated product search results."""

from app import data
from app.conversation.state import State
from app.conversation.transition import Transition
from app.conversation.states.main_menu import MainMenuState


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


class SearchResultsState(State):
    """Display search results a page at a time."""

    def handle(self, context, message):
        """Return the next page of results or a navigation transition."""
        text = str(message).strip().lower()

        if text in MAIN_MENU_COMMANDS:
            return Transition(
                next_state=MainMenuState(),
                reply_text=data.format_main_menu(),
                context_updates={"unrecognized_count": 0},
            )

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
            return Transition(
                next_state=SearchResultsState(),
                reply_text=(
                    "Please type SHOW MORE to continue, BACK to search again, "
                    "or MENU for the main menu."
                ),
                context_updates={"unrecognized_count": 0},
            )

        page = search_results[results_offset : results_offset + RESULTS_PAGE_SIZE]
        new_offset = results_offset + len(page)
        context.session_data["results_offset"] = new_offset

        formatted_reply = "\n".join(str(product) for product in page)
        if new_offset < len(search_results):
            formatted_reply += (
                "\nType SHOW MORE to see more products."
                "\nType BACK to search again."
                "\nType MENU for the main menu."
            )
        else:
            formatted_reply += (
                "\nNo more matching products found."
                "\nType BACK to search again."
                "\nType MENU for the main menu."
            )

        return Transition(
            next_state=SearchResultsState(),
            reply_text=formatted_reply,
            context_updates={"unrecognized_count": 0},
        )
