"""Test isolation: repository tests never contact configured external services."""
import pytest


@pytest.fixture(autouse=True)
def isolate_external_order_services(monkeypatch):
    monkeypatch.setattr("app.order_management.get_session_factory", lambda: None)
    monkeypatch.setattr(
        "app.conversation.reminder_scheduler.get_session_factory", lambda: None
    )
