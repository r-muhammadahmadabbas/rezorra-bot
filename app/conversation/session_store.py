"""
Per-user session store.

Keeps one Context per WhatsApp number so the bot remembers where each user is
mid-conversation.

In-memory is fine for the prototype (the PM said so); this is the seam where
Dev 4's persisted BotSession (Supabase) plugs in later.
"""

from __future__ import annotations

from app.conversation.context import Context
from app.conversation.states.greeting import GreetingState


# All active user sessions.
_sessions: dict[str, Context] = {}


def get_or_create(user_id: str) -> Context:
    """
    Return the existing Context for a user.

    If the user does not have a session yet, create one starting
    from GreetingState.
    """

    ctx = _sessions.get(user_id)

    if ctx is None:
        ctx = Context(
            current_state=GreetingState(),
            customer_phone=user_id,
        )

        _sessions[user_id] = ctx

    return ctx


def get(user_id: str) -> Context | None:
    """
    Return an existing session without creating a new one.

    Used by the reminder scheduler when it needs to access
    a specific customer's session.
    """

    return _sessions.get(user_id)


def get_all() -> dict[str, Context]:
    """
    Return all active customer sessions.

    The reminder runner uses this to check which customers
    currently have orders that may need reminders.
    """

    return _sessions


def reset(user_id: str) -> None:
    """
    Delete a user's current session.
    """

    _sessions.pop(user_id, None)