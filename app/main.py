"""
FastAPI entrypoint - the WhatsApp webhook.

GET  /webhook  Meta's one-time verification handshake
POST /webhook  incoming messages
GET  /health   local sanity check

Run:
    uvicorn app.main:app --reload --port 8000
"""

import hashlib
import hmac
import json
import logging
from contextlib import asynccontextmanager

import helpers.date_helper
import helpers.file_helper
import helpers.string_helper
import helpers.validation_helper

import asyncio

from fastapi import BackgroundTasks, FastAPI, Request, Response

from app import data
from app.admin_orders import router as admin_orders_router
from app.catalog import load_catalog
from app.config import settings
from app.dedupe import seen_messages
from app.normalizer import parse_webhook
from app.router import dispatch
from app.senders import get_sender

from app.conversation.reminder_scheduler import (
    reminder_scheduler_loop,
)

# Importing this registers the integrated handler.
from app import handlers_bot  # noqa: F401


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-7s %(name)s | %(message)s",
    datefmt="%H:%M:%S",
)

log = logging.getLogger("rezorra")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Application startup and shutdown lifecycle.

    Startup:
    1. Load merchant catalog.
    2. Start reminder scheduler.

    Shutdown:
    1. Stop reminder scheduler safely.
    """

    # ---------------------------------------------------------
    # Startup
    # ---------------------------------------------------------

    source = await load_catalog()

    log.info(
        "catalog source: %s",
        source,
    )

    # Start reminder scheduler in the background.
    scheduler_task = asyncio.create_task(
        reminder_scheduler_loop()
    )

    log.info("Reminder scheduler task started.")

    try:
        yield

    finally:
        # -----------------------------------------------------
        # Shutdown
        # -----------------------------------------------------

        log.info("Stopping reminder scheduler...")

        scheduler_task.cancel()

        try:
            await scheduler_task

        except asyncio.CancelledError:
            pass

        log.info("Reminder scheduler stopped.")


app = FastAPI(
    title="Rezorra WhatsApp Bot",
    lifespan=lifespan,
)
app.include_router(admin_orders_router)


# =============================================================
# Health
# =============================================================

@app.get("/health")
async def health() -> dict:
    return {
        "status": "ok",
        "mode": settings.WHATSAPP_MODE,
        "catalog_source": data.ACTIVE.source,
        "products": len(data.ACTIVE.products),
        "faqs": len(data.ACTIVE.faqs),
    }


# =============================================================
# WhatsApp API cost report
# =============================================================

@app.get("/admin/cost-report")
async def cost_report() -> dict:
    """
    Live cost ledger from the CostAwareSender: how many messages went out,
    in-window (session) vs after-window (template), and estimated USD spend.

    Demonstrates the cost-optimisation layer for the Monday demo.
    """
    from app.senders import get_sender
    from app.senders.cost_aware import CostAwareSender

    sender = get_sender()
    if not isinstance(sender, CostAwareSender):
        return {"enabled": False, "reason": "sender is not cost-aware"}

    report = sender.cost_report()
    report["enabled"] = True
    return report


# =============================================================
# Admin catalog refresh
# =============================================================

@app.post("/admin/refresh")
async def refresh_catalog() -> dict:
    """
    Reload products/FAQs/menu from Supabase without restarting.
    """

    source = await load_catalog()

    return {
        "reloaded": True,
        "source": source,
        "products": len(data.ACTIVE.products),
        "faqs": len(data.ACTIVE.faqs),
    }


# =============================================================
# Privacy Policy
# =============================================================

# Meta requires a reachable Privacy Policy URL before an app
# can be set to Live.

PRIVACY_HTML = """
<!DOCTYPE html>
<html>
<head>
    <title>Rezorra Privacy Policy</title>
</head>
<body>
    <h1>Rezorra Privacy Policy</h1>
    <p>This page contains the privacy policy for the Rezorra application.</p>
</body>
</html>
"""


@app.get("/privacy")
async def privacy() -> Response:
    return Response(
        PRIVACY_HTML,
        media_type="text/html",
    )


# =============================================================
# WhatsApp Webhook Verification
# =============================================================

@app.get("/webhook")
async def verify(request: Request) -> Response:
    """
    Meta calls this once when you save the webhook URL
    in the App Dashboard.
    """

    params = request.query_params

    mode = params.get("hub.mode")
    token = params.get("hub.verify_token")
    challenge = params.get("hub.challenge", "")

    if (
        mode == "subscribe"
        and token == settings.WEBHOOK_VERIFY_TOKEN
    ):
        log.info("webhook verified by Meta")

        return Response(
            challenge,
            media_type="text/plain",
        )

    log.warning(
        "webhook verification failed (mode=%s)",
        mode,
    )

    return Response(
        "verification failed",
        status_code=403,
    )


# =============================================================
# WhatsApp Incoming Webhook
# =============================================================

@app.post("/webhook")
async def receive(
    request: Request,
    background: BackgroundTasks,
) -> Response:
    """
    Ack Meta immediately, then process.

    Slow replies here can cause webhook retries.
    """

    raw = await request.body()

    if not _signature_ok(
        raw,
        request.headers.get(
            "X-Hub-Signature-256",
            "",
        ),
    ):
        log.warning(
            "rejected webhook: bad signature"
        )

        return Response(
            "invalid signature",
            status_code=403,
        )

    try:
        payload = json.loads(raw)

    except json.JSONDecodeError:
        log.warning(
            "rejected webhook: body was not JSON"
        )

        return Response(
            "bad json",
            status_code=400,
        )

    background.add_task(
        _process,
        payload,
    )

    return Response(
        status_code=200,
    )


# =============================================================
# Meta Signature Verification
# =============================================================

def _signature_ok(
    raw: bytes,
    header: str,
) -> bool:
    """
    Verify X-Hub-Signature-256.

    HMAC-SHA256 of the raw request body using the
    Meta app secret as the key.

    If META_APP_SECRET is empty, verification is skipped
    so the fake-webhook script works locally.
    """

    if not settings.META_APP_SECRET:
        return True

    if not header.startswith("sha256="):
        return False

    expected = hmac.new(
        settings.META_APP_SECRET.encode(),
        raw,
        hashlib.sha256,
    ).hexdigest()

    return hmac.compare_digest(
        expected,
        header.removeprefix("sha256="),
    )


# =============================================================
# Webhook Processing
# =============================================================

async def _process(
    payload: dict,
) -> None:
    """
    Runs after the 200 response.

    Normalise the webhook, drop duplicates,
    then hand messages to the bot flow.
    """

    wa = get_sender()

    for msg in parse_webhook(payload):

        if seen_messages.already_handled(
            msg.message_id
        ):
            log.info(
                "duplicate ignored message_id=%s",
                msg.message_id,
            )
            continue

        log.info(
            "IN  <- %s type=%s value=%r",
            msg.user_id,
            msg.type,
            msg.value,
        )

        await dispatch(
            msg,
            wa,
        )
