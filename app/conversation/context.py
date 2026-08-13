"""Context - one user's conversation memory.

Dev 3 owns the conversation state and order-flow memory.

This Context stores:
- Customer information
- Product/search information
- Guided order information
- WhatsApp messaging-window information
- Reminder tracking
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from app.conversation.state import State


@dataclass
class Context:
    """Memory for one customer's conversation."""

    current_state: "State"

    # -------------------------------------------------------------
    # Customer information
    # -------------------------------------------------------------

    customer_name: str | None = None
    customer_phone: str | None = None
    language: str = "English"

    # -------------------------------------------------------------
    # Product / search information
    # -------------------------------------------------------------

    selected_category: str | None = None
    selected_product: str | None = None

    # -------------------------------------------------------------
    # Guided order information
    # -------------------------------------------------------------

    order_product: str | None = None
    order_name: str | None = None
    order_address: str | None = None
    order_status: str | None = None

    # -------------------------------------------------------------
    # WhatsApp messaging window
    # -------------------------------------------------------------

    # Time when the customer/order entered the pending
    # confirmation stage.
    #
    # Stored as an ISO-8601 UTC timestamp.
    confirmation_pending_at: str | None = None

    # Last time the customer sent a message.
    #
    # This can be used by the messaging-window engine to determine
    # whether the WhatsApp customer-service window is still open.
    last_customer_message_at: str | None = None

    # Time when the current WhatsApp messaging window started.
    whatsapp_window_started_at: str | None = None

    # -------------------------------------------------------------
    # Reminder tracking
    # -------------------------------------------------------------

    # Prevent the reminder scheduler from sending the same
    # reminder repeatedly.
    reminder_2h_sent: bool = False
    reminder_20h_sent: bool = False

    # -------------------------------------------------------------
    # Conversation error / stuck tracking
    # -------------------------------------------------------------

    # How many messages in a row we failed to understand.
    #
    # When this crosses the configured threshold the bot can
    # hand off to a human.
    #
    # Reset to 0 whenever the customer gives understood input.
    unrecognized_count: int = 0

    # -------------------------------------------------------------
    # Chat history (Dev 4)
    #
    # A rolling transcript of the conversation.  Every customer
    # message and every bot reply is appended here by the engine.
    # Capped at 30 entries (15 full turns) to keep RAM usage flat.
    #
    # Shape of each entry:
    #   {"role": "customer" | "bot", "text": str}
    #
    # Used by:
    #   - LLM fallback  (gives the AI recent context)
    #   - Human handoff (attaches the transcript to the agent view)
    # -------------------------------------------------------------

    chat_history: list = field(default_factory=list)

    # -------------------------------------------------------------
    # Additional temporary/session information
    # -------------------------------------------------------------

    session_data: dict[str, Any] = field(
        default_factory=dict
    )