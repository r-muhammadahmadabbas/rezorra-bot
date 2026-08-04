"""MainMenuState - routes the native menu (by intent) and free-text questions.

Menu content comes from app.data (DB-backed). The menu is rendered as a native
WhatsApp list (tappable rows, Jazz-style): each row's `id` is the option's
canonical intent, so tapping it comes back as that intent string and we route
on it. Typed numbers still work for backwards compatibility. Unrecognised input
increments the stuck counter and, past the threshold, hands off.
"""
from __future__ import annotations

from app import data
from app.conversation.state import State
from app.conversation.states import STUCK_THRESHOLD
from app.conversation.transition import Transition

RESHOW = {"menu", "main menu", "main_menu", "back", "0", "hi", "hello", "start",
          "salam", "asalam o alaikum"}
RESET = {"unrecognized_count": 0}

# Standard navigation button so the user is never stuck on a screen.
# Tapping it returns "main_menu" which RESHOW handles -> native list again.
MAIN_MENU_BUTTON = {"id": "main_menu", "title": "Main Menu"}


def menu_list_payload(header: str = "", body: str = "") -> dict:
    """Build the interactive-list payload for the main menu.

    The handler (Dev 1 layer) reads `metadata["interactive"]` and calls
    `send_list()`. Row ids are the canonical intents so a tap returns e.g.
    "price", which `menu_intent_for()` routes back here. `body` can override
    the default prompt (e.g. to lead with an apology on a stuck retry).

    Rows deliberately have NO description: WhatsApp echoes the tapped row
    (title + description) back into the chat as the user's message, and a
    description makes that echo noisy ("Sizes / Find your size and fit").
    Without it the echo is just the option name.
    """
    rows = [
        {"id": m.intent, "title": m.label, "description": ""}
        for m in data.ACTIVE.menu
    ]
    return {
        "type": "list",
        "header": header or "Rezorra",
        "body": body or "What would you like to do?",
        "button_label": "Menu",
        "rows": rows,
    }


def _resume_hint(context) -> str:
    """"Type RESUME..." hint line, shown only when a previous search exists."""
    if context is not None and context.session_data.get("search_query"):
        return "Type RESUME to return to your last search."
    return ""


def menu_transition(header: str = "", next_state: State | None = None, context=None) -> Transition:
    """A transition whose reply is a native list menu.

    When `context` is supplied and a previous search is on record
    (context.session_data["search_query"]), a RESUME hint is appended to
    both the text fallback and the native list body.
    """
    resume_hint = _resume_hint(context)
    reply_text = data.format_main_menu(header)  # text fallback for tests/mock
    payload = menu_list_payload(header)
    if resume_hint:
        reply_text = f"{reply_text}\n\n{resume_hint}"
        payload = {**payload, "body": f"{payload['body']}\n\n{resume_hint}"}
    return Transition(
        next_state=next_state,
        reply_text=reply_text,
        context_updates=dict(RESET),
        metadata={"interactive": payload},
    )


# --- RESUME command (shared by MainMenuState and HandoffState) ---

RESUME_REPLY = "Returning to your last search..."
NO_PREVIOUS_SEARCH_REPLY = "You don't have a previous search. Please search for a product first."


def resume_transition(context) -> Transition:
    """Handle the 'resume' command.

    Re-runs the stored query from offset 0 so the customer sees fresh results
    (price/stock may have changed since their last session). If no query is
    stored, stays in the current state and explains why.

    Lead: 'if you keep [search data], give a back to your last search option
    so it's actually reachable.'
    """
    query = context.session_data.get("search_query")
    category = context.session_data.get("search_category")
    if not query:
        return Transition(
            None,
            NO_PREVIOUS_SEARCH_REPLY,
            {"unrecognized_count": 0},
        )

    # Re-fetch live: price/stock must be fresh
    from app import data as _data
    results = _data.search_products(query, offset=0, limit=3, category=category)
    if not results:
        return Transition(
            None,
            f"Your previous search for \"*{query}*\" has no matching products now. "
            "Please try a new search.",
            {"unrecognized_count": 0,
             "search_query": None, "search_offset": 0},
        )

    has_more = bool(_data.search_products(query, offset=len(results), limit=1, category=category))
    from app.conversation.states.search_results import (
        SearchResultsState,
        page_cards_payload,
        _format_page,
    )
    reply = _format_page(results, query, start_num=1)
    if not has_more:
        reply += "\n\n\u2705 That's all the products matching your search."

    updates = {"unrecognized_count": 0,
               "search_query": query, "search_offset": len(results)}
    if category:
        updates["search_category"] = category
    return Transition(
        SearchResultsState(),
        reply,
        updates,
        metadata={"interactive": page_cards_payload(results, has_more)},
    )


