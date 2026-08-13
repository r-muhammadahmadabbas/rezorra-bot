"""Dev 1 Task 2: processing WhatsApp button/list selections.

Covers:
- normalizer: real Meta payload shapes -> IncomingMessage
- handler: tap routing, unknown taps, missing ids, unsupported types
"""
import asyncio

import pytest

import app.handlers_bot  # noqa: F401 - registers the handler
from app import data
from app.conversation import session_store
from app.normalizer import parse_webhook
from app.router import dispatch
from app.senders.mock import MockSender


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def fresh_state():
    data.set_active(data.SEED)
    session_store._sessions.clear()
    yield


def make_wa():
    return MockSender()


def text_payload(user_id, body, mid="mid-1"):
    return {
        "entry": [{
            "changes": [{
                "value": {
                    "messages": [{
                        "from": user_id, "id": mid, "timestamp": "0",
                        "type": "text", "text": {"body": body},
                    }],
                    "contacts": [{"wa_id": user_id, "profile": {"name": "Test User"}}],
                }
            }]
        }]
    }


def button_reply_payload(user_id, rid, title, mid="mid-2"):
    return {
        "entry": [{
            "changes": [{
                "value": {
                    "messages": [{
                        "from": user_id, "id": mid, "timestamp": "0",
                        "type": "interactive",
                        "interactive": {"type": "button_reply",
                                        "button_reply": {"id": rid, "title": title}},
                    }],
                }
            }]
        }]
    }


def list_reply_payload(user_id, rid, title, mid="mid-3"):
    return {
        "entry": [{
            "changes": [{
                "value": {
                    "messages": [{
                        "from": user_id, "id": mid, "timestamp": "0",
                        "type": "interactive",
                        "interactive": {"type": "list_reply",
                                        "list_reply": {"id": rid, "title": title}},
                    }],
                }
            }]
        }]
    }


# ---------- Normalizer ----------

class TestNormalizer:
    def test_text_message(self):
        msgs = parse_webhook(text_payload("92", "hello"))
        assert len(msgs) == 1
        m = msgs[0]
        assert (m.type, m.value, m.profile_name) == ("text", "hello", "Test User")

    def test_button_reply(self):
        msgs = parse_webhook(button_reply_payload("92", "main_menu", "Main Menu"))
        assert len(msgs) == 1
        m = msgs[0]
        assert m.type == "button"
        assert m.value == "main_menu"          # stable id, NOT the label
        assert m.reply_title == "Main Menu"
        assert m.is_interactive

    def test_list_reply(self):
        msgs = parse_webhook(list_reply_payload("92", "price", "Prices"))
        assert len(msgs) == 1
        m = msgs[0]
        assert m.type == "list"
        assert m.value == "price"
        assert m.is_interactive

    def test_interactive_reply_without_id_is_unsupported(self):
        payload = {
            "entry": [{"changes": [{"value": {"messages": [{
                "from": "92", "id": "mid-x", "timestamp": "0",
                "type": "interactive",
                "interactive": {"type": "list_reply", "list_reply": {"title": "Prices"}},
            }]}}]}]
        }
        msgs = parse_webhook(payload)
        assert len(msgs) == 1
        assert msgs[0].type == "unsupported"
        assert msgs[0].value == ""             # never None, never crashes

    def test_unsupported_kind(self):
        payload = {
            "entry": [{"changes": [{"value": {"messages": [{
                "from": "92", "id": "mid-y", "timestamp": "0",
                "type": "image", "image": {"id": "123"},
            }]}}]}]
        }
        msgs = parse_webhook(payload)
        assert len(msgs) == 1
        assert msgs[0].type == "unsupported"

    def test_status_callback_ignored(self):
        # delivery/read receipts have no "messages" key
        payload = {"entry": [{"changes": [{"value": {"statuses": [{"id": "s1"}]}}]}]}
        assert parse_webhook(payload) == []


# ---------- Handler: taps ----------

