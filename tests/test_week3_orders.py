"""Week 3 Dev2 contracts plus order-flow/reminder integration."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.admin_orders import require_admin_token
from app.conversation.context import Context
from app.conversation.engine import StateMachineEngine
from app.conversation.reminder_scheduler import process_due_reminders
from app.conversation.states.order_address import OrderAddressState
from app.conversation.states.order_confirmation import OrderConfirmationState
from app.conversation.states.order_name import OrderNameState
from app.conversation.states.order_product import OrderProductState
from app.db.models import Customer, Order, OrderItem
from app.db.services import OrderStatus, _status_value, set_order_status, upsert_customer
from app.google_sheets import HEADERS, build_order_row, export_confirmed_order
from app.senders.mock import MockSender


def run(coro):
    return asyncio.run(coro)


def test_schema_contains_customer_order_and_future_courier_fields():
    assert {"whatsapp_number", "whatsapp_window_expires_at"} <= set(Customer.__table__.columns.keys())
    assert {
        "checkout_key", "status", "confirmation_pending_at",
        "reminder_2h_due_at", "reminder_20h_due_at",
        "sheet_export_status", "courier_provider", "fulfillment_metadata",
    } <= set(Order.__table__.columns.keys())
    assert {"product_id", "variant_id", "product_name", "metadata"} <= set(OrderItem.__table__.columns.keys())


def test_status_contract_rejects_unknown_values():
    assert _status_value(OrderStatus.PENDING) == "pending"
    assert _status_value("confirmed") == "confirmed"
    with pytest.raises(ValueError):
        _status_value("shipped")


def test_customer_upsert_is_atomic_and_updates_existing_record():
    existing = Customer(
        id=uuid4(), business_id=uuid4(), whatsapp_number="92300", name="Old Name"
    )

    class Result:
        def scalars(self): return self
        def one(self): return existing

    class FakeDB:
        statement = None
        async def execute(self, statement):
            self.statement = statement
            # Simulate PostgreSQL RETURNING after ON CONFLICT updated the row.
            existing.name = "Abdullah"
            existing.default_delivery_address = "Lahore, Pakistan"
            return Result()
        async def flush(self): return None

    db = FakeDB()
    result = run(upsert_customer(
        db, business_id=str(existing.business_id), whatsapp_number="92300",
        name="Abdullah", delivery_address="Lahore, Pakistan",
    ))
    assert result is existing
    assert "ON CONFLICT" in str(db.statement)
    assert existing.name == "Abdullah"
    assert existing.default_delivery_address == "Lahore, Pakistan"


def test_pending_order_can_only_reach_terminal_status(monkeypatch):
    order = _confirmed_order()
    order.status = "pending"

    async def fake_get_order(_db, _order_id):
        return order

    monkeypatch.setattr("app.db.services.get_order", fake_get_order)

    class FakeDB:
        async def flush(self): return None

    confirmed = run(set_order_status(FakeDB(), order.id, "confirmed"))
    assert confirmed.status == "confirmed"
    assert confirmed.confirmed_at is not None
    with pytest.raises(ValueError):
        run(set_order_status(FakeDB(), order.id, "cancelled"))


def test_guided_flow_validates_and_immediately_shows_cod_summary():
    context = Context(current_state=OrderProductState(), customer_phone="923001234567")
    engine = StateMachineEngine(context)

    invalid_product = engine.process_message("x")
    assert "couldn't find a product matching" in invalid_product.reply_text.lower()
    assert isinstance(context.current_state, OrderProductState)

    # Product step is search → tap: type the query, then tap a result row.
    search = engine.process_message("Blue Embroidered Kurti")
    assert "matching products" in search.reply_text.lower()
    assert isinstance(context.current_state, OrderProductState)
    options: dict = context.session_data["order_product_options"]
    assert options
    engine.process_message(next(iter(options)))
    assert isinstance(context.current_state, OrderNameState)

    invalid_name = engine.process_message("12345")
    assert "doesn't look like a name" in invalid_name.reply_text.lower()

    engine.process_message("Abdullah Usman")
    assert isinstance(context.current_state, OrderAddressState)
    invalid_address = engine.process_message("Lahore")
    assert "doesn't look like a complete address" in invalid_address.reply_text.lower()

    summary = engine.process_message("House 12, Street 5, Johar Town, Lahore")
    assert isinstance(context.current_state, OrderConfirmationState)
    assert "COD Order Summary" in summary.reply_text
    assert context.order_status == "pending"
    assert summary.metadata["order_event"]["event"] == "confirmation_pending"
    assert [button["id"] for button in summary.metadata["interactive"]["buttons"]] == [
        "confirm_order", "cancel_order", "main_menu"
    ]


def test_product_tap_by_name_matches_db_catalog_strings():
    """Tapping a list row whose id is a DB UUID still matches by the product
    name stored in order_product_options (regression: _option_name_key used
    to crash when given a plain string instead of a catalog object)."""
    context = Context(current_state=OrderProductState(), customer_phone="923009999901")
    engine = StateMachineEngine(context)

    context.session_data["order_product_options"] = {
        "some-db-uuid": "Embroidered Kurti",
        "other-db-uuid": "Lawn Suit",
    }
    tap = engine.process_message("embroidered kurti")
    assert isinstance(context.current_state, OrderNameState)
    assert context.order_product == "Embroidered Kurti"
    assert tap.next_state is not None


def test_name_ladder_confirmation_echo_flags_bad_value():
    context = Context(current_state=OrderNameState(), customer_phone="923009998887")
    engine = StateMachineEngine(context)

    # First invalid → re-ask (attempts = 1)
    first = engine.process_message("12345")
    assert context.order_name_attempts == 1
    assert first.next_state is None

    # Second distinct invalid → echo prompt, still not blocked/handoff
    echo = engine.process_message("a1b2")
    assert "Is your name" in echo.reply_text
    assert context.order_name_attempts == 2
    assert isinstance(context.current_state, OrderNameState)

    # Customer says "yes" to the echoed (questionable) value → accept w/ flag
    confirm = engine.process_message("yes")
    assert isinstance(context.current_state, OrderAddressState)
    assert context.order_name == "a1b2"
    assert "name" in (context.order_needs_review or [])

    # Retry path: echoing "no" re-asks once and a valid name is clean
    context2 = Context(current_state=OrderNameState(), customer_phone="923009998888")
    engine2 = StateMachineEngine(context2)
    engine2.process_message("12345")
    engine2.process_message("77x")
    retype = engine2.process_message("no")
    assert "name again" in retype.reply_text.lower()
    ok = engine2.process_message("Ali Raza")
    assert isinstance(context2.current_state, OrderAddressState)
    assert context2.order_name == "Ali Raza"
    assert "name" not in (context2.order_needs_review or [])


def test_address_ladder_caps_to_review_flag():
    context = Context(current_state=OrderAddressState(), customer_phone="923009991111")
    engine = StateMachineEngine(context)

    first = engine.process_message("Lahore")
    assert context.order_address_attempts == 1
    assert first.next_state is None
    assert "house/plot" in first.reply_text.lower()

    second = engine.process_message("abc")
    assert context.order_address_attempts == 2
    assert "house/plot" in second.reply_text.lower()

    third = engine.process_message("xyz")  # still bad → cap accept-with-flag
    assert isinstance(context.current_state, OrderConfirmationState)
    assert context.order_address == "xyz"
    assert "address" in (context.order_needs_review or [])
    assert third.metadata["order_event"]["needs_review"] == ["address"]


def test_confirmation_state_matches_native_button_tap_ids():
    """WhatsApp tap ids are underscores: confirm_order / cancel_order / main_menu."""
    context = Context(
        current_state=OrderConfirmationState(),
        customer_phone="923009998888",
        order_status="pending",
    )
    engine = StateMachineEngine(context)

    confirmed = engine.process_message("confirm_order")
    assert context.order_status == "confirmed"
    assert confirmed.metadata["order_event"]["event"] == "order_confirmed"
    assert context.order_needs_review == []

    context2 = Context(
        current_state=OrderConfirmationState(),
        customer_phone="923009998889",
        order_status="pending",
    )
    engine2 = StateMachineEngine(context2)

    cancelled = engine2.process_message("cancel_order")
    assert context2.order_status == "cancelled"
    assert cancelled.metadata["order_event"]["event"] == "order_cancelled"


# ---------------------------------------------------------------------
# Graceful DB-failure deferral (handlers_bot)
# ---------------------------------------------------------------------

import json
import uuid as _uuid

from app.conversation.states.handoff import HandoffState
from app.handlers_bot import handle
from app.schemas import IncomingMessage
from app.senders.mock import MockSender


def _hr_msg(user_id: str, text: str) -> IncomingMessage:
    return IncomingMessage(
        user_id=user_id,
        message_id=f"wamid.{_uuid.uuid4()}",
        type="text",
        timestamp=0,
        text=text,
    )


def _hr_tap(user_id: str, reply_id: str) -> IncomingMessage:
    return IncomingMessage(
        user_id=user_id,
        message_id=f"wamid.{_uuid.uuid4()}",
        type="list",
        timestamp=0,
        reply_id=reply_id,
        reply_title=reply_id,
    )


def _drive_to_confirmation_pending(user_id: str, sender: MockSender, monkeypatch):
    """Run one full guided flow through the handler so the last transition
    is a confirmation_pending the caller can make fail."""
    async def _fail(_ctx, transition) -> bool:
        event = (transition.metadata or {}).get("order_event") or {}
        if event.get("event") == "confirmation_pending":
            return False
        return True  # mimic production: only order events touch the DB
    monkeypatch.setattr("app.handlers_bot.process_order_event", _fail)

    ctx = Context(current_state=OrderProductState(), customer_phone=user_id)
    monkeypatch.setattr("app.conversation.session_store._sessions", {user_id: ctx})

    run(handle(_hr_msg(user_id, "Blue Embroidered Kurti"), sender))
    options: dict = ctx.session_data["order_product_options"]
    run(handle(_hr_tap(user_id, next(iter(options))), sender))
    run(handle(_hr_msg(user_id, "Ali Raza"), sender))
    run(handle(_hr_msg(user_id, "House 54, street 74, G-7"), sender))
    return ctx


def test_confirmation_pending_failure_is_graceful(monkeypatch):
    """DB down on the COD-summary step: customer still sees summary+buttons,
    the order is flagged deferred for retry, and there is NO hard handoff."""
    user_id = "923335886760"
    sender = MockSender()
    ctx = _drive_to_confirmation_pending(user_id, sender, monkeypatch)

    assert isinstance(ctx.current_state, OrderConfirmationState)
    assert ctx.order_status == "pending"
    assert ctx.order_persist_deferred is True
    assert "persistence" in (ctx.order_needs_review or [])

    last = sender.sent[-1]
    assert last["kind"] == "buttons"
    assert "COD Order Summary" in last["body"]
    assert "saving your order details" in last["body"].lower()
    ids = [b.id for b in last["buttons"]]
    assert ids == ["confirm_order", "cancel_order", "main_menu"]


def test_terminal_order_confirmed_failure_still_hands_off(monkeypatch):
    """DB down on a TERMINAL confirmed event: never fake success, hard handoff."""
    async def _fail(_ctx, _transition) -> bool:
        return False
    monkeypatch.setattr("app.handlers_bot.process_order_event", _fail)

    user_id = "923009997777"
    ctx = Context(
        current_state=OrderConfirmationState(),
        customer_phone=user_id,
        order_status="pending",
    )
    monkeypatch.setattr("app.conversation.session_store._sessions", {user_id: ctx})
    sender = MockSender()

    run(handle(_hr_tap(user_id, "confirm_order"), sender))

    assert isinstance(ctx.current_state, HandoffState)
    assert ctx.order_persist_deferred is False
    assert ctx.order_status == "pending"  # snapshot restored, not confirmed
    last = sender.sent[-1]
    assert "needs assistance" in last["body"]


def test_deferred_order_is_retried_after_recovery(monkeypatch):
    """Once the DB is reachable the scheduler re-persists a deferred order
    and clears the flag + persistence review tag."""
    from app.order_management import retry_deferred_order

    async def _ok(ctx, _transition) -> bool:
        ctx.order_id = "order-123"
        ctx.order_checkout_key = "ck-123"
        return True
    monkeypatch.setattr("app.order_management.process_order_event", _ok)

    ctx = Context(
        current_state=OrderConfirmationState(),
        customer_phone="923009996666",
        order_status="pending",
        order_persist_deferred=True,
        order_needs_review=["persistence"],
        order_product="Blue Kurti",
        order_name="Ali Raza",
        order_address="House 54, street 74, G-7",
    )

    assert run(retry_deferred_order(ctx)) is True
    assert ctx.order_persist_deferred is False
    assert "persistence" not in (ctx.order_needs_review or [])
    assert ctx.order_id == "order-123"



def test_admin_token_fails_closed(monkeypatch):
    monkeypatch.delenv("ADMIN_API_TOKEN", raising=False)
    with pytest.raises(HTTPException) as missing:
        run(require_admin_token("anything"))
    assert missing.value.status_code == 503

    monkeypatch.setenv("ADMIN_API_TOKEN", "secret")
    with pytest.raises(HTTPException) as invalid:
        run(require_admin_token("wrong"))
    assert invalid.value.status_code == 401
    assert run(require_admin_token("secret")) is None


def _confirmed_order():
    customer = Customer(id=uuid4(), business_id=uuid4(), whatsapp_number="92300", name="Abdullah")
    order = Order(
        id=uuid4(), checkout_key="checkout-1", business_id=customer.business_id,
        customer_id=customer.id, customer=customer, status="confirmed",
        payment_method="cod", delivery_address="House 12, Lahore", currency="PKR",
        confirmation_pending_at=datetime.now(timezone.utc),
        confirmed_at=datetime.now(timezone.utc),
        reminder_2h_due_at=datetime.now(timezone.utc),
        reminder_20h_due_at=datetime.now(timezone.utc),
        whatsapp_window_expires_at=datetime.now(timezone.utc) + timedelta(hours=24),
    )
    order.items = [OrderItem(product_name="Blue Kurti", quantity=1)]
    return order


def test_sheet_row_has_stable_columns():
    row = build_order_row(_confirmed_order())
    assert len(row) == len(HEADERS)
    assert row[2:6] == ["Abdullah", "92300", "Blue Kurti", 1]
    assert row[-1] == "confirmed"


def test_missing_sheet_configuration_records_retryable_state(monkeypatch):
    monkeypatch.delenv("GOOGLE_SERVICE_ACCOUNT_FILE", raising=False)
    monkeypatch.delenv("GOOGLE_SHEET_ID", raising=False)
    order = _confirmed_order()

    class FakeDB:
        async def flush(self):
            return None

    exported = run(export_confirmed_order(FakeDB(), order))
    assert exported is False
    assert order.sheet_export_status == "not_configured"
    assert "not configured" in order.sheet_export_error.lower()


def test_offline_reminder_sends_before_marking(monkeypatch):
    now = datetime.now(timezone.utc)
    context = Context(
        current_state=OrderConfirmationState(), customer_phone="92300",
        order_status="pending", confirmation_pending_at=(now - timedelta(hours=3)).isoformat(),
        whatsapp_window_started_at=(now - timedelta(hours=3)).isoformat(),
    )
    monkeypatch.setattr("app.conversation.session_store._sessions", {"92300": context})
    monkeypatch.setattr(
        "app.conversation.reminder_scheduler.get_session_factory", lambda: None
    )
    sender = MockSender()
    processed = run(process_due_reminders(sender))
    assert len(processed) == 1
    assert sender.sent[0]["kind"] == "buttons"
    assert context.reminder_2h_sent is True


@pytest.mark.parametrize("elapsed_hours,reminder_key", [
    (2, "2h"),
    (20, "20h"),
])
def test_cost_router_gates_reminder_inside_window(monkeypatch, elapsed_hours, reminder_key):
    """A reminder is fired when the cost router ALLOWS it.

    The customer confirmed 20h ago, the 24h WhatsApp window is still
    open, so the 20h reminder fires once.
    """
    from app.conversation.reminder_runner import check_reminder

    now = datetime.now(timezone.utc)
    pending_at = now - timedelta(hours=elapsed_hours + 0.5)
    context = Context(
        current_state=OrderConfirmationState(),
        customer_phone="92300-allowed",
        order_status="pending",
        confirmation_pending_at=pending_at.isoformat(),
        whatsapp_window_started_at=(now - timedelta(hours=1)).isoformat(),
        reminder_2h_sent=(reminder_key == "20h"),
        reminder_20h_sent=(reminder_key == "2h"),
    )

    event = check_reminder(context)
    assert event is not None
    assert event["reminder"] == reminder_key
    assert event["type"] == "order_confirmation_reminder"


def test_cost_router_blocks_reminder_after_window(monkeypatch):
    """When the WhatsApp 24h window has expired, the cost router returns
    WINDOW_EXPIRED and check_reminder must NOT fire a reminder even though
    20h have passed.
    """
    from app.conversation.reminder_runner import check_reminder

    now = datetime.now(timezone.utc)
    # pending 20h ago, but the WhatsApp window started 25h ago -> expired.
    pending_at = now - timedelta(hours=20)
    context = Context(
        current_state=OrderConfirmationState(),
        customer_phone="92300-expired",
        order_status="pending",
        confirmation_pending_at=pending_at.isoformat(),
        whatsapp_window_started_at=(now - timedelta(hours=25)).isoformat(),
        reminder_2h_sent=True,
        reminder_20h_sent=False,
    )

    assert check_reminder(context) is None


def test_cost_router_blocks_reminder_after_72h_order_window(monkeypatch):
    """The cost router rejects a reminder once the 72h order window is gone,
    even if the 24h WhatsApp window is somehow still open.
    """
    from app.conversation.reminder_runner import check_reminder

    now = datetime.now(timezone.utc)
    # pending 73h ago -> order window expired; 24h window started 23h ago.
    pending_at = now - timedelta(hours=73)
    context = Context(
        current_state=OrderConfirmationState(),
        customer_phone="92300-72h",
        order_status="pending",
        confirmation_pending_at=pending_at.isoformat(),
        whatsapp_window_started_at=(now - timedelta(hours=23)).isoformat(),
        reminder_2h_sent=True,
        reminder_20h_sent=False,
    )

    assert check_reminder(context) is None


def test_cost_router_suppresses_duplicate_reminder(monkeypatch):
    """Both windows are open and 20h elapsed, but the 20h reminder was
    already sent -> no second event.
    """
    from app.conversation.reminder_runner import check_reminder

    now = datetime.now(timezone.utc)
    pending_at = now - timedelta(hours=21)
    context = Context(
        current_state=OrderConfirmationState(),
        customer_phone="92300-dup",
        order_status="pending",
        confirmation_pending_at=pending_at.isoformat(),
        whatsapp_window_started_at=(now - timedelta(hours=21)).isoformat(),
        reminder_2h_sent=True,
        reminder_20h_sent=True,
    )

    assert check_reminder(context) is None


def test_sheet_export_rejects_non_confirmed_order():
    order = _confirmed_order()
    order.status = "pending"
    with pytest.raises(ValueError):
        run(export_confirmed_order(SimpleNamespace(), order))


def test_cost_aware_sender_sends_inside_window():
    """In-window sends are session-tier (cheap) and reach the customer."""
    from app.senders.cost_aware import wrap_sender
    from app.senders.mock import MockSender

    inner = MockSender()
    sender = wrap_sender(inner)
    sender.set_window_start("92300-win", datetime.now(timezone.utc))
    run(sender.send_text("92300-win", "hello"))
    assert len(inner.sent) == 1
    report = sender.cost_report()
    assert report["by_customer"]["92300-win"]["count"] == 1
    assert report["by_customer"]["92300-win"]["window"] == "open"


def test_cost_aware_sender_drops_outside_window():
    """After the 24h window a plain text must NOT be sent (no accidental
    paid/template or 400)."""
    from app.senders.cost_aware import wrap_sender
    from app.senders.mock import MockSender

    inner = MockSender()
    sender = wrap_sender(inner)
    sender.set_window_start("92300-closed", datetime.now(timezone.utc) - timedelta(hours=25))
    run(sender.send_text("92300-closed", "hello"))
    assert inner.sent == []  # dropped, not sent
    report = sender.cost_report()
    assert report["by_customer"]["92300-closed"]["count"] == 0


def test_cost_aware_sender_template_after_window():
    """Outside the window the template path still reaches the customer but is
    priced as a paid template message."""
    from app.senders.cost_aware import wrap_sender
    from app.senders.mock import MockSender

    inner = MockSender()
    sender = wrap_sender(inner)
    sender.set_window_start("92300-tpl", datetime.now(timezone.utc) - timedelta(hours=25))
    run(sender.send_template("92300-tpl", "order_confirm", "Please confirm your order"))
    assert len(inner.sent) == 1  # reached the customer via template fallback
    report = sender.cost_report()
    assert report["by_customer"]["92300-tpl"]["count"] == 1
    assert report["cost_usd"] > 0


def test_cost_report_shape():
    """The /admin/cost-report payload has the fields the demo needs."""
    from app.senders.cost_aware import wrap_sender
    from app.senders.mock import MockSender
    from app.senders.base import Button

    sender = wrap_sender(MockSender())
    sender.set_window_start("92300-r", datetime.now(timezone.utc))
    run(sender.send_buttons("92300-r", "Confirm?", [Button("confirm_order", "Yes")]))
    report = sender.cost_report()
    assert set(report) == {"customers", "messages", "cost_usd", "by_customer"}
    assert report["messages"] >= 1
    assert report["customers"] == 1
