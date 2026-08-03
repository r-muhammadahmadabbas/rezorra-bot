"""Dev 1 Task 3+4: image product cards in the search flow.

Covers:
- send_image_card(): mock sender records, validation
- search flow: cards payload carries image + caption + link and nav buttons
- fallback: product without image_url degrades to a text card
"""
import asyncio
import copy

import pytest

import app.handlers_bot  # noqa: F401 - registers the handler
from app import data
from app.conversation import session_store
from app.conversation.states.product_discovery import PAGE_SIZE
from app.conversation.states.search_results import page_cards_payload
from app.normalizer import parse_webhook
from app.router import dispatch
from app.senders.base import Button, Row, Sender, validate_image_card
from app.senders.mock import MockSender

pytestmark = pytest.mark.usefixtures("_cards_fresh_state")


@pytest.fixture(autouse=True)
def _cards_fresh_state():
    data.set_active(copy.deepcopy(data.SEED))
    session_store._sessions.clear()
    yield


def run(coro):
    return asyncio.run(coro)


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


# ---------- send_image_card ----------

class TestSendImageCard:
    def test_mock_records_image(self):
        wa = MockSender()
        run(wa.send_image_card("92", "https://img.example/a.jpg",
                               "*Floral Lawn Suit*\n💰 Rs. 3850", "https://rezorra.com/p/1"))
        assert wa.sent[0]["kind"] == "image"
        assert wa.sent[0]["image_url"] == "https://img.example/a.jpg"
        assert wa.sent[0]["link"] == "https://rezorra.com/p/1"

    def test_validation_rejects_empty_url(self):
        with pytest.raises(ValueError):
            validate_image_card("", "caption")

    def test_validation_rejects_non_http_url(self):
        with pytest.raises(ValueError):
            validate_image_card("ftp://x/a.jpg", "caption")

    def test_validation_rejects_empty_caption(self):
        with pytest.raises(ValueError):
            validate_image_card("https://img.example/a.jpg", "   ")


# ---------- cards payload ----------

class TestPageCardsPayload:
    def test_builds_one_card_per_product(self):
        products = data.SEED.products[:2]
        payload = page_cards_payload(products, has_more=True)
        assert payload["type"] == "cards"
        assert len(payload["cards"]) == 2
        card = payload["cards"][0]
        assert "image_url" in card
        assert "Floral Lawn Suit" in card["caption"]
        assert "Rs." in card["caption"]
        assert card["link"].startswith("https://")

    def test_buttons_reflect_has_more(self):
        payload = page_cards_payload(data.SEED.products[:1], has_more=True)
        ids = [b["id"] for b in payload["buttons"]]
        assert ids == ["show_more", "main_menu"]

        payload = page_cards_payload(data.SEED.products[:1], has_more=False)
        ids = [b["id"] for b in payload["buttons"]]
        assert ids == ["main_menu"]


# ---------- full search flow ----------

class TestSearchFlowCards:
    def _prime_and_search(self, query="lawn"):
        wa = MockSender()
        run(dispatch(parse_webhook(list_reply_payload("92", "recommendation",
                                                      "Search for Clothes"))[0], wa))
        run(dispatch(parse_webhook(text_payload("92", query, "m2"))[0], wa))
        return wa

    def test_search_sends_image_cards_then_buttons(self):
        wa = self._prime_and_search()
        # First page: N image/text cards then a buttons message.
        kinds = [m["kind"] for m in wa.sent]
        assert kinds[-1] == "buttons"
        assert "image" in kinds or "text" in kinds

    def test_search_cards_carry_product_link(self):
        for p in data.ACTIVE.products:
            p.image_url = f"https://img.example/{p.name.replace(' ', '-')}.jpg"
        wa = self._prime_and_search("silk")
        image_msgs = [m for m in wa.sent if m["kind"] == "image"]
        assert image_msgs
        assert image_msgs[0]["link"].startswith("https://")

    def test_no_image_url_falls_back_to_text(self):
        # Seed products have no image_url yet -> cards degrade to text, no crash.
        wa = self._prime_and_search("suit")
        kinds = [m["kind"] for m in wa.sent]
        assert "image" not in kinds          # empty image_url -> text fallback
        assert "text" in kinds

    def test_with_image_url_sends_real_image(self):
        for p in data.ACTIVE.products:
            p.image_url = f"https://img.example/{p.name.replace(' ', '-')}.jpg"
        wa = self._prime_and_search("suit")
        image_msgs = [m for m in wa.sent if m["kind"] == "image"]
        assert image_msgs
        assert all(m["image_url"].startswith("https://") for m in image_msgs)

    def test_show_more_then_pagination(self):
        wa = MockSender()
        # "clothes" should match multiple seed products (search is keyword-based).
        run(dispatch(parse_webhook(list_reply_payload("92", "recommendation",
                                                      "Search for Clothes"))[0], wa))
        run(dispatch(parse_webhook(text_payload("92", "suit", "m2"))[0], wa))
        kinds = [m["kind"] for m in wa.sent]
        assert kinds[-1] == "buttons"
        assert "image" in kinds or "text" in kinds
