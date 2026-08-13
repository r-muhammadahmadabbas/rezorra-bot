"""
The integration bridge: Dev 1 connectivity <-> Dev 3 engine <-> Dev 2/4 data.

Flow for one message:
1. Load this user's Context (Dev 3 session memory).
2. Global escalation: an agent/human request from ANY state -> handoff.
3. Run the state machine for one turn (Dev 3 engine + states, using Dev 2/4 data).
4. Send the reply back through Dev 1's sender - as a native interactive
   message (list/buttons) when the transition asks for one, otherwise text.

Registering this handler is all it takes to wire the whole bot together.
"""

import logging

from app import data
from app.conversation.engine import StateMachineEngine
from app.conversation import session_store
from app.conversation.states.handoff import HandoffState
from app.conversation.transition import Transition
from app.router import on_message_received
from app.schemas import IncomingMessage
from app.senders.base import Button, Row, Sender
from app.order_management import process_order_event, record_customer_activity

log = logging.getLogger("rezorra.bot")


HANDOFF_REPLY = (
    "Connecting you to a team member - "
    "they will reply here shortly."
)


# ------------------------------------------------------------------
# Interactive payload helper
# ------------------------------------------------------------------

def _interactive_payload(transition: Transition) -> dict | None:
    """Read the optional interactive payload the state machine attached."""

    return (
        transition.metadata.get("interactive")
        if transition.metadata
        else None
    )


def _deferred_summary(transition: Transition) -> Transition:
    """Re-issue a confirmation_pending transition with a small save note.

    The COD summary + confirm/cancel buttons are preserved (this is Dev 1's
    deliverable - the customer always sees their full order before deciding).
    We only prepend an honest note that details are being saved, so the reply
    never claims more than what was durably persisted.
    """
    note = (
        "📝 Saving your order details - you can still review below.\n\n"
        "If we can't confirm your order shortly, our team will reach out. "
        "It will not be lost."
    )
    metadata = dict(transition.metadata or {})
    interactive = metadata.get("interactive")
    if isinstance(interactive, dict):
        body = interactive.get("body")
        if body and body not in note:
            interactive = dict(interactive)
            interactive["body"] = f"{note}\n\n{body}"
            metadata["interactive"] = interactive

    return Transition(
        transition.next_state,
        f"{note}\n\n{transition.reply_text}",
        dict(transition.context_updates or {}),
        metadata=metadata,
    )


# ------------------------------------------------------------------
# Send transition reply
# ------------------------------------------------------------------

async def _send_reply(
    wa: Sender,
    user_id: str,
    transition: Transition,
) -> None:
    """
    Send a transition's reply.

    Uses native interactive messages when requested.
    Otherwise sends normal text.
    """

    payload = _interactive_payload(transition)

    # --------------------------------------------------------------
    # Plain text
    # --------------------------------------------------------------

    if not payload:
        await wa.send_text(
            user_id,
            transition.reply_text,
        )
        return

    # --------------------------------------------------------------
    # List
    # --------------------------------------------------------------

    if payload.get("type") == "list":
        rows = [
            Row(
                r["id"],
                r["title"],
                r.get("description", ""),
            )
            for r in payload["rows"]
        ]

        await wa.send_list(
            user_id,
            body=payload.get("body", ""),
            rows=rows,
            button_label=payload.get(
                "button_label",
                "Choose",
            ),
            header=payload.get(
                "header",
                "",
            ),
        )

    # --------------------------------------------------------------
    # Buttons
    # --------------------------------------------------------------

    elif payload.get("type") == "buttons":
        buttons = [
            Button(
                b["id"],
                b["title"],
            )
            for b in payload["buttons"]
        ]

        await wa.send_buttons(
            user_id,
            body=payload.get(
                "body",
                "",
            ),
            buttons=buttons,
        )

    # --------------------------------------------------------------
    # Product cards
    # --------------------------------------------------------------

    elif payload.get("type") == "cards":

        for card in payload.get("cards", []):

            # ------------------------------------------------------
            # Product has image
            # ------------------------------------------------------

            if card.get("image_url"):
                await wa.send_image_card(
                    user_id,
                    image_url=card["image_url"],
                    caption=card.get(
                        "caption",
                        "",
                    ),
                    link=card.get(
                        "link",
                        "",
                    ),
                )

            # ------------------------------------------------------
            # Product has no image
            # ------------------------------------------------------

            else:
                text = card.get(
                    "caption",
                    "",
                )

                if card.get("link"):
                    text += (
                        f"\n🔗 {card['link']}"
                    )

                await wa.send_text(
                    user_id,
                    text,
                )

        # ----------------------------------------------------------
        # Navigation buttons after product cards
        # ----------------------------------------------------------

        buttons = [
            Button(
                b["id"],
                b["title"],
            )
            for b in payload.get(
                "buttons",
                [],
            )
        ]

        if buttons:
            await wa.send_buttons(
                user_id,
                body="What would you like to do?",
                buttons=buttons,
            )

    # --------------------------------------------------------------
    # Unknown interactive type
    # --------------------------------------------------------------

    else:
        # Never lose the user's reply if a state
        # sends an unsupported interactive type.
        await wa.send_text(
            user_id,
            transition.reply_text,
        )


# ------------------------------------------------------------------
# Main message handler
# ------------------------------------------------------------------

