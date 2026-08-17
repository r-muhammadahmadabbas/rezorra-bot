"""Outbound message senders.

`get_sender()` returns MockSender or CloudAPISender depending on WHATSAPP_MODE,
so nothing else in the codebase cares whether Meta is reachable. Every sender
is wrapped in CostAwareSender so every outbound message is gated + priced
through the CostRouter (the WhatsApp API cost-optimisation layer).
"""
from app.config import settings
from app.senders.base import Button, Row, Sender
from app.senders.cloud_api import CloudAPISender
from app.senders.cost_aware import CostAwareSender, wrap_sender
from app.senders.mock import MockSender

_sender: Sender | None = None


def get_sender() -> Sender:
    """Process-wide sender, chosen once from config, wrapped for cost."""
    global _sender
    if _sender is None:
        raw = CloudAPISender() if settings.is_cloud else MockSender()
        _sender = wrap_sender(raw)
    return _sender


def get_cost_sender() -> CostAwareSender:
    """Return the sender cast to CostAwareSender (for cost reports)."""
    sender = get_sender()
    assert isinstance(sender, CostAwareSender), "sender is not cost-aware"
    return sender


__all__ = [
    "Button", "Row", "Sender",
    "MockSender", "CloudAPISender", "CostAwareSender", "wrap_sender",
    "get_sender", "get_cost_sender",
]
