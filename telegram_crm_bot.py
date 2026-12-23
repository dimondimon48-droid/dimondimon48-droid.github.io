"""
Production blueprint: Telegram Lead & CRM Bot (aiogram 3 + SQLite + CSV export + Webhook).
Demo engineering project by Dmitry Kvon — configure BOT_TOKEN & ADMIN_CHAT_ID via env vars.
"""

from __future__ import annotations

import asyncio
import csv
import io
import os
import sqlite3
import urllib.request
import json
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

DB_PATH = Path(os.getenv("BOT_DB_PATH", "leads.db"))
ADMIN_CHAT_ID = int(os.getenv("ADMIN_CHAT_ID", "0"))
SHEETS_WEBHOOK_URL = os.getenv("SHEETS_WEBHOOK_URL", "").strip()

router = Router()


class LeadFlow(StatesGroup):
    name = State()
    service = State()
    budget = State()
    details = State()


def init_db() -> None:
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS leads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tg_user_id INTEGER NOT NULL,
                username TEXT,
                name TEXT NOT NULL,
                service TEXT NOT NULL,
                budget TEXT NOT NULL,
                details TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'new',
                created_at TEXT NOT NULL
            )
            """
        )
        conn.commit()


def save_lead(
    tg_user_id: int,
    username: str,
    name: str,
    service: str,
    budget: str,
    details: str,
) -> int:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with closing(sqlite3.connect(DB_PATH)) as conn:
        cur = conn.execute(
            """
            INSERT INTO leads (tg_user_id, username, name, service, budget, details, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 'new', ?)
            """,
            (tg_user_id, username, name, service, budget, details, now),
        )
        conn.commit()
        return int(cur.lastrowid)


def fetch_leads(limit: int = 500) -> list[tuple]:
    with closing(sqlite3.connect(DB_PATH)) as conn:
        cur = conn.execute(
            "SELECT id, created_at, name, username, service, budget, status, details "
            "FROM leads ORDER BY id DESC LIMIT ?",
            (limit,),
        )
        return list(cur.fetchall())


def push_to_webhook(payload: dict) -> bool:
    if not SHEETS_WEBHOOK_URL:
        return False
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        SHEETS_WEBHOOK_URL,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            return 200 <= resp.status < 300
    except Exception:
        return False


def main_menu_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🚀 Start a Project", callback_data="lead:start")],
            [
                InlineKeyboardButton(text="🤖 Bot Automation", callback_data="info:bots"),
                InlineKeyboardButton(text="🧠 AI & RAG", callback_data="info:ai"),
            ],
        ]
    )


def service_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Telegram Bot / Mini App", callback_data="svc:Telegram Bot")],
            [InlineKeyboardButton(text="AI Chatbot / n8n Flow", callback_data="svc:AI Automation")],
            [InlineKeyboardButton(text="Python Scraper / Sheets", callback_data="svc:Python & Data")],
            [InlineKeyboardButton(text="Web App / Bug Fix", callback_data="svc:Web Development")],
        ]
    )


def budget_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="$150–$500", callback_data="bud:$150-$500"),
                InlineKeyboardButton(text="$500–$1,500", callback_data="bud:$500-$1,500"),
            ],
            [InlineKeyboardButton(text="$1,500+ / Retainer", callback_data="bud:$1,500+")],
        ]
    )


@router.message(CommandStart())
async def cmd_start(message: Message) -> None:
    await message.answer(
        "Welcome! I capture project inquiries, sync them to Google Sheets / CRM, "
        "and notify the team instantly.\n\nChoose an option below:",
        reply_markup=main_menu_kb(),
    )


@router.callback_query(F.data == "lead:start")
async def start_lead(call: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(LeadFlow.name)
    await call.message.answer("What is your name?")
    await call.answer()


@router.message(LeadFlow.name)
async def capture_name(message: Message, state: FSMContext) -> None:
    await state.update_data(name=(message.text or "").strip()[:100])
    await state.set_state(LeadFlow.service)
    await message.answer("Which solution are you looking for?", reply_markup=service_kb())


@router.callback_query(LeadFlow.service, F.data.startswith("svc:"))
async def capture_service(call: CallbackQuery, state: FSMContext) -> None:
    await state.update_data(service=call.data.split(":", 1)[1])
    await state.set_state(LeadFlow.budget)
    await call.message.answer("Estimated budget range?", reply_markup=budget_kb())
    await call.answer()


@router.callback_query(LeadFlow.budget, F.data.startswith("bud:"))
async def capture_budget(call: CallbackQuery, state: FSMContext) -> None:
    await state.update_data(budget=call.data.split(":", 1)[1])
    await state.set_state(LeadFlow.details)
    await call.message.answer("Briefly describe your goal or bottleneck:")
    await call.answer()


@router.message(LeadFlow.details)
async def capture_details(message: Message, state: FSMContext, bot: Bot) -> None:
    data = await state.get_data()
    details = (message.text or "").strip()[:1500]
    username = message.from_user.username or ""
    lead_id = save_lead(
        tg_user_id=message.from_user.id,
        username=username,
        name=data["name"],
        service=data["service"],
        budget=data["budget"],
        details=details,
    )
    await state.clear()

    synced = await asyncio.to_thread(
        push_to_webhook,
        {
            "lead_id": lead_id,
            "name": data["name"],
            "username": f"@{username}" if username else "",
            "service": data["service"],
            "budget": data["budget"],
            "details": details,
        },
    )

    await message.answer(
        f"Thanks, {data['name']}! Your request (#{lead_id}) has been logged. "
        "We'll review it and reply with a clear plan and timeline."
    )

    if ADMIN_CHAT_ID:
        sync_label = "Sheets: synced" if synced else "Sheets: webhook skipped"
        await bot.send_message(
            ADMIN_CHAT_ID,
            f"New Lead #{lead_id}\n"
            f"Name: {data['name']} ({'@' + username if username else 'no username'})\n"
            f"Service: {data['service']} | Budget: {data['budget']}\n"
            f"{sync_label}\n\n{details}",
        )


@router.message(Command("export_csv"))
async def cmd_export_csv(message: Message) -> None:
    if ADMIN_CHAT_ID and message.from_user.id != ADMIN_CHAT_ID:
        await message.answer("Admin access only.")
        return
    rows = fetch_leads()
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["id", "created_at", "name", "username", "service", "budget", "status", "details"])
    writer.writerows(rows)
    payload = BufferedInputFile(buf.getvalue().encode("utf-8"), filename="leads_export.csv")
    await message.answer_document(payload, caption=f"Exported {len(rows)} lead(s).")


async def main() -> None:
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError("Set BOT_TOKEN environment variable before running.")
    init_db()
    dp = Dispatcher()
    dp.include_router(router)
    bot = Bot(token=token)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
