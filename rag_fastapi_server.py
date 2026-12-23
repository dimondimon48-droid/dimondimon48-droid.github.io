"""
Production blueprint: FastAPI RAG Support Assistant & Webhook Retry Pipeline.
Engineering demo by Dmitry Kvon — zero hardcoded secrets; configure via environment variables.
"""

from __future__ import annotations

import json
import math
import os
import re
import time
import urllib.request
from collections import Counter
from dataclasses import dataclass
from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

TOKEN_RE = re.compile(r"[a-zA-Z0-9_]+")
CRM_WEBHOOK_URL = os.getenv("CRM_WEBHOOK_URL", "").strip()

app = FastAPI(title="AI RAG Support Assistant", version="1.0.0")


@dataclass
class DocChunk:
    chunk_id: str
    source: str
    text: str
    tf: Counter[str]


KNOWLEDGE_BASE = [
    (
        "pricing.md#tiers",
        "Automation packages start at $150 for a focused single-workflow bot, "
        "$390 for RAG assistants grounded on PDF/FAQ docs, and $1,500+ for multi-step "
        "CRM + webhook + Telegram pipelines with monitoring and documentation.",
    ),
    (
        "security.md#data-handling",
        "API keys and webhook secrets are loaded strictly from environment variables. "
        "No customer credentials or payment details are stored in prompts or logs.",
    ),
    (
        "sla.md#turnaround",
        "Typical prototype turnaround is 48 hours. Production deployment includes "
        "automated error retries, structured JSON validation, and handover docs.",
    ),
    (
        "integrations.md#supported",
        "Supported connectors include Telegram Bot API, Google Sheets / Apps Script, "
        "HubSpot, amoCRM, Bitrix24, Airtable, Notion, Slack, and custom REST webhooks.",
    ),
]


def _tokenize(text: str) -> list[str]:
    return [t.lower() for t in TOKEN_RE.findall(text) if len(t) > 1]


def _build_index(docs: list[tuple[str, str]]) -> tuple[list[DocChunk], dict[str, float]]:
    chunks: list[DocChunk] = []
    df: Counter[str] = Counter()
    for idx, (source, text) in enumerate(docs, start=1):
        tf = Counter(_tokenize(text))
        for term in tf:
            df[term] += 1
        chunks.append(DocChunk(chunk_id=f"chunk_{idx}", source=source, text=text, tf=tf))
    total = max(len(chunks), 1)
    idf = {term: math.log((total + 1) / (count + 1)) + 1.0 for term, count in df.items()}
    return chunks, idf


CHUNKS, IDF = _build_index(KNOWLEDGE_BASE)


def retrieve_top_k(query: str, k: int = 3) -> list[dict[str, Any]]:
    q_tf = Counter(_tokenize(query))
    if not q_tf:
        return []
    scored: list[tuple[float, DocChunk]] = []
    q_norm = math.sqrt(sum((cnt * IDF.get(t, 1.0)) ** 2 for t, cnt in q_tf.items())) or 1.0
    for chunk in CHUNKS:
        dot = sum(
            q_tf[t] * chunk.tf[t] * (IDF.get(t, 1.0) ** 2)
            for t in q_tf
            if t in chunk.tf
        )
        c_norm = math.sqrt(sum((cnt * IDF.get(t, 1.0)) ** 2 for t, cnt in chunk.tf.items())) or 1.0
        sim = dot / (q_norm * c_norm)
        if sim > 0:
            scored.append((sim, chunk))
    scored.sort(key=lambda item: item[0], reverse=True)
    return [
        {
            "chunk_id": c.chunk_id,
            "source": c.source,
            "score": round(score, 3),
            "excerpt": c.text,
        }
        for score, c in scored[:k]
    ]


def dispatch_webhook_with_retry(payload: dict[str, Any], max_attempts: int = 3) -> dict[str, Any]:
    if not CRM_WEBHOOK_URL:
        return {"delivered": False, "attempts": 0, "reason": "CRM_WEBHOOK_URL not configured"}
    body = json.dumps(payload).encode("utf-8")
    last_err = ""
    for attempt in range(1, max_attempts + 1):
        req = urllib.request.Request(
            CRM_WEBHOOK_URL,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=6) as resp:
                if 200 <= resp.status < 300:
                    return {"delivered": True, "attempts": attempt, "status": resp.status}
                last_err = f"HTTP {resp.status}"
        except Exception as exc:
            last_err = str(exc)
        time.sleep(0.5 * attempt)
    return {"delivered": False, "attempts": max_attempts, "error": last_err}


class AskRequest(BaseModel):
    question: str = Field(..., min_length=3, max_length=1000)
    customer_id: str | None = Field(default=None, max_length=80)
    notify_crm: bool = False


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "indexed_chunks": str(len(CHUNKS))}


@app.post("/ask")
def ask_assistant(req: AskRequest) -> dict[str, Any]:
    sources = retrieve_top_k(req.question, k=3)
    if not sources:
        raise HTTPException(status_code=422, detail="No relevant context found in knowledge base.")

    answer = (
        f"Based on {sources[0]['source']}: {sources[0]['excerpt']} "
        "(Plug in OpenAI/Gemini/Claude SDK here for natural synthesis with strict citations.)"
    )
    structured = {
        "intent": "support_inquiry",
        "confidence": sources[0]["score"],
        "sources": [s["source"] for s in sources],
        "customer_id": req.customer_id or "anonymous",
        "question": req.question,
    }
    webhook_result = (
        dispatch_webhook_with_retry(structured)
        if req.notify_crm
        else {"delivered": False, "attempts": 0, "reason": "notify_crm=false"}
    )
    return {
        "answer": answer,
        "citations": sources,
        "structured_payload": structured,
        "webhook": webhook_result,
    }
