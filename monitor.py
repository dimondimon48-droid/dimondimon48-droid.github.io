#!/usr/bin/env python3
"""
Multi-platform freelance & remote order monitor (stdlib Python 3.13, zero pip deps).

Sources:
  1. Freelancer.com JSON API (multi-query, deduplicated)
  2. FL.ru RSS
  3. Freelancehunt RSS
  4. CryptoJobsList RSS
  5. RemoteOK JSON API
  6. Remotive JSON API
  7. WeWorkRemotely RSS

Usage:
  py monitor.py --once
  py monitor.py --watch --interval 300
  py monitor.py --once --min-score 50
  py monitor.py --watch --config config.json
"""

from __future__ import annotations

import argparse
import concurrent.futures
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Ensure UTF-8 console output on Windows PowerShell / cmd.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

BASE_DIR = Path(__file__).resolve().parent
ORDERS_JSON_PATH = BASE_DIR / "orders_latest.json"
ORDERS_MD_PATH = BASE_DIR / "orders_latest.md"
SEEN_PATH = BASE_DIR / "seen_orders.json"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

FREELANCER_QUERIES = [
    "python",
    "telegram bot",
    "automation",
    "ai chatbot",
    "google sheets excel",
    "web scraping",
    "react nextjs",
    "fastapi django",
    "n8n zapier",
    "saas dashboard",
    "api integration",
]

NICHE_KEYWORDS: dict[str, list[str]] = {
    "bots_python": [
        "telegram",
        "tg bot",
        "aiogram",
        "telebot",
        "python",
        "парсер",
        "парсинг",
        "scraper",
        "scraping",
        "selenium",
        "playwright",
        "automation",
        "автоматизац",
        "скрипт",
        "script",
        "bot",
        "бот",
        "discord bot",
        "whatsapp bot",
    ],
    "ai_automation": [
        "ai",
        "llm",
        "openai",
        "chatgpt",
        "gpt",
        "gemini",
        "claude",
        "rag",
        "langchain",
        "n8n",
        "make.com",
        "zapier",
        "chatbot",
        "чат-бот",
        "ии",
        "нейросет",
        "crm",
        "webhook",
        "api integration",
        "интеграц",
    ],
    "sheets_data": [
        "excel",
        "google sheets",
        "гугл таблиц",
        "таблиц",
        "apps script",
        "vba",
        "макрос",
        "csv",
        "dashboard",
        "дашборд",
        "power bi",
        "airtable",
        "notion",
        "data processing",
        "обработк",
    ],
    "web_dev": [
        "react",
        "next.js",
        "nextjs",
        "vue",
        "html",
        "css",
        "javascript",
        "typescript",
        "landing",
        "лендинг",
        "верстк",
        "вёрстк",
        "сайт",
        "wordpress",
        "tilda",
        "web app",
        "frontend",
        "backend",
        "fastapi",
        "django",
        "flask",
        "bug fix",
        "доработк",
        "правк",
    ],
}

NICHE_LABELS: dict[str, str] = {
    "bots_python": "Bots & Python",
    "ai_automation": "AI & Automation",
    "sheets_data": "Sheets & Data",
    "web_dev": "Web Dev",
}

NEGATIVE_KEYWORDS = [
    "3d max",
    "photoshop",
    "логотип",
    "видеомонтаж",
    "копирайтер",
    "озвучка",
    "перевод текста",
    "smm",
    "таргетолог",
    "авитолог",
    "voice recording",
    "voice talent",
    "audio services",
    "cold calling",
    "telemarketing",
    "video production",
    "after effects",
    "silent ai avatar",
    "медиабайер",
    "арбитражник",
    "дизайн интерфейсов",
    "ui/ux дизайн",
    "ui/ux-дизайнер",
    "sales development",
    "lead generation",
    "agency resellers",
    "email marketing",
    "copywriting",
    "arabic",
    "profit-sharing",
    "mechanical engineering",
    "calculix",
    "fea specialist",
    "license your existing",
    "validation check",
    "account manager",
    "strategic planning",
    "technical accounting",
    "b2b marketing",
    "game assistant",
    "ии видео",
    "мем",
]

JOB_BOARD_SOURCES = {"RemoteOK", "Remotive", "WeWorkRemotely", "CryptoJobsList"}

JOB_BOARD_TECH_TITLE_KEYWORDS = [
    "engineer",
    "developer",
    "python",
    "ai",
    "automation",
    "full stack",
    "fullstack",
    "frontend",
    "front-end",
    "backend",
    "back-end",
    "bot",
    "data",
    "react",
    "node",
    "web",
    "software",
    "typescript",
    "javascript",
    "llm",
    "ml ",
    "devops",
    "solidity",
    "smart contract",
    "analyst",
    "architect",
]