def content_transition(reply_text: str, next_state: State | None = None,
                       buttons: list[dict] | None = None) -> Transition:
    """A plain answer that also carries navigation buttons (e.g. Main Menu).

    Every content screen ends with tappable buttons so the user can move on
    without scrolling up to the menu list. Tapping a button returns its `id`
    (e.g. "main_menu"), which the state machine's RESHOW/back handling routes.
    """
    nav_buttons = buttons if buttons is not None else [MAIN_MENU_BUTTON]
    return Transition(
        next_state=next_state,
        reply_text=reply_text,
        context_updates=dict(RESET),
        metadata={"interactive": {
            "type": "buttons",
            "body": reply_text,
            "buttons": nav_buttons,
        }},
    )


def route_menu_text(text: str) -> Transition | None:
    """Route a menu selection (number or intent) or None if it's not one.

    Shared by GreetingState and HandoffState so every entry point treats
    native list taps and typed numbers the same way.
    """
    item = data.menu_item_for(text) or data.menu_intent_for(text)
    if not item:
        return None
    return _route_intent(item.intent)


class MainMenuState(State):
    def handle(self, context, message: str) -> Transition:
        text = str(message).strip().lower()

        # RESUME: jump back into an in-progress product search, if any.
        if text == "resume":
            return resume_transition(context)

        # Empty/whitespace or a greeting: just (re)show the menu, don't count it
        # against the stuck-handoff threshold.
        if not text or text in RESHOW:
            return menu_transition(context=context)

        # Native list tap or typed number -> route by the option's intent.
        routed = route_menu_text(text)
        if routed:
            return routed

        # Not a menu selection - maybe a direct question.
        faq = data.match_faq(text)
        if faq:
            return content_transition(faq.answer + "\n\nAsk another question anytime.")

        return _stuck_or_retry(context, "Sorry, I didn't get that.")


def _route_intent(intent: str) -> Transition:
    # Week 2: price/sizes/stock text-dumps removed per Lead instruction.
    # All product discovery now flows through ProductDiscoveryState.
    if intent == "delivery":
        return content_transition(data.delivery_answer())
    if intent == "recommendation":
        from app.conversation.states.product_discovery import ProductDiscoveryState
        return content_transition(
            "Tell me what you're looking for! 🛍️\n\n"
            "Describe it in your own words — for example:\n"
            "\"blue lawn suit\", \"silk shirt\", \"cotton kurti\", \"eid dress\"",
            next_state=ProductDiscoveryState(),
        )
    if intent == "faq":
        from app.conversation.states.faq import FAQState
        return content_transition(
            "Sure - type your question. For example: \"delivery charges\", "
            "\"COD\", \"return policy\" or \"where are you located\".",
            next_state=FAQState(),
        )
    if intent == "category":
        from app.conversation.states.category_browse import (
            CategoryBrowseState,
            category_transition,
        )
        return category_transition(next_state=CategoryBrowseState())
    if intent == "order":
        from app.conversation.states.handoff import HandoffState
        return content_transition(
            "Great! To place your order our team will take your details here. "
            "Connecting you to a team member now.",
            next_state=HandoffState(),
        )
    if intent == "agent":
        from app.conversation.states.handoff import HandoffState
        return content_transition(
            "Connecting you to a team member - they will reply here shortly.",
            next_state=HandoffState(),
        )
    # Unknown intent - just re-show the menu.
    return menu_transition()


def _stuck_or_retry(context, prefix: str) -> Transition:
    count = context.unrecognized_count + 1
    if count >= STUCK_THRESHOLD:
        from app.conversation.states.handoff import HandoffState
        return Transition(
            HandoffState(),
            "It looks like I'm having trouble helping. Let me connect you to a "
            "team member - they'll reply here shortly.",
            dict(RESET),
        )
    resume_hint = _resume_hint(context)
    reply_text = f"{prefix}\n\n" + data.format_main_menu()
    payload = menu_list_payload(body=f"{prefix} What would you like to do?")
    if resume_hint:
        reply_text = f"{reply_text}\n\n{resume_hint}"
        payload = {**payload, "body": f"{payload['body']}\n\n{resume_hint}"}
    return Transition(
        None,
        reply_text,
        {"unrecognized_count": count},
        metadata={"interactive": payload},
    )
