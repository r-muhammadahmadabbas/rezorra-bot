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


RESHOW = {
    "menu",
    "main menu",
    "main_menu",
    "back",
    "0",
    "hi",
    "hello",
    "start",
    "salam",
    "asalam o alaikum",
}

RESET = {"unrecognized_count": 0}

# Standard navigation button so the user is never stuck on a screen.
# Tapping it returns "main_menu" which RESHOW handles -> native list again.
MAIN_MENU_BUTTON = {
    "id": "main_menu",
    "title": "Main Menu",
}


# -------------------------------------------------------------------
# Handoff-only intent detection (Dev 4)
#
# These topics must NEVER be answered by the bot or the LLM.
# Any match goes straight to a human with the full chat history.
# -------------------------------------------------------------------

_HANDOFF_KEYWORD_MAP: dict[str, set[str]] = {
    "order_tracking": {
        "track", "tracking", "where is my order", "where is my parcel",
        "order status", "order track", "dispatch", "shipped", "parcel",
        "delivery status", "order kahan", "kahan hai", "mera order",
        "order ka status", "mera parcel",
    },
    "warranty_returns": {
        "return", "exchange", "refund", "warranty", "damaged",
        "defective", "wrong item", "wrong product", "wapas",
        "wapas karna", "replace", "replacement", "broken", "torn",
    },
    "courier": {
        "courier", "leopards", "tcs", "trax", "postex", "bluex",
        "m&p", "delivery company", "which courier", "courier number",
    },
    "payment": {
        "payment", "online payment", "credit card", "bank transfer",
        "pay online", "easypaisa", "jazzcash", "payment method",
        "verify order", "final confirmation", "payment confirm",
    },
}

_HANDOFF_REPLIES: dict[str, str] = {
    "order_tracking": (
        "For order tracking, let me connect you to a team member "
        "who can check your status directly. They'll reply here shortly."
    ),
    "warranty_returns": (
        "For returns and exchanges, let me connect you to a team member. "
        "They'll guide you through the process."
    ),
    "courier": (
        "For courier-related questions, let me connect you to a team member "
        "who can help. They'll reply here shortly."
    ),
    "payment": (
        "For payment and order verification, let me connect you to a team "
        "member. They'll reply here shortly."
    ),
    "general": (
        "Let me connect you to a team member who can help you directly. "
        "They'll reply here shortly."
    ),
}


def _detect_handoff_intent(text: str, reasons: tuple[str, ...] | None = None) -> str | None:
    """Return the handoff reason if the text matches a handoff-only topic.

    `reasons` limits the scan to a subset (used to order handoff checks
    around the FAQ match, so policy questions still get FAQ answers).
    """
    targets = reasons or tuple(_HANDOFF_KEYWORD_MAP)
    for reason in targets:
        if any(kw in text for kw in _HANDOFF_KEYWORD_MAP[reason]):
            return reason
    return None


def _handoff_with_history(
    context,
    reason: str,
    trigger_message: str = "",
) -> Transition:
    """Transition to HandoffState with the full chat transcript attached.

    The 'handoff_context' key in metadata is read by Dev 1's agent
    dashboard to give the human agent full visibility of the conversation.
    """
    from app.conversation.states.handoff import HandoffState

    reply = _HANDOFF_REPLIES.get(reason, _HANDOFF_REPLIES["general"])

    return Transition(
        HandoffState(),
        reply,
        dict(RESET),
        metadata={
            "handoff_context": {
                "reason": reason,
                "trigger_message": trigger_message,
                "chat_history": list(context.chat_history),
            },
        },
    )


def _ai_fallback_or_handoff(context, message: str) -> Transition:
    """Last step before giving up: ask the LLM.

    - LLM answers normally      -> bot sends the answer directly
    - LLM detects a *sensitive* intent (tracking/warranty/courier/
      payment)                  -> straight to a human with history
    - LLM cannot help (general) -> the gentle stuck-retry ladder:
      re-prompt with the menu, and only hand off after repeated
      failures (same escalation contract the rest of the bot uses).
    """
    from app.llm_fallback import ask_llm

    response = ask_llm(message, history=context.chat_history)

    if response.startswith("[HANDOFF:"):
        # Extract reason between "[HANDOFF:" and "]"
        reason = response[9:].rstrip("]")

        # A named sensitive intent from the LLM still goes straight to
        # a human - strict-handoff guarantee, never fabricated answers.
        if reason in _HANDOFF_KEYWORD_MAP:
            return _handoff_with_history(
                context,
                reason=reason,
                trigger_message=message,
            )

        # Unknown/off-topic: never drop the customer on the first miss.
        # Re-prompt with the menu; escalate only after the threshold,
        # exactly like the pre-AI behavior other states rely on.
        return _stuck_or_retry(
            context,
            "Sorry, I didn't get that.",
        )

    # LLM answered successfully — send it with a Main Menu button.
    return content_transition(response)


