"""Idempotent confirmed-order export to Google Sheets.

Credentials are read only from environment configuration.  The synchronous
gspread client is executed in a worker thread so webhook handling stays async.
"""
from __future__ import annotations

import asyncio
import os
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Order
from app.db.services import record_sheet_export


HEADERS = [
    "Order ID",
    "Confirmed At (UTC)",
    "Customer Name",
    "WhatsApp Number",
    "Product",
    "Quantity",
    "Delivery Address",
    "Amount",
    "Currency",
    "Status",
]


def sheet_settings() -> tuple[str, str, str] | None:
    credentials = os.getenv("GOOGLE_SERVICE_ACCOUNT_FILE", "").strip()
    sheet_id = os.getenv("GOOGLE_SHEET_ID", "").strip()
    worksheet = os.getenv("GOOGLE_SHEET_WORKSHEET", "Confirmed Orders").strip()
    if not credentials or not sheet_id:
        return None
    return credentials, sheet_id, worksheet or "Confirmed Orders"


def build_order_row(order: Order) -> list[str | int | float]:
    customer = order.customer
    items = list(order.items or [])
    product = ", ".join(item.product_name for item in items)
    quantity = sum(item.quantity for item in items)
    amount = order.total if order.total is not None else order.subtotal
    if isinstance(amount, Decimal):
        amount = float(amount)
    return [
        str(order.id),
        order.confirmed_at.isoformat() if order.confirmed_at else "",
        (customer.name or "") if customer else "",
        customer.whatsapp_number if customer else "",
        product,
        quantity,
        order.delivery_address,
        amount if amount is not None else "",
        order.currency,
        order.status,
    ]


def _append_if_missing(settings: tuple[str, str, str], row: list) -> bool:
    try:
        import gspread
    except ImportError as exc:  # pragma: no cover - deployment configuration
        raise RuntimeError("gspread is not installed") from exc

    credentials, sheet_id, worksheet_name = settings
    client = gspread.service_account(filename=credentials)
    spreadsheet = client.open_by_key(sheet_id)
    try:
        worksheet = spreadsheet.worksheet(worksheet_name)
    except gspread.WorksheetNotFound:
        worksheet = spreadsheet.add_worksheet(
            title=worksheet_name, rows=1000, cols=len(HEADERS)
        )

    first_column = worksheet.col_values(1)
    if not first_column:
        worksheet.append_row(HEADERS, value_input_option="RAW")
        first_column = HEADERS[:1]
    if str(row[0]) in first_column:
        return False
    worksheet.append_row(row, value_input_option="USER_ENTERED")
    return True


async def export_confirmed_order(db: AsyncSession, order: Order) -> bool:
    """Export once and persist success/failure without changing confirmation."""
    if order.status != "confirmed":
        raise ValueError("only confirmed orders can be exported")
    settings = sheet_settings()
    if settings is None:
        await record_sheet_export(
            db,
            order,
            status="not_configured",
            error="Google Sheets credentials or sheet ID are not configured",
        )
        return False

    try:
        row = build_order_row(order)
        await asyncio.to_thread(_append_if_missing, settings, row)
    except Exception as exc:
        await record_sheet_export(db, order, status="failed", error=str(exc))
        return False

    await record_sheet_export(db, order, status="exported")
    return True
