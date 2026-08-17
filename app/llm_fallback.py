"""LLM Fallback - AI safety net before human handoff.

Dev 4 (Hasnat) owns this file.

Flow:
    MainMenuState (unrecognised message)
        └─► ask_llm()
                ├─ LLM answers normally  ──► bot sends the answer
                └─ LLM returns [HANDOFF] ──► route to HandoffState with transcript

Provider: Groq  (https://console.groq.com)
Model:    llama-3.3-70b-versatile by default (override with GROQ_MODEL in
          .env); falls back to qwen/qwen3.6-27b then llama-3.1-8b-instant
          when a key lacks access to the primary model.

The system prompt is intentionally strict: the LLM must never fabricate
answers for handoff-only topics (tracking, warranty, courier, payment).

If GROQ_API_KEY is not set in .env, ask_llm() falls back to a fast
keyword classifier that gives the same routing guarantees with no API cost.
"""
from __future__ import annotations

import os


# ---------------------------------------------------------------------------
# System prompt — strict guardrails
# ---------------------------------------------------------------------------

_SYSTEM_PROMPT = """\
You are a helpful customer support assistant for Rezorra, a Pakistani fashion \
brand that sells {categories}.

You may answer general questions about:
- Fabric types and care instructions (e.g. "what is lawn fabric?")
- General sizing and fit guidance
- Rezorra's product range and style categories
- General delivery info already on the website (e.g. "we deliver nationwide")
- Return/exchange policy overview (general info only, no case-specific decisions)

OFF-TOPIC RULES:
- If the customer asks anything completely unrelated to fashion, shopping, or Rezorra (e.g., general knowledge, math, coding, politics), you MUST output [HANDOFF:general] or politely decline to answer. Do not entertain irrelevant chat.

STRICT HANDOFF RULES — output ONLY the exact signal, nothing else:

Output [HANDOFF:order_tracking] if the customer asks:
- Where is my order / parcel / delivery?
- Order status, tracking number, dispatch update

Output [HANDOFF:warranty_returns] if the customer asks:
- How to return or exchange a specific item
- Damaged, defective, or wrong-item complaints
- Refund requests

Output [HANDOFF:courier] if the customer asks:
- Which courier company is used?
- Courier contact details or courier-specific delivery issues

Output [HANDOFF:payment] if the customer asks:
- Online payment, credit card, bank transfer, Easypaisa, JazzCash
- Payment confirmation, final order verification, auto-payment

IMPORTANT:
- Never fabricate tracking numbers, order IDs, or courier names for a specific order.
- Never confirm or deny the status of a specific customer order.
- If a topic is borderline and might require a human, output [HANDOFF:general].
- Keep answers short — 2 to 4 sentences max. This is a WhatsApp chat.
- Respond in the same language the customer used (English or Roman Urdu).
"""

# Primary model. llama-3.3-70b-versatile is the default because it answers
# without reasoning noise (qwen3.6-27b prefixes every reply with a
# "thinking" block that would leak into customer messages).
_MODEL = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")

# Walked in order when the primary model is unavailable on the API key.
_MODEL_FALLBACKS = (
    "qwen/qwen3.6-27b",
    "llama-3.1-8b-instant",
)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def ask_llm(query: str, history: list | None = None) -> str:
    """Send an unrecognised customer message to Groq (Qwen model).

    Returns:
        A plain-text answer the bot can forward directly to the customer, OR
        a ``[HANDOFF:<reason>]`` signal when the topic must go to a human.

        Falls back to :func:`_keyword_fallback` if GROQ_API_KEY is absent
        or the Groq call fails for any reason.
    """
    api_key = os.getenv("GROQ_API_KEY", "").strip()

    if not api_key:
        return _keyword_fallback(query)

    try:
        from groq import Groq  # type: ignore
        from app import data

        client = Groq(api_key=api_key)

        # Inject live categories from the database so the LLM doesn't hallucinate products we don't sell
        live_categories = ", ".join(data.ACTIVE.categories) if data.ACTIVE.categories else "fashion and clothing"
        system_content = _SYSTEM_PROMPT.format(categories=live_categories)

        # Build message list: system prompt + recent history + current query.
        messages: list[dict] = [
            {"role": "system", "content": system_content},
        ]

        if history:
            # The current query was already appended to history by the engine.
            # Slice it off (-1) so we don't send it to the LLM twice!
            for entry in history[-11:-1]:
                role = "user" if entry["role"] == "customer" else "assistant"
                messages.append({
                    "role": role,
                    "content": entry["text"],
                })

        messages.append({"role": "user", "content": query})

        # Try the configured model, then known-good fallbacks. A key may
        # not have access to every model (404), so we walk the chain.
        response = None
        last_error: Exception | None = None
        for model in (_MODEL, *_MODEL_FALLBACKS):
            try:
                response = client.chat.completions.create(
                    model=model,
                    messages=messages,
                    max_tokens=2048,
                    temperature=0.3,
                )
                break
            except Exception as exc:  # model not found, quota, transient
                last_error = exc
                continue

        if response is None:
            raise RuntimeError("all Groq models failed") from last_error

        reply_text = response.choices[0].message.content.strip()
        
        # Remove any <think> blocks (e.g. from DeepSeek/Qwen reasoning models)
        import re
        reply_text = re.sub(r'<think>.*?</think>', '', reply_text, flags=re.DOTALL).strip()
        
        return reply_text

    except Exception:
        # Network error, quota exceeded, library not installed, etc.
        return _keyword_fallback(query)


# ---------------------------------------------------------------------------
# Keyword-based fallback (no API key required)
# ---------------------------------------------------------------------------

_TRACKING_KEYWORDS = {
    "track", "tracking", "where is my order", "where is my parcel",
    "order status", "dispatch", "shipped", "parcel", "delivery status",
    "order kahan", "kahan hai", "mera order", "order ka status",
    "order track", "mera parcel",
}

_WARRANTY_KEYWORDS = {
    "return", "exchange", "refund", "warranty", "damaged", "defective",
    "wrong item", "wrong product", "wapas", "wapas karna", "replace",
    "replacement", "broken", "torn",
}

_COURIER_KEYWORDS = {
    "courier", "leopards", "tcs", "trax", "postex", "bluex", "m&p",
    "delivery company", "which courier", "courier number",
}

_PAYMENT_KEYWORDS = {
    "payment", "online payment", "credit card", "bank transfer",
    "pay online", "easypaisa", "jazzcash", "payment method",
    "confirm order payment", "verify order", "final confirmation",
    "payment confirm", "auto pay",
}


def _keyword_fallback(query: str) -> str:
    """Rule-based intent classifier.

    Used when Groq is unavailable. Guarantees correct routing for the
    four handoff-only topics with zero API cost.
    """
    q = query.lower()

    if any(kw in q for kw in _TRACKING_KEYWORDS):
        return "[HANDOFF:order_tracking]"

    if any(kw in q for kw in _WARRANTY_KEYWORDS):
        return "[HANDOFF:warranty_returns]"

    if any(kw in q for kw in _COURIER_KEYWORDS):
        return "[HANDOFF:courier]"

    if any(kw in q for kw in _PAYMENT_KEYWORDS):
        return "[HANDOFF:payment]"

    # Cannot classify — let a human handle it.
    return "[HANDOFF:general]"
