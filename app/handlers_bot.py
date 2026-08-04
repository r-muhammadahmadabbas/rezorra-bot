"""The integration bridge: Dev 1 connectivity  <->  Dev 3 engine  <->  Dev 2/4 data.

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

log = logging.getLogger("rezorra.bot")

HANDOFF_REPLY = "Connecting you to a team member - they will reply here shortly."


def _interactive_payload(transition: Transition) -> dict | None:
    """Read the optional interactive payload the state machine attached."""
    return transition.metadata.get("interactive") if transition.metadata else None


async def _send_reply(wa: Sender, user_id: str, transition: Transition) -> None:
    """Send a transition's reply: native interactive message if requested,
    otherwise plain text."""
    payload = _interactive_payload(transition)
    if not payload:
        await wa.send_text(user_id, transition.reply_text)
        return

    if payload.get("type") == "list":
        rows = [Row(r["id"], r["title"], r.get("description", "")) for r in payload["rows"]]
        await wa.send_list(
            user_id,
            body=payload.get("body", ""),
            rows=rows,
            button_label=payload.get("button_label", "Choose"),
            header=payload.get("header", ""),
        )
    elif payload.get("type") == "buttons":
        buttons = [Button(b["id"], b["title"]) for b in payload["buttons"]]
        await wa.send_buttons(user_id, body=payload.get("body", ""), buttons=buttons)
    elif payload.get("type") == "cards":
        for card in payload.get("cards", []):
            if card.get("image_url"):
                await wa.send_image_card(
                    user_id,
                    image_url=card["image_url"],
                    caption=card.get("caption", ""),
                    link=card.get("link", ""),
                )
            else:
                text = card.get("caption", "")
                if card.get("link"):
                    text += f"\n🔗 {card['link']}"
                await wa.send_text(user_id, text)
        buttons = [Button(b["id"], b["title"]) for b in payload.get("buttons", [])]
        if buttons:
            await wa.send_buttons(user_id, body="What would you like to do?", buttons=buttons)
    else:
        # Unknown interactive type - never lose the user's reply.
        await wa.send_text(user_id, transition.reply_text)


@on_message_received
async def handle(msg: IncomingMessage, wa: Sender) -> None:
    # We only drive the flow from text / menu taps. msg.value is the text for
    # plain messages and the tapped id for interactive replies.
    if msg.type == "unsupported":
        await wa.send_text(msg.user_id, "Sorry, I can only read text and menu replies for now.")
        return

    text = msg.value

    # A tap always carries an id, but be defensive: an empty value would feed
    # garbage into the state machine (and the stuck counter). Ask for a menu
    # tap instead.
    if not text.strip():
        await wa.send_text(msg.user_id,
                           "Please use the menu buttons below to continue, or type a message.")
        return

    ctx = session_store.get_or_create(msg.user_id)
    if msg.profile_name and not ctx.customer_name:
        ctx.customer_name = msg.profile_name

    # Interactive taps are logged differently so debugging/demoing the flow
    # shows what the user actually tapped ("price" vs its visible label "Prices").
    if msg.is_interactive:
        log.info("TAP user=%s id=%r title=%r", msg.user_id, text, msg.reply_title)
    else:
        log.info("TXT user=%s text=%r", msg.user_id, text)

    # Explicit request for a human wins from any state - unless the text also
    # contains an exact FAQ keyword (e.g. "return policy" has "return" which is
    # an escalation keyword, but the user is asking about the return policy, not
    # requesting a human).  We only check exact keywords here, not fuzzy/semantic,
    # so "I want to talk to a human" (no FAQ keyword) still triggers handoff.
    if (data.is_escalation(text) and not data.match_faq_exact(text)
            and not isinstance(ctx.current_state, HandoffState)):
        ctx.current_state = HandoffState()
        ctx.unrecognized_count = 0
        log.info("HANDOFF (explicit) user=%s", msg.user_id)
        await wa.send_text(msg.user_id, HANDOFF_REPLY)
        return

    before = ctx.current_state.name
    transition = StateMachineEngine(ctx).process_message(text)
    after = ctx.current_state.name
    log.info("user=%s state %s -> %s", msg.user_id, before, after)

    await _send_reply(wa, msg.user_id, transition)
