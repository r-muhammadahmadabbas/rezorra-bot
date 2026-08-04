"""CategoryBrowseState - browse the catalog by category (Jazz-style list).

Flow:
    Main Menu ('Browse by Category') ──► CategoryBrowseState
        Customer taps a category row ──► SearchResultsState (category-scoped search)
        Customer types free text        ──► ProductDiscoveryState (treated as a query)
        Back / Main Menu / 0            ──► MainMenuState
        Escalation keyword              ──► HandoffState (with search context)

Categories come from data.ACTIVE.categories (Supabase categories table, falling
back to the seed list). The list is capped at 10 rows per WhatsApp's cap.
"""
from __future__ import annotations

from app import data
from app.conversation.state import State
from app.conversation.states import STUCK_THRESHOLD
from app.conversation.transition import Transition

PAGE_SIZE = 3

BACK_COMMANDS = {"menu", "main menu", "main_menu", "back", "0"}


def category_list_payload(header: str = "", body: str = "") -> dict:
    """Build a native list of categories."""
    rows = [
        {"id": c, "title": c, "description": ""}
        for c in data.ACTIVE.categories
    ]
    if not rows:
        rows = [{"id": "no_categories", "title": "No categories yet", "description": ""}]
    return {
        "type": "list",
        "header": header or "Browse by Category",
        "body": body or "Pick a category:",
        "button_label": "Categories",
        "rows": rows,
    }


def category_transition(next_state: State | None = None) -> Transition:
    return Transition(
        next_state=next_state,
        reply_text="Pick a category below:",
        context_updates={"unrecognized_count": 0},
        metadata={"interactive": category_list_payload()},
    )


def _category_for(text: str) -> str | None:
    lowered = text.lower()
    for c in data.ACTIVE.categories:
        if c.lower() == lowered:
            return c
    return None


class CategoryBrowseState(State):
    """Shows a tappable category list. A tap runs a category-scoped search."""

    def handle(self, context, message: str) -> Transition:
        text = str(message).strip()
        text_lower = text.lower()

        # Back / Main Menu
        if text_lower in BACK_COMMANDS:
            from app.conversation.states.main_menu import MainMenuState, menu_transition
            return menu_transition(next_state=MainMenuState(), context=context)

        # Escalation keyword -> handoff with search context
        if data.is_escalation(text_lower):
            from app.conversation.states.product_discovery import _handoff_with_context
            return _handoff_with_context(context)

        # Tapped a category name (exact, case-insensitive) -> scoped search
        match = _category_for(text)
        if match:
            from app.conversation.states.product_discovery import _run_search
            # Empty query + category filter lists the whole category.
            return _run_search("", context, category=match)

        # Empty input -> re-show the category list
        if not text:
            return category_transition()

        # Anything else is free text describing a product -> normal search
        from app.conversation.states.product_discovery import _run_search
        context.unrecognized_count = 0
        return _run_search(text, context)