STRONG_TECH_KEYWORDS = [
    "python",
    "telegram",
    "aiogram",
    "telebot",
    "react",
    "next.js",
    "nextjs",
    "typescript",
    "javascript",
    "fastapi",
    "django",
    "flask",
    "openai",
    "llm",
    "langchain",
    "n8n",
    "apps script",
    "парсер",
    "парсинг",
    "scraping",
    "scraper",
    "selenium",
    "playwright",
    "webhook",
    "api integration",
    "интеграц",
]

DIRECT_FREELANCE_SOURCES = {"Freelancer.com", "FL.ru", "Freelancehunt"}

TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")
FL_BUDGET_RE = re.compile(r"\(\s*Бюджет\s*:\s*([^)]+)\)", re.IGNORECASE)
FH_BUDGET_RE = re.compile(
    r"[-–—]\s*(\d[\d\s.,]*\s*(?:UAH|USD|EUR|RUB|PLN|KZT|₽|\$|€|₴))\s*$",
    re.IGNORECASE,
)


@dataclass
class Order:
    id: str
    source: str
    title: str
    url: str
    budget_text: str = "Not specified"
    budget_usd_min: float = 0.0
    budget_usd_max: float = 0.0
    bid_count: int | None = None
    published: str = ""
    category: str = ""
    tags: list[str] = field(default_factory=list)
    snippet: str = ""
    niches: list[str] = field(default_factory=list)
    score: int = 0
    crypto_friendly: bool = False
    high_ticket: bool = False


def clean_text(raw: str | None, max_len: int = 0) -> str:
    if not raw:
        return ""
    text = html.unescape(str(raw))
    text = TAG_RE.sub(" ", text)
    text = html.unescape(text)
    text = WS_RE.sub(" ", text).strip()
    if max_len > 0 and len(text) > max_len:
        text = text[: max_len - 3].rstrip() + "..."
    return text