class TestTapProcessing:
    def test_tap_routes_to_content(self):
        wa = make_wa()
        run(dispatch(parse_webhook(list_reply_payload("92", "delivery", "Delivery & COD"))[0], wa))
        kinds = [m["kind"] for m in wa.sent]
        assert kinds == ["buttons"]             # delivery answer + Main Menu button
        assert "main_menu" in [b.id for b in wa.sent[0]["buttons"]]

    def test_button_tap_returns_to_list(self):
        wa = make_wa()
        msgs = parse_webhook(text_payload("92", "hi", "m1"))[0]
        run(dispatch(msgs, wa))                  # greeting -> native list
        assert wa.sent[0]["kind"] == "list"

        wa2 = make_wa()
        msgs = parse_webhook(button_reply_payload("92", "main_menu", "Main Menu", "m2"))[0]
        run(dispatch(msgs, wa2))
        assert wa2.sent[0]["kind"] == "list"     # back to the tappable menu

    def test_tap_agent_handsoff(self):
        wa = make_wa()
        msgs = parse_webhook(list_reply_payload("92", "agent", "Talk to a human agent"))[0]
        run(dispatch(msgs, wa))
        text = wa.sent[0]["text"]
        assert "Connecting you to a team member" in text

    def test_unknown_tap_does_not_crash(self, monkeypatch):
        # Deterministic: force the AI fallback to "can't help" so the
        # Dev 3 stuck-retry ladder is exercised regardless of GROQ_API_KEY.
        monkeypatch.setattr("app.llm_fallback.ask_llm", lambda *a, **k: "[HANDOFF:general]")
        wa = make_wa()
        run(dispatch(parse_webhook(text_payload("92", "hi", "m1"))[0], wa))  # prime session
        wa2 = make_wa()
        msgs = parse_webhook(button_reply_payload("92", "no_such_button", "Nope", "m2"))[0]
        run(dispatch(msgs, wa2))
        # falls through to stuck-retry: a native list with an apology, not a crash
        assert wa2.sent[0]["kind"] == "list"

    def test_unknown_messages_escalate_only_after_threshold(self, monkeypatch):
        """Unknown input re-prompts with the menu; a human only takes over
        after STUCK_THRESHOLD consecutive misses (AI fallback must not
        replace the Dev 3 escalation ladder for general unknowns)."""
        monkeypatch.setattr("app.llm_fallback.ask_llm", lambda *a, **k: "[HANDOFF:general]")
        run(dispatch(parse_webhook(text_payload("92", "hi", "m1"))[0], make_wa()))
        for i in range(2):
            wa = make_wa()
            run(dispatch(parse_webhook(text_payload("92", "gibberish", f"m{i}"))[0], wa))
            assert wa.sent[0]["kind"] == "list"
        wa_final = make_wa()
        run(dispatch(parse_webhook(text_payload("92", "gibberish", "m-last"))[0], wa_final))
        assert wa_final.sent[0]["kind"] == "text"
        assert "team member" in wa_final.sent[0]["text"].lower()

    def test_sensitive_topic_handsoff_without_waiting_for_threshold(self):
        """Tracking/warranty/courier/payment go straight to a human on the
        FIRST mention - never re-prompted and never LLM-answered."""
        run(dispatch(parse_webhook(text_payload("92", "hi", "m1"))[0], make_wa()))
        wa = make_wa()
        run(dispatch(parse_webhook(text_payload("92", "where is my order", "m2"))[0], wa))
        assert wa.sent[0]["kind"] == "text"
        assert "team member" in wa.sent[0]["text"].lower()

    def test_missing_reply_id_gets_friendly_message(self):
        payload = {
            "entry": [{"changes": [{"value": {"messages": [{
                "from": "92", "id": "mid-z", "timestamp": "0",
                "type": "interactive",
                "interactive": {"type": "list_reply", "list_reply": {"title": "Prices"}},
            }]}}]}]
        }
        wa = make_wa()
        run(dispatch(parse_webhook(payload)[0], wa))
        assert wa.sent[0]["kind"] == "text"
        assert "menu" in wa.sent[0]["text"].lower()

    def test_unsupported_message_gets_friendly_message(self):
        payload = {
            "entry": [{"changes": [{"value": {"messages": [{
                "from": "92", "id": "mid-w", "timestamp": "0",
                "type": "image", "image": {"id": "1"},
            }]}}]}]
        }
        wa = make_wa()
        run(dispatch(parse_webhook(payload)[0], wa))
        assert wa.sent[0]["kind"] == "text"
        assert "Sorry" in wa.sent[0]["text"]
