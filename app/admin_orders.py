"""Token-guarded administrative order queries and export retry endpoint."""
from __future__ import annotations

import hmac
import os
from contextlib import asynccontextmanager

from fastapi import APIRouter, Depends, Header, HTTPException, Query

from app.db.engine import get_session_factory
from app.db.services import get_order, list_orders
from app.google_sheets import export_confirmed_order


router = APIRouter(prefix="/admin/orders", tags=["admin-orders"])


async def require_admin_token(x_admin_token: str | None = Header(default=None)) -> None:
    expected = os.getenv("ADMIN_API_TOKEN", "").strip()
    if not expected:
        raise HTTPException(status_code=503, detail="Admin API is not configured")
    if not x_admin_token or not hmac.compare_digest(x_admin_token, expected):
        raise HTTPException(status_code=401, detail="Invalid admin token")


@asynccontextmanager
async def _session():
    factory = get_session_factory()
    if factory is None:
        raise HTTPException(status_code=503, detail="Database is not configured")
    async with factory() as db:
        yield db


def _serialize(order) -> dict:
    return {
        "id": str(order.id),
        "checkout_key": order.checkout_key,
        "business_id": str(order.business_id),
        "customer": {
            "id": str(order.customer.id),
            "name": order.customer.name,
            "whatsapp_number": order.customer.whatsapp_number,
        } if order.customer else None,
        "status": order.status,
        "payment_method": order.payment_method,
        "delivery_address": order.delivery_address,
        "currency": order.currency,
        "subtotal": float(order.subtotal) if order.subtotal is not None else None,
        "total": float(order.total) if order.total is not None else None,
        "confirmation_pending_at": order.confirmation_pending_at,
        "confirmed_at": order.confirmed_at,
        "cancelled_at": order.cancelled_at,
        "sheet_export_status": order.sheet_export_status,
        "sheet_export_error": order.sheet_export_error,
        "sheet_exported_at": order.sheet_exported_at,
        "items": [
            {
                "id": str(item.id),
                "product_id": str(item.product_id) if item.product_id else None,
                "variant_id": str(item.variant_id) if item.variant_id else None,
                "product_name": item.product_name,
                "quantity": item.quantity,
                "unit_price": float(item.unit_price) if item.unit_price is not None else None,
            }
            for item in order.items
        ],
        "created_at": order.created_at,
        "updated_at": order.updated_at,
    }


@router.get("", dependencies=[Depends(require_admin_token)])
async def query_orders(
    status: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict:
    try:
        async with _session() as db:
            orders = await list_orders(db, status=status, limit=limit, offset=offset)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"items": [_serialize(order) for order in orders], "limit": limit, "offset": offset}


@router.get("/{order_id}", dependencies=[Depends(require_admin_token)])
async def retrieve_order(order_id: str) -> dict:
    async with _session() as db:
        order = await get_order(db, order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    return _serialize(order)


@router.post("/{order_id}/export", dependencies=[Depends(require_admin_token)])
async def retry_order_export(order_id: str) -> dict:
    async with _session() as db:
        order = await get_order(db, order_id)
        if order is None:
            raise HTTPException(status_code=404, detail="Order not found")
        if order.status != "confirmed":
            raise HTTPException(status_code=409, detail="Only confirmed orders can be exported")
        exported = await export_confirmed_order(db, order)
        await db.commit()
        status = order.sheet_export_status
        error = order.sheet_export_error
    return {"order_id": order_id, "exported": exported, "status": status, "error": error}