def http_get(url: str, timeout: int = 12) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json, application/xml, text/xml, */*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9,ru;q=0.8",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def keyword_matches(text_lower: str, kw: str) -> bool:
    """Use word boundaries for short keywords so 'ai'/'bot'/'бот'/'ии' don't match inside unrelated words."""
    if kw in {"бот", "ии", "ai", "llm", "gpt", "rag", "n8n", "vba", "csv", "crm", "vue", "css", "bot", "sql"}:
        if kw == "бот":
            # Match бот, бота, боту, ботом, боте, ботов, боты — NOT работа/разработка/доработка
            return re.search(r"(?<![a-zа-яё0-9])бот(?:а|у|ом|е|ы|ов|ами|ах)?(?![a-zа-яё0-9])", text_lower) is not None
        if kw == "ии":
            return re.search(r"(?<![a-zа-яё0-9])ии(?:[-–](?:бот|агент|код|модел|сервис|автомат))?(?![a-zа-яё0-9])", text_lower) is not None
        return re.search(rf"(?<![a-z0-9]){re.escape(kw)}(?![a-z0-9])", text_lower) is not None
    if kw.isascii() and len(kw) <= 3 and kw.isalpha():
        return re.search(rf"(?<![a-z0-9]){re.escape(kw)}(?![a-z0-9])", text_lower) is not None
    return kw in text_lower


def parse_number(num_str: str) -> float:
    cleaned = num_str.replace(" ", "").replace("\u00a0", "").replace(",", "")
    try:
        return float(cleaned)
    except ValueError:
        return 0.0


def estimate_usd_from_budget_text(text: str) -> float:
    if not text:
        return 0.0
    m_num = re.search(r"(\d[\d\s\u00a0.,]*)", text)
    if not m_num:
        return 0.0
    amount = parse_number(m_num.group(1))
    if amount <= 0:
        return 0.0
    t = text.upper()
    if "USD" in t or "$" in t:
        return amount
    if "EUR" in t or "€" in t:
        return amount * 1.1
    if "RUB" in t or "₽" in t or "РУБ" in t or "&#8381;" in t:
        return amount / 90.0
    if "UAH" in t or "ГРН" in t or "₴" in t:
        return amount / 41.0
    if "PLN" in t:
        return amount / 4.0
    if "KZT" in t:
        return amount / 500.0
    return 0.0


def fetch_freelancer() -> list[Order]:
    orders_by_id: dict[int, Order] = {}
    errors: list[str] = []

    def fetch_query(q: str) -> list[dict[str, Any]]:
        encoded = urllib.parse.quote_plus(q)
        url = (
            "https://www.freelancer.com/api/projects/0.1/projects/active/"
            f"?limit=20&job_details=true&full_description=true&query={encoded}"
        )
        data = json.loads(http_get(url, timeout=12))
        return (data.get("result") or {}).get("projects") or []

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        future_map = {pool.submit(fetch_query, q): q for q in FREELANCER_QUERIES}
        for fut in concurrent.futures.as_completed(future_map):
            q = future_map[fut]
            try:
                projects = fut.result()
            except Exception as exc:
                errors.append(f"{q}: {exc}")
                continue
            for p in projects:
                pid = p.get("id")
                if not pid or pid in orders_by_id:
                    continue
                seo_url = p.get("seo_url") or ""
                if not seo_url:
                    continue
                currency = p.get("currency") or {}
                code = currency.get("code") or "USD"
                sign = currency.get("sign") or ""
                ex_rate = currency.get("exchange_rate")
                try:
                    rate = float(ex_rate) if ex_rate is not None else 1.0
                except (TypeError, ValueError):
                    rate = 1.0

                budget = p.get("budget") or {}
                bmin = float(budget.get("minimum") or 0.0)
                bmax = float(budget.get("maximum") or 0.0)
                usd_min = round(bmin * rate, 1) if bmin > 0 else 0.0
                usd_max = round(bmax * rate, 1) if bmax > 0 else 0.0

                bid_stats = p.get("bid_stats") or {}
                bid_count = bid_stats.get("bid_count")
                if bid_count is not None:
                    try:
                        bid_count = int(bid_count)
                    except (TypeError, ValueError):
                        bid_count = None

                # Filter low-budget or heavily crowded projects.
                if usd_max > 0 and usd_max < 25:
                    continue
                if bid_count is not None and bid_count > 45:
                    continue

                if bmin > 0 or bmax > 0:
                    orig = f"{sign}{bmin:,.0f}-{sign}{bmax:,.0f} {code}" if sign else f"{bmin:,.0f}-{bmax:,.0f} {code}"
                    if code == "USD":
                        budget_text = f"${bmin:,.0f}-${bmax:,.0f} USD"
                    else:
                        budget_text = f"{orig} (~${usd_min:,.0f}-${usd_max:,.0f} USD)"
                else:
                    budget_text = "Negotiable"

                ptype = p.get("type") or ""
                if ptype == "hourly" and budget_text != "Negotiable":
                    budget_text += "/hr"

                jobs = [j.get("name", "") for j in (p.get("jobs") or []) if isinstance(j, dict)]
                ts = p.get("time_submitted")
                published = ""
                if ts:
                    try:
                        published = datetime.fromtimestamp(float(ts), tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
                    except (TypeError, ValueError, OSError):
                        published = ""

                desc = clean_text(p.get("description") or p.get("preview_description") or "", max_len=280)
                title = clean_text(p.get("title") or "", max_len=140)
                orders_by_id[pid] = Order(
                    id=f"freelancer:{pid}",
                    source="Freelancer.com",
                    title=title,
                    url=f"https://www.freelancer.com/projects/{seo_url.lstrip('/')}",
                    budget_text=budget_text,
                    budget_usd_min=usd_min,
                    budget_usd_max=usd_max,
                    bid_count=bid_count,
                    published=published,
                    category=", ".join(jobs[:4]),
                    tags=[j for j in jobs if j],
                    snippet=desc,
                )

    if errors and not orders_by_id:
        raise RuntimeError("; ".join(errors))
    if errors:
        print(f"[warn] Freelancer.com partial errors: {'; '.join(errors)}", file=sys.stderr)
    return list(orders_by_id.values())


def _xml_text(elem: ET.Element, tag: str) -> str:
    child = elem.find(tag)
    return child.text.strip() if child is not None and child.text else ""


def fetch_fl_ru() -> list[Order]:
    xml_data = http_get("https://www.fl.ru/rss/all.xml", timeout=12)
    root = ET.fromstring(xml_data)
    orders: list[Order] = []
    for item in root.findall(".//item"):
        raw_title = html.unescape(_xml_text(item, "title"))
        link = _xml_text(item, "link")
        guid = _xml_text(item, "guid") or link
        if not link:
            continue
        budget_text = "По договорённости"
        budget_usd = 0.0
        m = FL_BUDGET_RE.search(raw_title)
        if m:
            b_clean = clean_text(m.group(1))
            budget_text = b_clean
            budget_usd = estimate_usd_from_budget_text(b_clean)
            raw_title = FL_BUDGET_RE.sub("", raw_title).strip()
        title = clean_text(raw_title, max_len=140)
        desc = clean_text(_xml_text(item, "description"), max_len=280)
        category = clean_text(_xml_text(item, "category"))
        pub_date = clean_text(_xml_text(item, "pubDate"))
        orders.append(
            Order(
                id=f"fl:{guid}",
                source="FL.ru",
                title=title,
                url=link,
                budget_text=budget_text,
                budget_usd_min=budget_usd,
                budget_usd_max=budget_usd,
                published=pub_date,
                category=category,
                tags=[category] if category else [],
                snippet=desc,
            )
        )
    return orders


def fetch_freelancehunt() -> list[Order]:
    xml_data = http_get("https://freelancehunt.com/projects.rss", timeout=12)
    root = ET.fromstring(xml_data)
    orders: list[Order] = []
    for item in root.findall(".//item"):
        raw_title = html.unescape(_xml_text(item, "title"))
        link = _xml_text(item, "link")
        guid = _xml_text(item, "guid") or link
        if not link:
            continue
        budget_text = "По договорённости"
        budget_usd = 0.0
        m = FH_BUDGET_RE.search(raw_title)
        if m:
            b_clean = clean_text(m.group(1))
            budget_text = b_clean
            budget_usd = estimate_usd_from_budget_text(b_clean)
            raw_title = raw_title[: m.start()].strip()
        title = clean_text(raw_title, max_len=140)
        desc = clean_text(_xml_text(item, "description"), max_len=280)
        category = clean_text(_xml_text(item, "category"))
        pub_date = clean_text(_xml_text(item, "pubDate"))
        orders.append(
            Order(
                id=f"freelancehunt:{guid}",
                source="Freelancehunt",
                title=title,
                url=link,
                budget_text=budget_text,
                budget_usd_min=budget_usd,
                budget_usd_max=budget_usd,
                published=pub_date,
                category=category,
                tags=[category] if category else [],
                snippet=desc,
            )
        )
    return orders


def fetch_cryptojobslist() -> list[Order]:
    xml_data = http_get("https://cryptojobslist.com/rss", timeout=12)
    root = ET.fromstring(xml_data)
    orders: list[Order] = []
    ns = {
        "dc": "http://purl.org/dc/elements/1.1/",
        "media": "http://search.yahoo.com/mrss/",
    }
    for item in root.findall(".//item"):
        title = clean_text(_xml_text(item, "title"), max_len=140)
        link = _xml_text(item, "link")
        guid = _xml_text(item, "guid") or link
        if not link:
            continue
        creator_el = item.find("dc:creator", ns)
        loc_el = item.find("media:location", ns)
        company = clean_text(creator_el.text if creator_el is not None else "")
        location = clean_text(loc_el.text if loc_el is not None else "")
        desc = clean_text(_xml_text(item, "description"), max_len=240)
        pub_date = clean_text(_xml_text(item, "pubDate"))
        cat_parts = [p for p in [company, location] if p]
        orders.append(
            Order(
                id=f"cryptojobslist:{guid}",
                source="CryptoJobsList",
                title=title,
                url=link,
                budget_text="Crypto / USDT (see listing)",
                published=pub_date,
                category=" | ".join(cat_parts),
                tags=["crypto", "usdt", company] if company else ["crypto", "usdt"],
                snippet=desc,
                crypto_friendly=True,
            )
        )
    return orders


def fetch_remoteok() -> list[Order]:
    data = json.loads(http_get("https://remoteok.com/api", timeout=12))
    orders: list[Order] = []
    if not isinstance(data, list):
        return orders
    for item in data[1:]:  # Skip index 0 legal metadata object.
        if not isinstance(item, dict):
            continue
        jid = item.get("id") or item.get("slug") or ""
        title = clean_text(item.get("position") or "", max_len=140)
        url = item.get("url") or item.get("apply_url") or ""
        if not title or not url:
            continue
        company = clean_text(item.get("company") or "")
        tags = [str(t) for t in (item.get("tags") or []) if t]
        smin = float(item.get("salary_min") or 0.0)
        smax = float(item.get("salary_max") or 0.0)
        if smin > 0 or smax > 0:
            budget_text = f"${smin:,.0f}-${smax:,.0f}/yr"
            # Treat annualized remote roles conservatively for freelance score scaling.
            usd_min = round(smin / 12.0, 0) if smin > 0 else 0.0
            usd_max = round(smax / 12.0, 0) if smax > 0 else 0.0
        else:
            budget_text = "Not specified"
            usd_min = usd_max = 0.0
        desc = clean_text(item.get("description") or "", max_len=240)
        pub = clean_text(item.get("date") or "")
        orders.append(
            Order(
                id=f"remoteok:{jid}",
                source="RemoteOK",
                title=f"{title} ({company})" if company else title,
                url=url,
                budget_text=budget_text,
                budget_usd_min=usd_min,
                budget_usd_max=usd_max,
                published=pub,
                category=company,
                tags=tags,
                snippet=desc,
            )
        )
    return orders


def fetch_remotive() -> list[Order]:
    data = json.loads(http_get("https://remotive.com/api/remote-jobs?limit=30", timeout=12))
    jobs = data.get("jobs") or []
    orders: list[Order] = []
    for j in jobs:
        if not isinstance(j, dict):
            continue
        jid = j.get("id") or ""
        title = clean_text(j.get("title") or "", max_len=140)
        url = j.get("url") or ""
        if not title or not url:
            continue
        company = clean_text(j.get("company_name") or "")
        category = clean_text(j.get("category") or "")
        tags = [str(t) for t in (j.get("tags") or []) if t]
        salary = clean_text(j.get("salary") or "") or "Not specified"
        desc = clean_text(j.get("description") or "", max_len=240)
        pub = clean_text(j.get("publication_date") or "")
        orders.append(
            Order(
                id=f"remotive:{jid}",
                source="Remotive",
                title=f"{title} ({company})" if company else title,
                url=url,
                budget_text=salary,
                published=pub,
                category=category,
                tags=tags,
                snippet=desc,
            )
        )
    return orders


def fetch_weworkremotely() -> list[Order]:
    xml_data = http_get(
        "https://weworkremotely.com/categories/remote-programming-jobs.rss",
        timeout=12,
    )
    root = ET.fromstring(xml_data)
    orders: list[Order] = []
    for item in root.findall(".//item"):
        title = clean_text(_xml_text(item, "title"), max_len=140)
        link = _xml_text(item, "link")
        guid = _xml_text(item, "guid") or link
        if not link:
            continue
        category = clean_text(_xml_text(item, "category"))
        desc = clean_text(_xml_text(item, "description"), max_len=240)
        pub_date = clean_text(_xml_text(item, "pubDate"))
        orders.append(
            Order(
                id=f"wwr:{guid}",
                source="WeWorkRemotely",
                title=title,
                url=link,
                budget_text="See listing",
                published=pub_date,
                category=category,
                tags=[category] if category else [],
                snippet=desc,
            )
        )
    return orders


def classify_and_score(order: Order) -> bool:
    combined = " ".join(
        [order.title, order.category, " ".join(order.tags), order.snippet]
    ).lower()

    matched_niches: list[str] = []
    for niche, keywords in NICHE_KEYWORDS.items():
        if any(keyword_matches(combined, kw) for kw in keywords):
            matched_niches.append(niche)

    if not matched_niches:
        return False

    has_negative = any(keyword_matches(combined, kw) for kw in NEGATIVE_KEYWORDS)
    has_strong_tech = any(keyword_matches(combined, kw) for kw in STRONG_TECH_KEYWORDS)
    if has_negative and not has_strong_tech:
        return False

    # Avoid non-engineering corporate titles from remote job boards (e.g., Director, Accounting, Coordinator)
    if order.source in JOB_BOARD_SOURCES:
        title_lower = order.title.lower()
        if not any(keyword_matches(title_lower, kw.strip()) for kw in JOB_BOARD_TECH_TITLE_KEYWORDS):
            return False

    order.niches = matched_niches

    # Flag high-ticket opportunities ($300+, crypto contracts, or >= 25,000 RUB)
    b_est = max(order.budget_usd_max, order.budget_usd_min)
    rub_match = re.search(r"(\d[\d\s\u00a0]*)\s*(?:₽|руб)", order.budget_text, re.IGNORECASE)
    rub_val = parse_number(rub_match.group(1)) if rub_match else 0.0
    order.high_ticket = bool(b_est >= 300 or order.crypto_friendly or rub_val >= 25000)

    # Base 40
    score = 40
    # Niche match bonus (+10 per matched niche, max +20)
    score += min(len(matched_niches) * 10, 20)

    # Budget bonus (up to +25)
    b = max(order.budget_usd_max, order.budget_usd_min)
    if b >= 500:
        score += 25
    elif b >= 200:
        score += 20
    elif b >= 100:
        score += 14
    elif b >= 50:
        score += 8
    elif b >= 25:
        score += 4

    # Low-competition bonus
    if order.bid_count is not None:
        if order.bid_count <= 10:
            score += 15
        elif order.bid_count <= 20:
            score += 8

    # Direct freelance platform bonus
    if order.source in DIRECT_FREELANCE_SOURCES:
        score += 10

    # Also flag high-ticket bonus slightly so big deals float up
    if order.high_ticket:
        score += 5

    order.score = min(score, 100)
    return True


def fetch_all_orders() -> tuple[list[Order], dict[str, int], dict[str, str]]:
    sources = {
        "Freelancer.com": fetch_freelancer,
        "FL.ru": fetch_fl_ru,
        "Freelancehunt": fetch_freelancehunt,
        "CryptoJobsList": fetch_cryptojobslist,
        "RemoteOK": fetch_remoteok,
        "Remotive": fetch_remotive,
        "WeWorkRemotely": fetch_weworkremotely,
    }
    all_orders: list[Order] = []
    source_counts: dict[str, int] = {}
    source_errors: dict[str, str] = {}

    with concurrent.futures.ThreadPoolExecutor(max_workers=len(sources)) as pool:
        future_map = {pool.submit(fn): name for name, fn in sources.items()}
        for fut in concurrent.futures.as_completed(future_map):
            name = future_map[fut]
            try:
                items = fut.result()
                source_counts[name] = len(items)
                all_orders.extend(items)
            except Exception as exc:
                source_counts[name] = 0
                source_errors[name] = str(exc)
                print(f"[warn] Source '{name}' failed: {exc}", file=sys.stderr)

    # Deduplicate across all sources by ID and URL.
    deduped: list[Order] = []
    seen_keys: set[str] = set()
    for o in all_orders:
        if o.id in seen_keys or o.url in seen_keys:
            continue
        seen_keys.add(o.id)
        seen_keys.add(o.url)
        if classify_and_score(o):
            deduped.append(o)

    deduped.sort(key=lambda o: (o.score, o.budget_usd_max, -(o.bid_count or 999)), reverse=True)
    return deduped, source_counts, source_errors


def render_markdown(
    orders: list[Order],
    source_counts: dict[str, int],
    source_errors: dict[str, str],
    min_score: int,
) -> str:
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    filtered = [o for o in orders if o.score >= min_score]
    top = filtered[:25]

    lines = [
        f"# Fresh Freelance & Remote Orders ({now_str})",
        "",
        f"- **Matched orders (score >= {min_score}):** {len(filtered)} (showing top {len(top)})",
        f"- **Total matched before score filter:** {len(orders)}",
        "",
        "## Source Status",
        "",
        "| Source | Raw Fetched | Matched | Status |",
        "|---|---:|---:|---|",
    ]
    for src in ["Freelancer.com", "FL.ru", "Freelancehunt", "CryptoJobsList", "RemoteOK", "Remotive", "WeWorkRemotely"]:
        raw_n = source_counts.get(src, 0)
        matched_n = sum(1 for o in orders if o.source == src)
        err = source_errors.get(src)
        status = f"Error: {err[:60]}" if err else "OK"
        lines.append(f"| {src} | {raw_n} | {matched_n} | {status} |")

    high_ticket_items = [o for o in filtered if o.high_ticket][:12]
    lines.extend(["", "## High-Ticket Focus ($300+ / Crypto / Retainers)", ""])
    if not high_ticket_items:
        lines.append("_No high-ticket orders matched in this scan._")
    else:
        for i, o in enumerate(high_ticket_items, start=1):
            niche_str = ", ".join(NICHE_LABELS.get(n, n) for n in o.niches)
            bids_str = f" | Bids: {o.bid_count}" if o.bid_count is not None else ""
            crypto_str = " | USDT/Crypto" if o.crypto_friendly else ""
            lines.append(
                f"{i}. **[{o.score}]** [{o.title}]({o.url}) — **{o.budget_text}** "
                f"({o.source}{crypto_str}{bids_str} | {niche_str})"
            )

    lines.extend(["", "## Top 25 Orders", ""])
    if not top:
        lines.append("_No orders matched the current score threshold._")
    else:
        for i, o in enumerate(top, start=1):
            niche_str = ", ".join(NICHE_LABELS.get(n, n) for n in o.niches)
            bids_str = f" | Bids: {o.bid_count}" if o.bid_count is not None else ""
            crypto_str = " | USDT/Crypto" if o.crypto_friendly else ""
            lines.append(f"### {i}. [{o.title}]({o.url})")
            lines.append(
                f"- **Score:** {o.score}/100 | **Source:** {o.source}{crypto_str} | "
                f"**Budget:** {o.budget_text}{bids_str} | **Niches:** {niche_str}"
            )
            if o.published:
                lines.append(f"- **Published:** {o.published}")
            if o.snippet:
                lines.append(f"- **Summary:** {o.snippet}")
            lines.append("")

    # Also group quick links by source (top 5 each) for fast triage.
    lines.append("## Grouped by Platform")
    lines.append("")
    by_source: dict[str, list[Order]] = {}
    for o in filtered:
        by_source.setdefault(o.source, []).append(o)
    for src, items in by_source.items():
        lines.append(f"### {src} ({len(items)})")
        for o in items[:5]:
            bids_str = f", {o.bid_count} bids" if o.bid_count is not None else ""
            lines.append(f"- **[{o.score}]** [{o.title}]({o.url}) — {o.budget_text}{bids_str}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def save_outputs(
    orders: list[Order],
    source_counts: dict[str, int],
    source_errors: dict[str, str],
    min_score: int,
) -> None:
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "min_score": min_score,
        "source_counts": source_counts,
        "source_errors": source_errors,
        "total_matched": len(orders),
        "orders": [asdict(o) for o in orders],
    }
    ORDERS_JSON_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    ORDERS_MD_PATH.write_text(
        render_markdown(orders, source_counts, source_errors, min_score),
        encoding="utf-8",
    )


def load_config(config_path: Path | None) -> dict[str, Any]:
    cfg: dict[str, Any] = {}
    path = config_path or (BASE_DIR / "config.json")
    if path.exists():
        try:
            cfg = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            print(f"[warn] Failed to read config {path}: {exc}", file=sys.stderr)
    return cfg


def load_seen() -> set[str]:
    if not SEEN_PATH.exists():
        return set()
    try:
        data = json.loads(SEEN_PATH.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return set(str(x) for x in data)
    except Exception:
        pass
    return set()


def save_seen(seen: set[str]) -> None:
    # Keep bounded history so file never grows forever.
    trimmed = sorted(seen)[-5000:]
    SEEN_PATH.write_text(json.dumps(trimmed, ensure_ascii=False, indent=2), encoding="utf-8")


def save_config_chat_id(config_path: Path, chat_id: str) -> None:
    cfg: dict[str, Any] = {}
    if config_path.exists():
        try:
            cfg = json.loads(config_path.read_text(encoding="utf-8"))
        except Exception:
            cfg = {}
    cfg["telegram_chat_id"] = str(chat_id)
    config_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def discover_telegram_chat_id(token: str) -> str:
    url = f"https://api.telegram.org/bot{token}/getUpdates?limit=25"
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        if not data.get("ok"):
            return ""
        for upd in reversed(data.get("result") or []):
            for key in ("message", "edited_message", "my_chat_member", "callback_query"):
                obj = upd.get(key)
                if isinstance(obj, dict):
                    chat = obj.get("chat") or (obj.get("message") or {}).get("chat")
                    if isinstance(chat, dict) and chat.get("id") is not None:
                        return str(chat["id"])
    except Exception:
        return ""
    return ""


def send_telegram_message(token: str, chat_id: str, text: str) -> bool:
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    data = urllib.parse.urlencode(
        {
            "chat_id": chat_id,
            "text": text,
            "disable_web_page_preview": "true",
        }
    ).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return 200 <= resp.status < 300
    except Exception as exc:
        print(f"[warn] Telegram send failed: {exc}", file=sys.stderr)
        return False


def format_telegram_alert(order: Order) -> str:
    niche_str = ", ".join(NICHE_LABELS.get(n, n) for n in order.niches)
    bids_line = f"\nBids: {order.bid_count}" if order.bid_count is not None else ""
    return (
        f"[{order.score}/100] {order.source}\n"
        f"{order.title}\n"
        f"Budget: {order.budget_text}{bids_line}\n"
        f"Niches: {niche_str}\n"
        f"{order.url}"
    )


def print_summary(
    orders: list[Order],
    source_counts: dict[str, int],
    source_errors: dict[str, str],
    min_score: int,
    limit: int = 15,
) -> None:
    filtered = [o for o in orders if o.score >= min_score]
    print("=== Freelance Order Monitor ===")
    counts_str = " | ".join(f"{k}:{v}" for k, v in source_counts.items())
    print(f"Raw fetched -> {counts_str}")
    if source_errors:
        print(f"Errors      -> {', '.join(source_errors.keys())}")
    print(f"Matched     -> {len(orders)} total, {len(filtered)} with score >= {min_score}")
    print(f"Saved       -> {ORDERS_MD_PATH.name}, {ORDERS_JSON_PATH.name}")
    print("")
    for i, o in enumerate(filtered[:limit], start=1):
        niches = ",".join(NICHE_LABELS.get(n, n) for n in o.niches)
        bids = f" | {o.bid_count} bids" if o.bid_count is not None else ""
        print(f"{i:2d}. [{o.score}] {o.source} | {o.budget_text}{bids} | {niches}")
        print(f"    {o.title}")
        print(f"    {o.url}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Multi-platform freelance order monitor")
    parser.add_argument("--once", action="store_true", help="Run a single scan and exit (default)")
    parser.add_argument("--watch", action="store_true", help="Continuously poll for new orders")
    parser.add_argument("--interval", type=int, default=None, help="Polling interval in seconds (default 300)")
    parser.add_argument("--min-score", type=int, default=None, help="Minimum score filter")
    parser.add_argument("--config", type=Path, default=None, help="Path to config.json")
    args = parser.parse_args()

    config_path = args.config or (BASE_DIR / "config.json")
    cfg = load_config(config_path)
    watch_mode = bool(args.watch)
    interval = args.interval if args.interval is not None else int(cfg.get("interval_seconds", 300))
    default_min_score = 55 if watch_mode else 45
    min_score = args.min_score if args.min_score is not None else int(cfg.get("min_score", default_min_score))

    tg_token = os.environ.get("TG_BOT_TOKEN") or str(cfg.get("telegram_bot_token") or "").strip()
    tg_chat_id = os.environ.get("TG_CHAT_ID") or str(cfg.get("telegram_chat_id") or "").strip()
    tg_token_valid = bool(tg_token and "YOUR_" not in tg_token)
    if tg_token_valid and (not tg_chat_id or "YOUR_" in tg_chat_id):
        found_cid = discover_telegram_chat_id(tg_token)
        if found_cid:
            tg_chat_id = found_cid
            save_config_chat_id(config_path, found_cid)
            send_telegram_message(
                tg_token,
                tg_chat_id,
                f"✅ Freelance Monitor подключён!\nБуду присылать свежие высокооплачиваемые заказы (score >= {min_score}) каждые {max(30, interval)} сек.",
            )
    tg_enabled = bool(tg_token_valid and tg_chat_id and "YOUR_" not in tg_chat_id)

    if not watch_mode:
        orders, counts, errors = fetch_all_orders()
        save_outputs(orders, counts, errors, min_score)
        print_summary(orders, counts, errors, min_score, limit=15)
        return 0

    print(
        f"Starting watch mode: interval={interval}s, min_score={min_score}, "
        f"telegram={'ON' if tg_enabled else 'WAITING_FOR_START'}"
    )
    seen = load_seen()
    first_cycle = len(seen) == 0
    sent_initial_top = False

    while True:
        try:
            # Re-check chat_id automatically until the user taps Start on the bot.
            if tg_token_valid and not tg_enabled:
                found_cid = discover_telegram_chat_id(tg_token)
                if found_cid:
                    tg_chat_id = found_cid
                    tg_enabled = True
                    save_config_chat_id(config_path, found_cid)
                    send_telegram_message(
                        tg_token,
                        tg_chat_id,
                        f"✅ Freelance Monitor подключён!\nБуду присылать свежие заказы (score >= {min_score}) каждые {max(30, interval)} сек.",
                    )
                    print(f"[{datetime.now().strftime('%H:%M:%S')}] Telegram chat_id auto-discovered and saved!")

            orders, counts, errors = fetch_all_orders()
            save_outputs(orders, counts, errors, min_score)
            new_orders = [o for o in orders if o.score >= min_score and o.id not in seen]

            ts = datetime.now().strftime("%H:%M:%S")
            print(f"[{ts}] Scan complete: {len(orders)} matched, {len(new_orders)} new (score >= {min_score})")

            if first_cycle:
                print(f"[{ts}] Initial baseline recorded ({len(orders)} orders). Alerts start next cycle.")
                print_summary(orders, counts, errors, min_score, limit=10)
                first_cycle = False

            if tg_enabled and not sent_initial_top:
                top_now = [o for o in orders if o.score >= min_score][:5]
                for o in top_now:
                    send_telegram_message(tg_token, tg_chat_id, format_telegram_alert(o))
                    time.sleep(0.5)
                sent_initial_top = True
            elif not first_cycle:
                for o in new_orders[:10]:
                    niches = ",".join(NICHE_LABELS.get(n, n) for n in o.niches)
                    print(f"  NEW [{o.score}] {o.source} | {o.budget_text} | {niches} :: {o.title}")
                    print(f"      {o.url}")
                    if tg_enabled:
                        send_telegram_message(tg_token, tg_chat_id, format_telegram_alert(o))
                        time.sleep(0.5)

            for o in orders:
                seen.add(o.id)
            save_seen(seen)
        except KeyboardInterrupt:
            print("\nStopped by user.")
            return 0
        except Exception as exc:
            print(f"[error] Watch cycle error: {exc}", file=sys.stderr)

        try:
            wait_left = max(30, interval)
            while wait_left > 0:
                step = 30 if (tg_token_valid and not tg_enabled) else wait_left
                time.sleep(min(step, wait_left))
                wait_left -= step
                if tg_token_valid and not tg_enabled:
                    found_cid = discover_telegram_chat_id(tg_token)
                    if found_cid:
                        break
        except KeyboardInterrupt:
            print("\nStopped by user.")
            return 0


if __name__ == "__main__":
    raise SystemExit(main())
