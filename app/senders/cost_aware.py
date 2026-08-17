"""Cost-aware outbound sender - the WhatsApp API cost-optimisation layer.

Meta bills WhatsApp business messages in two tiers:

1. Free-window (session) messages - replies inside the 24-hour customer
   conversation window. These are the cheapest (often free / utility-tier).
2. Template (business-initiated) messages - required once the 24-hour window
   closes. These cost real money per message.

CostAwareSender wraps any Sender and, before every outbound message, asks the
CostRouter which tier applies. It can:

- route a message inside the open 24h window as a session message (cheap),
- refuse to send outside the window unless a template is supplied (avoids
  accidental paid sends / API 400s),
- accumulate a running cost ledger (per customer and total) that the admin
  dashboard can surface for the Monday demo,
- log the estimated cost of every message.

Cost estimates use Meta's published per-message pricing tiers (USD); the
numbers are configuration, not hardcoded decisions.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from app.conversation.cost_router import (
    CostRouter,
    MessageType,
    RoutingStatus,
)
from app.conversation.messaging_window import (
    create_messaging_window,
)
from app.senders.base import Button, Row, Sender

log = logging.getLogger("rezorra.cost_sender")

# Estimated USD cost per message, configurable via env (Meta changes these).
# Session (in-window) messages are heavily discounted / free for utility uses;
# template messages are charged per send.
SESSION_COST_USD = 0.003
TEMPLATE_COST_USD = 0.045


class CostAwareSender(Sender):
    """Decorator that gates + prices every outbound WhatsApp message.

    All public send_* methods resolve the customer's messaging window and ask
    the CostRouter whether sending is allowed. Disallowed sends are dropped
    with a warning instead of hitting Meta (which would 400 outside the
    window). Each accepted send is priced and logged.
    """

    def __init__(
        self,
        inner: Sender,
        session_cost_usd: float = SESSION_COST_USD,
        template_cost_usd: float = TEMPLATE_COST_USD,
    ) -> None:
        self.inner = inner
        self.session_cost_usd = session_cost_usd
        self.template_cost_usd = template_cost_usd
        self.router = CostRouter()
        # cost ledger: {user_id: {"count": int, "cost_usd": float, "window": str}}
        self.ledger: dict[str, dict] = {}
        # per-user WhatsApp window start (ISO datetime or None = not known)
        self._window_starts: dict[str, str] = {}

    # ------------------------------------------------------------------
    # Window management
    # ------------------------------------------------------------------

    def set_window_start(self, user_id: str, started_at) -> None:
        """Record when the customer's 24h WhatsApp window opened.

        Call this when the customer messages in (the webhook layer) or when an
        order is created (confirmation_pending_at). If never set, the sender
        assumes a fresh window (open) - which matches bot replies to an
        inbound message.
        """
        if started_at is None:
            return
        if hasattr(started_at, "isoformat"):
            started_at = started_at.isoformat()
        self._window_starts[user_id] = str(started_at)

    def clear_window_start(self, user_id: str) -> None:
        self._window_starts.pop(user_id, None)

    # ------------------------------------------------------------------
    # Cost accounting
    # ------------------------------------------------------------------

    def _ledger_entry(self, user_id: str) -> dict:
        entry = self.ledger.setdefault(user_id, {
            "count": 0,
            "cost_usd": 0.0,
            "window": "closed",
        })
        return entry

    def _record(
        self,
        user_id: str,
        message_type: MessageType,
        allowed: bool,
        window_open: bool,
        used_template: bool,
    ) -> None:
        entry = self._ledger_entry(user_id)
        entry["window"] = "open" if window_open else "closed"
        if not allowed:
            log.info(
                "cost: DROPPED %s -> %s (window %s)",
                message_type.value,
                user_id,
                entry["window"],
            )
            return
        cost = self.template_cost_usd if used_template else self.session_cost_usd
        entry["count"] += 1
        entry["cost_usd"] = round(entry["cost_usd"] + cost, 6)
        tier = "template" if used_template else "session"
        log.info(
            "cost: %s -> %s via %s ~$%.4f (total %.4f)",
            message_type.value,
            user_id,
            tier,
            cost,
            entry["cost_usd"],
        )

    # ------------------------------------------------------------------
    # Window / routing helpers
    # ------------------------------------------------------------------

    def _decision(
        self,
        user_id: str,
        message_type: MessageType,
        started_at: datetime | None = None,
    ):
        """Return (decision, messaging_window)."""
        if started_at is None and user_id in self._window_starts:
            try:
                started_at = datetime.fromisoformat(
                    self._window_starts[user_id]
                )
            except (TypeError, ValueError):
                started_at = None
        started_at = started_at or datetime.now(timezone.utc)
        window = create_messaging_window(started_at=started_at)
        decision = self.router.route_message(
            messaging_window=window,
            message_type=message_type,
        )
        return decision, window

    # ------------------------------------------------------------------
    # Sender interface
    # ------------------------------------------------------------------

    async def send_text(self, user_id: str, text: str) -> None:
        decision, window = self._decision(
            user_id, MessageType.CUSTOMER_SERVICE
        )
        if decision.status != RoutingStatus.ALLOWED:
            self._record(user_id, MessageType.CUSTOMER_SERVICE, False,
                         window.whatsapp_is_open(), used_template=False)
            return
        self._record(user_id, MessageType.CUSTOMER_SERVICE, True,
                     window.whatsapp_is_open(), used_template=False)
        await self.inner.send_text(user_id, text)

    async def send_buttons(
        self, user_id: str, body: str, buttons: list[Button]
    ) -> None:
        decision, window = self._decision(
            user_id, MessageType.CUSTOMER_SERVICE
        )
        if decision.status != RoutingStatus.ALLOWED:
            self._record(user_id, MessageType.CUSTOMER_SERVICE, False,
                         window.whatsapp_is_open(), used_template=False)
            return
        self._record(user_id, MessageType.CUSTOMER_SERVICE, True,
                     window.whatsapp_is_open(), used_template=False)
        await self.inner.send_buttons(user_id, body, buttons)

    async def send_image_card(
        self,
        user_id: str,
        image_url: str,
        caption: str,
        link: str = "",
    ) -> None:
        # Images cost more than text on Meta; still gated on the window.
        decision, window = self._decision(
            user_id, MessageType.NOTIFICATION
        )
        if decision.status != RoutingStatus.ALLOWED:
            self._record(user_id, MessageType.NOTIFICATION, False,
                         window.whatsapp_is_open(), used_template=False)
            return
        self._record(user_id, MessageType.NOTIFICATION, True,
                     window.whatsapp_is_open(), used_template=False)
        await self.inner.send_image_card(user_id, image_url, caption, link)

    async def send_list(
        self,
        user_id: str,
        body: str,
        rows: list[Row],
        button_label: str = "Choose",
        header: str = "",
    ) -> None:
        decision, window = self._decision(
            user_id, MessageType.CUSTOMER_SERVICE
        )
        if decision.status != RoutingStatus.ALLOWED:
            self._record(user_id, MessageType.CUSTOMER_SERVICE, False,
                         window.whatsapp_is_open(), used_template=False)
            return
        self._record(user_id, MessageType.CUSTOMER_SERVICE, True,
                     window.whatsapp_is_open(), used_template=False)
        await self.inner.send_list(
            user_id, body, rows, button_label=button_label, header=header
        )

    # ------------------------------------------------------------------
    # Template path (business-initiated, after window closes)
    # ------------------------------------------------------------------

    async def send_template(
        self,
        user_id: str,
        template_name: str,
        body: str,
        language: str = "en",
    ) -> None:
        """Send a paid template message outside the free window.

        Meta requires an approved template name; this sender only PRICES the
        send - the inner Sender must actually POST the template payload. This
        is the "reach the customer after 24h" cost lever: it always costs a
        template credit, so it should be used sparingly (one reminder, not a
        barrage).
        """
        decision, window = self._decision(
            user_id, MessageType.NOTIFICATION
        )
        if decision.status == RoutingStatus.ALLOWED:
            # Window is open - prefer the free session send over a template.
            self._record(user_id, MessageType.NOTIFICATION, True,
                         window.whatsapp_is_open(), used_template=False)
            await self.inner.send_text(user_id, body)
            return

        self._record(user_id, MessageType.NOTIFICATION, True,
                     window.whatsapp_is_open(), used_template=True)
        # Inner sender may not implement templates (MockSender won't); fall
        # back to text so local demos still work end-to-end.
        try:
            await self.inner.send_template(  # type: ignore[attr-defined]
                user_id, template_name, body, language=language
            )
        except AttributeError:
            await self.inner.send_text(user_id, body)

    # ------------------------------------------------------------------
    # Report
    # ------------------------------------------------------------------

    def cost_report(self) -> dict:
        """Running cost summary, for the admin dashboard / Monday demo."""
        total_count = sum(e["count"] for e in self.ledger.values())
        total_cost = round(sum(e["cost_usd"] for e in self.ledger.values()), 6)
        return {
            "customers": len(self.ledger),
            "messages": total_count,
            "cost_usd": total_cost,
            "by_customer": dict(self.ledger),
        }


def wrap_sender(inner: Sender) -> CostAwareSender:
    """Build a CostAwareSender around any Sender (Mock or Cloud API)."""
    return CostAwareSender(inner=inner)