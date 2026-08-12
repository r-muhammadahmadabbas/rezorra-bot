"""Field validation + failure logging for the guided order flow.

Dev 1 owns the WhatsApp-native order capture.  These are the pure "does this
look real?" checks the finalized design uses: lenient on purpose, because the
human verifying every COD order closes the loop - the bot must never block a
customer on a questionable name/address, only flag it.

Log every failed attempt (field, raw input, reason, timestamp) so the team can
measure per-field failure rates and tighten flows instead of widening retries.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

log = logging.getLogger("rezorra.order_validation")

# Names may contain letters/spaces/dots/hyphens/apostrophes, and must have at
# least 2 letters. Digits are rejected outright ("12345" is never a name).
_ALLOWED_NAME_CHARS = " .'-"
MIN_NAME_LETTERS = 2
MAX_NAME_LEN = 80

# An address must look like a location: at least 10 characters, contain a
# letter, and be >1 word ("ok", "abc", "lahore" alone are rejected).
MIN_ADDRESS_LEN = 10
MAX_ADDRESS_LEN = 500
MIN_ADDRESS_WORDS = 2


def validate_name(text: str) -> bool:
    """Return True when ``text`` plausibly looks like a customer name."""
    if not isinstance(text, str):
        return False
    text = text.strip()
    if not (MIN_NAME_LETTERS <= len(text) <= MAX_NAME_LEN):
        return False
    letters = [ch for ch in text if ch.isalpha()]
    if len(letters) < MIN_NAME_LETTERS:
        return False
    return all(
        ch.isalpha() or ch in _ALLOWED_NAME_CHARS
        for ch in text
    )


def validate_address(text: str) -> bool:
    """Return True when ``text`` plausibly looks like a delivery address."""
    if not isinstance(text, str):
        return False
    text = text.strip()
    if not (MIN_ADDRESS_LEN <= len(text) <= MAX_ADDRESS_LEN):
        return False
    if not any(ch.isalpha() for ch in text):
        return False
    # A real address reads as at least two words, not a single token.
    words = [
        w for w in text.replace(",", " ").split()
        if any(ch.isalpha() for ch in w)
    ]
    return len(words) >= MIN_ADDRESS_WORDS


def log_validation_failure(
    field: str,
    raw_input: str,
    reason: str,
    user_id: str | None = None,
) -> None:
    """Record one failed attempt for per-field fallback-rate analytics."""
    log.warning(
        "validation_failure field=%s user=%s reason=%s raw=%r time=%s",
        field,
        user_id or "-",
        reason,
        raw_input,
        datetime.now(timezone.utc).isoformat(),
    )