def menu_list_payload(header: str = "", body: str = "") -> dict:
    """Build the interactive-list payload for the main menu.

    The handler (Dev 1 layer) reads metadata["interactive"] and calls
    send_list(). Row ids are the canonical intents so a tap returns e.g.
    "price", which menu_intent_for() routes back here.

    Rows deliberately have NO description because WhatsApp echoes the
    tapped row back into the chat. Without a description the echo is
    cleaner.
    """

    rows = [
        {
            "id": m.intent,
            "title": m.label,
            "description": "",
        }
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
    """Show a RESUME hint when a previous search exists."""

    if context is not None and context.session_data.get("search_query"):
        return "Type RESUME to return to your last search."

    return ""


def menu_transition(
    header: str = "",
    next_state: State | None = None,
    context=None,
) -> Transition:
    """Return a transition that displays the native main menu."""

    resume_hint = _resume_hint(context)

    # Text fallback for tests/mock sender.
    reply_text = data.format_main_menu(header)

    # Native WhatsApp list.
    payload = menu_list_payload(header)

    if resume_hint:
        reply_text = f"{reply_text}\n\n{resume_hint}"
        payload = {
            **payload,
            "body": f"{payload['body']}\n\n{resume_hint}",
        }

    return Transition(
        next_state=next_state,
        reply_text=reply_text,
        context_updates=dict(RESET),
        metadata={
            "interactive": payload,
        },
    )


# -------------------------------------------------------------------
# RESUME command
# -------------------------------------------------------------------

RESUME_REPLY = "Returning to your last search..."

NO_PREVIOUS_SEARCH_REPLY = (
    "You don't have a previous search. "
    "Please search for a product first."
)


def resume_transition(context) -> Transition:
    """Handle the RESUME command."""

    query = context.session_data.get("search_query")
    category = context.session_data.get("search_category")

    if not query:
        return Transition(
            None,
            NO_PREVIOUS_SEARCH_REPLY,
            {"unrecognized_count": 0},
        )

    # Re-fetch live products so price/stock stay fresh.
    from app import data as _data

    results = _data.search_products(
        query,
        offset=0,
        limit=3,
        category=category,
    )

    if not results:
        return Transition(
            None,
            (
                f'Your previous search for "*{query}*" '
                "has no matching products now. "
                "Please try a new search."
            ),
            {
                "unrecognized_count": 0,
                "search_query": None,
                "search_offset": 0,
            },
        )

    has_more = bool(
        _data.search_products(
            query,
            offset=len(results),
            limit=1,
            category=category,
        )
    )

    from app.conversation.states.search_results import (
        SearchResultsState,
        page_cards_payload,
        _format_page,
    )

    reply = _format_page(
        results,
        query,
        start_num=1,
    )

    if not has_more:
        reply += "\n\n✅ That's all the products matching your search."

    updates = {
        "unrecognized_count": 0,
        "search_query": query,
        "search_offset": len(results),
    }

    if category:
        updates["search_category"] = category

    return Transition(
        SearchResultsState(),
        reply,
        updates,
        metadata={
            "interactive": page_cards_payload(
                results,
                has_more,
            )
        },
    )


# -------------------------------------------------------------------
# Content transition
# -------------------------------------------------------------------

def content_transition(
    reply_text: str,
    next_state: State | None = None,
    buttons: list[dict] | None = None,
) -> Transition:
    """Return a plain answer with navigation buttons."""

    nav_buttons = (
        buttons
        if buttons is not None
        else [MAIN_MENU_BUTTON]
    )

    return Transition(
        next_state=next_state,
        reply_text=reply_text,
        context_updates=dict(RESET),
        metadata={
            "interactive": {
                "type": "buttons",
                "body": reply_text,
                "buttons": nav_buttons,
            }
        },
    )


# -------------------------------------------------------------------
# Route menu text
# -------------------------------------------------------------------

def route_menu_text(text: str) -> Transition | None:
    """Route a menu selection by number or intent."""

    item = (
        data.menu_item_for(text)
        or data.menu_intent_for(text)
    )

    if not item:
        return None

    return _route_intent(item.intent)


# -------------------------------------------------------------------
# Main Menu State
# -------------------------------------------------------------------

class MainMenuState(State):

    def handle(
        self,
        context,
        message: str,
    ) -> Transition:

        text = str(message).strip()
        text_lower = text.lower()

        # ---------------------------------------------------------
        # RESUME
        # ---------------------------------------------------------

        if text_lower == "resume":
            return resume_transition(context)

        # ---------------------------------------------------------
        # Show menu again
        # ---------------------------------------------------------

        if not text_lower or text_lower in RESHOW:
            return menu_transition(
                context=context
            )

        # ---------------------------------------------------------
        # Native list tap or typed number
        # ---------------------------------------------------------

        routed = route_menu_text(text_lower)

        if routed:
            return routed

        # ---------------------------------------------------------
        # Handoff-only intents - case-specific topics the FAQ must
        # never answer (order tracking, courier). Detected BEFORE
        # the FAQ match so "where is my order" can never get a
        # canned location/COD reply.
        # ---------------------------------------------------------

        handoff_reason = _detect_handoff_intent(
            text_lower,
            reasons=("order_tracking", "courier"),
        )
        if handoff_reason:
            return _handoff_with_history(
                context,
                reason=handoff_reason,
                trigger_message=text,
            )

        # ---------------------------------------------------------
        # Direct FAQ question
        # ---------------------------------------------------------

        faq = data.match_faq(text_lower)

        if faq:
            return content_transition(
                faq.answer
                + "\n\nAsk another question anytime."
            )

        # ---------------------------------------------------------
        # Warranty/returns and payment intents come AFTER the FAQ so
        # general policy questions ("what is your return policy?",
        # "do you support COD?") are still answered from the FAQ.
        # Only case-specific requests (refunds, damaged items,
        # online payment) reach the handoff path.
        # ---------------------------------------------------------

        handoff_reason = _detect_handoff_intent(
            text_lower,
            reasons=("warranty_returns", "payment"),
        )
        if handoff_reason:
            return _handoff_with_history(
                context,
                reason=handoff_reason,
                trigger_message=text,
            )

        # ---------------------------------------------------------
        # AI Fallback — last step before human handoff.
        # Passes the message to Gemini (or the keyword classifier
        # if no API key is set). If the LLM cannot answer, it
        # returns a [HANDOFF] signal and we route to a human.
        # ---------------------------------------------------------

        return _ai_fallback_or_handoff(context, text)


# -------------------------------------------------------------------
# Intent Routing
# -------------------------------------------------------------------

def _route_intent(intent: str) -> Transition:

    # ---------------------------------------------------------
    # Delivery
    # ---------------------------------------------------------

    if intent == "delivery":
        return content_transition(
            data.delivery_answer()
        )

    # ---------------------------------------------------------
    # Product Recommendation / Search
    # ---------------------------------------------------------

    if intent == "recommendation":

        from app.conversation.states.product_discovery import (
            ProductDiscoveryState,
        )

        return content_transition(
            (
                "Tell me what you're looking for! 🛍️\n\n"
                "Describe it in your own words - for example:\n"
                '"blue lawn suit", "silk shirt", '
                '"cotton kurti", "eid dress"'
            ),
            next_state=ProductDiscoveryState(),
        )

    # ---------------------------------------------------------
    # FAQ
    # ---------------------------------------------------------

    if intent == "faq":

        from app.conversation.states.faq import FAQState

        return content_transition(
            (
                "Sure - type your question. "
                'For example: "delivery charges", '
                '"COD", "return policy" or '
                '"where are you located".'
            ),
            next_state=FAQState(),
        )

    # ---------------------------------------------------------
    # Category Browse
    # ---------------------------------------------------------

    if intent == "category":

        from app.conversation.states.category_browse import (
            CategoryBrowseState,
            category_transition,
        )

        return category_transition(
            next_state=CategoryBrowseState()
        )

    # ---------------------------------------------------------
    # PLACE AN ORDER
    #
    # IMPORTANT:
    # Previously this went to HandoffState().
    #
    # Now it starts the guided order flow:
    #
    # OrderProductState
    #       ↓
    # OrderNameState
    #       ↓
    # OrderAddressState
    #       ↓
    # OrderSummaryState
    #       ↓
    # OrderConfirmationState
    # ---------------------------------------------------------

    if intent == "order":

        from app.conversation.states.order_product import (
            OrderProductState,
        )

        return content_transition(
            (
                "Great! Let's place your order. 🛍️\n\n"
                "Which product would you like to order?"
            ),
            next_state=OrderProductState(),
        )

    # ---------------------------------------------------------
    # Human Agent
    # ---------------------------------------------------------

    if intent == "agent":

        from app.conversation.states.handoff import (
            HandoffState,
        )

        return content_transition(
            (
                "Connecting you to a team member - "
                "they will reply here shortly."
            ),
            next_state=HandoffState(),
        )

    # ---------------------------------------------------------
    # Unknown intent
    # ---------------------------------------------------------

    return menu_transition()


# -------------------------------------------------------------------
# Stuck / Retry
# -------------------------------------------------------------------

def _stuck_or_retry(
    context,
    prefix: str,
) -> Transition:
    """Increment the stuck counter.

    Once the threshold is crossed, hand off to a human with the
    full chat history attached so the agent has full context.
    """
    count = context.unrecognized_count + 1

    # After threshold -> human handoff with full history.
    if count >= STUCK_THRESHOLD:
        return _handoff_with_history(
            context,
            reason="stuck",
        )

    resume_hint = _resume_hint(context)

    reply_text = (
        f"{prefix}\n\n"
        + data.format_main_menu()
    )

    payload = menu_list_payload(
        body=f"{prefix} What would you like to do?"
    )

    if resume_hint:
        reply_text = (
            f"{reply_text}\n\n"
            f"{resume_hint}"
        )

        payload = {
            **payload,
            "body": (
                f"{payload['body']}\n\n"
                f"{resume_hint}"
            ),
        }

    return Transition(
        None,
        reply_text,
        {
            "unrecognized_count": count
        },
        metadata={
            "interactive": payload
        },
    )