@on_message_received
async def handle(
    msg: IncomingMessage,
    wa: Sender,
) -> None:
    """
    Handle one normalized incoming WhatsApp message.

    This connects:
        Dev 1 -> router -> Dev 3 state machine -> Dev 1 sender
    """

    # --------------------------------------------------------------
    # Unsupported message
    # --------------------------------------------------------------

    if msg.type == "unsupported":
        await wa.send_text(
            msg.user_id,
            "Sorry, I can only read text and menu replies for now.",
        )
        return

    # --------------------------------------------------------------
    # Get message value
    #
    # Plain text:
    #     msg.value = typed text
    #
    # Interactive:
    #     msg.value = tapped button/list id
    # --------------------------------------------------------------

    text = msg.value

    # --------------------------------------------------------------
    # Empty input
    # --------------------------------------------------------------

    if not text.strip():
        await wa.send_text(
            msg.user_id,
            "Please use the menu buttons below to continue, "
            "or type a message.",
        )
        return

    # --------------------------------------------------------------
    # Load/create user session
    # --------------------------------------------------------------

    ctx = session_store.get_or_create(
        msg.user_id
    )

    # Save WhatsApp profile name if available
    if msg.profile_name and not ctx.customer_name:
        ctx.customer_name = msg.profile_name

    # --------------------------------------------------------------
    # Logging
    # --------------------------------------------------------------

    if msg.is_interactive:
        log.info(
            "TAP user=%s id=%r title=%r",
            msg.user_id,
            text,
            msg.reply_title,
        )
    else:
        log.info(
            "TXT user=%s text=%r",
            msg.user_id,
            text,
        )

    # --------------------------------------------------------------
    # Normalize text for command checks
    # --------------------------------------------------------------

    text_lower = text.strip().lower()

    # --------------------------------------------------------------
    # IMPORTANT:
    #
    # "order" is a valid Main Menu command.
    #
    # It must NOT be treated as a global human-handoff request.
    #
    # Without this exception:
    #
    #     order
    #       ↓
    #     HandoffState ❌
    #
    # Correct:
    #
    #     order
    #       ↓
    #     MainMenuState
    #       ↓
    #     OrderProductState ✅
    # --------------------------------------------------------------

    ORDER_TRIGGERS = {
        "order",
        "place order",
        "place an order",
    }

    is_order_command = (
        text_lower in ORDER_TRIGGERS
    )

    # --------------------------------------------------------------
    # Global human escalation
    #
    # An explicit request for a human wins from any state.
    #
    # Exceptions:
    # 1. Exact FAQ keyword
    # 2. Valid order command
    # 3. Already in HandoffState
    #
    # We only check exact keywords here.
    # --------------------------------------------------------------

    if (
        data.is_escalation(text)
        and not data.match_faq_exact(text)
        and not is_order_command
        and not isinstance(
            ctx.current_state,
            HandoffState,
        )
    ):
        ctx.current_state = HandoffState()
        ctx.unrecognized_count = 0

        log.info(
            "HANDOFF (explicit) user=%s",
            msg.user_id,
        )

        await wa.send_text(
            msg.user_id,
            HANDOFF_REPLY,
        )
        return

    # --------------------------------------------------------------
    # Run State Machine
    # --------------------------------------------------------------

    before = ctx.current_state.name
    order_snapshot = {
        key: getattr(ctx, key)
        for key in (
            "order_status",
            "confirmation_pending_at",
            "reminder_2h_sent",
            "reminder_20h_sent",
        )
    }

    transition = StateMachineEngine(
        ctx
    ).process_message(text)

    after = ctx.current_state.name

    log.info(
        "user=%s state %s -> %s",
        msg.user_id,
        before,
        after,
    )

    # Persist customer activity and any order lifecycle event in the async
    # integration layer. A configured-DB failure must never result in a false
    # "order confirmed" reply.
    try:
        await record_customer_activity(ctx)
    except Exception:
        log.exception("failed to persist customer activity user=%s", msg.user_id)

    if not await process_order_event(ctx, transition):
        event = (transition.metadata or {}).get("order_event") or {}
        event_name = event.get("event")

        if event_name == "confirmation_pending":
            # ------------------------------------------------------
            # Graceful deferral: the customer just gave us a valid
            # COD order and is entitled to the summary + confirmation
            # buttons even if the database write is temporarily down.
            # Mark the order for deferred persistence / human review
            # instead of dumping the whole conversation into handoff.
            # ------------------------------------------------------
            ctx.order_persist_deferred = True

            review = list(ctx.order_needs_review or [])
            if "persistence" not in review:
                review.append("persistence")
            ctx.order_needs_review = review

            log.error(
                "deferred confirmation_pending user=%s (DB write failed; "
                "order flagged for review/retry)",
                msg.user_id,
            )

            # Keep the customer on the COD summary with confirm/cancel
            # buttons. When they confirm, order_confirmed will be retried.
            transition = _deferred_summary(transition)

        else:
            # ------------------------------------------------------
            # Hard fail-closed: a terminal event (confirmed/cancelled)
            # must never be shown to the customer unless it was
            # durably persisted. Hand off to a human instead.
            # ------------------------------------------------------
            for key, value in order_snapshot.items():
                setattr(ctx, key, value)
            ctx.current_state = HandoffState()
            transition = Transition(
                HandoffState(),
                "We could not safely save your order right now. A team member will continue here shortly.",
                {"unrecognized_count": 0},
                metadata={"interactive": {
                    "type": "buttons",
                    "body": "Your order needs assistance from our team.",
                    "buttons": [{"id": "main_menu", "title": "Main Menu"}],
                }},
            )

    # --------------------------------------------------------------
    # Send State Machine response
    # --------------------------------------------------------------

    await _send_reply(
        wa,
        msg.user_id,
        transition,
    )
