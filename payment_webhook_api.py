"""
Production blueprint: Idempotent Checkout & Webhook Verification API (FastAPI).
Supports HMAC-SHA256 webhook signature validation (Stripe / Crypto gateways),
SQLite order ledger, and Telegram receipt dispatch. Zero hardcoded secrets.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import sqlite3
import urllib.parse
import urllib.request
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Request

DB_PATH = Path(os.getenv("ORDERS_DB_PATH", "orders.db"))
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "").strip()
TG_BOT_TOKEN = os.getenv("TG_BOT_TOKEN", "").strip()
TG_ADMIN_CHAT_ID = os.getenv("TG_ADMIN_CHAT_ID", "").strip()

app = FastAPI(title="Payment Webhook & Order Ledger API", version="1.0.0")


def init_db() -> None:
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS payment_events (
                event_id TEXT PRIMARY KEY,
                order_id TEXT NOT NULL,
                amount_usd REAL NOT NULL,
                currency TEXT NOT NULL,
                status TEXT NOT NULL,
                received_at TEXT NOT NULL
            )
            """
        )
        conn.commit()


def verify_signature(raw_body: bytes, signature_header: str) -> bool:
    if not WEBHOOK_SECRET:
        return False
    expected = hmac.new(
        WEBHOOK_SECRET.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, signature_header.strip())


def record_event_idempotent(
    event_id: str,
    order_id: str,
    amount_usd: float,
    currency: str,
    status: str,
) -> bool:
    """Returns True if inserted newly, False if event_id was already processed."""
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with closing(sqlite3.connect(DB_PATH)) as conn:
        try:
            conn.execute(
                """
                INSERT INTO payment_events (event_id, order_id, amount_usd, currency, status, received_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (event_id, order_id, amount_usd, currency, status, now),
            )
            conn.commit()
            return True
        except sqlite3.IntegrityError:
            return False


def send_tg_receipt(order_id: str, amount_usd: float, currency: str) -> bool:
    if not (TG_BOT_TOKEN and TG_ADMIN_CHAT_ID):
        return False
    text = f"Payment confirmed\nOrder: {order_id}\nAmount: ${amount_usd:.2f} ({currency})"
    data = urllib.parse.urlencode({"chat_id": TG_ADMIN_CHAT_ID, "text": text}).encode("utf-8")
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendMessage",
        data=data,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            return 200 <= resp.status < 300
    except Exception:
        return False


@app.on_event("startup")
def on_startup() -> None:
    init_db()


@app.post("/webhooks/payment")
async def payment_webhook(
    request: Request,
    x_webhook_signature: str = Header(default=""),
) -> dict[str, Any]:
    raw = await request.body()
    if WEBHOOK_SECRET and not verify_signature(raw, x_webhook_signature):
        raise HTTPException(status_code=401, detail="Invalid webhook signature.")

    payload = json.loads(raw.decode("utf-8"))
    event_id = str(payload.get("event_id", "")).strip()
    order_id = str(payload.get("order_id", "")).strip()
    amount = float(payload.get("amount_usd", 0.0))
    currency = str(payload.get("currency", "USDT")).upper()
    status = str(payload.get("status", "paid")).lower()

    if not event_id or not order_id or amount <= 0:
        raise HTTPException(status_code=422, detail="Missing event_id, order_id, or valid amount_usd.")

    inserted = record_event_idempotent(event_id, order_id, amount, currency, status)
    if not inserted:
        return {"ok": True, "duplicate": True, "event_id": event_id}

    tg_sent = send_tg_receipt(order_id, amount, currency) if status == "paid" else False
    return {
        "ok": True,
        "duplicate": False,
        "event_id": event_id,
        "order_id": order_id,
        "telegram_notified": tg_sent,
    }
