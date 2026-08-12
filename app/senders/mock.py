"""Console sender - lets the whole team build and test with no Meta account.

Same validation as the real sender, so anything that works here works on Cloud API.
"""
import logging
import sys

from app.senders.base import (
    Button,
    Row,
    Sender,
    validate_buttons,
    validate_image_card,
    validate_rows,
    validate_text,
)

log = logging.getLogger(__name__)


def _emit(text: str) -> None:
    """Print without crashing on consoles that cannot encode emoji.

    Windows terminals (and redirected logs) commonly use cp1252, which cannot
    represent "✅", "🛍️" etc. A failed print must never look like the bot
    failed, so fall back to UTF-8 bytes on the buffer.
    """
    try:
        print(text, flush=True)
    except UnicodeEncodeError:
        sys.stdout.buffer.write(
            text.encode("utf-8", errors="replace") + b"\n"
        )


class MockSender(Sender):
    def __init__(self) -> None:
        # Every outbound message, in order. Handy for assertions in tests.
        self.sent: list[dict] = []

    async def send_text(self, user_id: str, text: str) -> None:
        validate_text(text)
        self.sent.append({"to": user_id, "kind": "text", "text": text})
        _emit(f"\n[OUT -> {user_id}] {text}\n")

    async def send_buttons(self, user_id: str, body: str, buttons: list[Button]) -> None:
        validate_text(body)
        validate_buttons(buttons)
        self.sent.append({"to": user_id, "kind": "buttons", "body": body, "buttons": buttons})
        rendered = "\n".join(f"   [{b.id}] {b.title}" for b in buttons)
        _emit(f"\n[OUT -> {user_id}] {body}\n{rendered}\n")

    async def send_list(
        self,
        user_id: str,
        body: str,
        rows: list[Row],
        button_label: str = "Choose",
        header: str = "",
    ) -> None:
        validate_text(body)
        validate_rows(rows)
        self.sent.append(
            {"to": user_id, "kind": "list", "body": body, "rows": rows,
             "button_label": button_label, "header": header}
        )
        rendered = "\n".join(
            f"   [{r.id}] {r.title}" + (f" - {r.description}" if r.description else "")
            for r in rows
        )
        head = f"{header}\n" if header else ""
        _emit(f"\n[OUT -> {user_id}] {head}{body}\n   ({button_label})\n{rendered}\n")

    async def send_image_card(
        self,
        user_id: str,
        image_url: str,
        caption: str,
        link: str = "",
    ) -> None:
        validate_image_card(image_url, caption)
        self.sent.append({
            "to": user_id, "kind": "image",
            "image_url": image_url, "caption": caption, "link": link,
        })
        printed = f"\n[IMG -> {user_id}] {image_url}\n{caption}"
        if link:
            printed += f"\n   🔗 {link}"
        _emit(printed + "\n")
