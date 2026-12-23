"""
Production blueprint: Async CRM & Webhook Sync Worker.
Routes inbound leads through scoring -> CRM API -> Google Sheets -> Telegram alert
with exponential-backoff retry queue. Zero hardcoded secrets.
"""

from __future__ import annotations

import asyncio
import json
import os
import urllib.request
from dataclasses import dataclass, asdict
from typing import Any

CRM_ENDPOINT = os.getenv("CRM_ENDPOINT", "").strip()
SHEETS_ENDPOINT = os.getenv("SHEETS_ENDPOINT", "").strip()
TG_ALERT_ENDPOINT = os.getenv("TG_ALERT_ENDPOINT", "").strip()


@dataclass
class InboundLead:
    lead_id: str
    source: str
    name: str
    budget_usd: float
    message: str


def qualify_lead(lead: InboundLead) -> dict[str, Any]:
    msg = lead.message.lower()
    score = 40
    if lead.budget_usd >= 1000:
        score += 35
    elif lead.budget_usd >= 300:
        score += 20
    for kw in ("telegram", "automation", "ai", "rag", "api", "scraper", "dashboard", "bot"):
        if kw in msg:
            score += 6
    score = min(score, 100)
    tier = "hot" if score >= 75 else ("warm" if score >= 55 else "standard")
    return {"score": score, "tier": tier}


def _post_json(url: str, payload: dict[str, Any], timeout: int = 8) -> int:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return int(resp.status)


async def deliver_with_backoff(
    target_name: str,
    url: str,
    payload: dict[str, Any],
    max_attempts: int = 3,
) -> dict[str, Any]:
    if not url:
        return {"target": target_name, "ok": False, "reason": "not_configured"}
    for attempt in range(1, max_attempts + 1):
        try:
            status = await asyncio.to_thread(_post_json, url, payload)
            if 200 <= status < 300:
                return {"target": target_name, "ok": True, "status": status, "attempt": attempt}
        except Exception as exc:
            if attempt == max_attempts:
                return {"target": target_name, "ok": False, "error": str(exc), "attempt": attempt}
        await asyncio.sleep(0.4 * (2 ** (attempt - 1)))
    return {"target": target_name, "ok": False, "reason": "max_attempts_reached"}


async def process_lead(lead: InboundLead) -> dict[str, Any]:
    qual = qualify_lead(lead)
    enriched = {**asdict(lead), **qual}

    results = await asyncio.gather(
        deliver_with_backoff("crm", CRM_ENDPOINT, enriched),
        deliver_with_backoff("sheets", SHEETS_ENDPOINT, enriched),
        deliver_with_backoff("telegram", TG_ALERT_ENDPOINT, enriched),
    )
    return {"lead": enriched, "deliveries": list(results)}


if __name__ == "__main__":
    sample = InboundLead(
        lead_id="L-2041",
        source="web_form",
        name="Sample Prospect",
        budget_usd=1800,
        message="Need a Telegram bot with AI RAG support and CRM webhook automation.",
    )
    print(json.dumps(asyncio.run(process_lead(sample)), indent=2))
