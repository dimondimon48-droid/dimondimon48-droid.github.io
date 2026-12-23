"""
Production blueprint: Structured Invoice & Document Parser -> JSON / CSV.
Extracts vendor, invoice ID, date, line items, subtotal, tax, and total using
deterministic regex + validation rules (ready to pair with OCR / LLM fallback).
"""

from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass, asdict
from typing import Any

VENDOR_RE = re.compile(r"^Vendor:\s*(.+)$", re.MULTILINE | re.IGNORECASE)
INV_RE = re.compile(r"^Invoice\s*#:\s*([A-Z0-9\-]+)$", re.MULTILINE | re.IGNORECASE)
DATE_RE = re.compile(r"^Date:\s*(\d{4}-\d{2}-\d{2})$", re.MULTILINE | re.IGNORECASE)
LINE_RE = re.compile(r"^-\s*(.+?)\s*\|\s*(\d+)\s*x\s*\$?([\d,]+\.\d{2})$", re.MULTILINE)
TOTAL_RE = re.compile(r"^Total:\s*\$?([\d,]+\.\d{2})$", re.MULTILINE | re.IGNORECASE)
TAX_RE = re.compile(r"^Tax:\s*\$?([\d,]+\.\d{2})$", re.MULTILINE | re.IGNORECASE)


@dataclass
class LineItem:
    description: str
    qty: int
    unit_price: float
    line_total: float


def _to_float(val: str) -> float:
    return float(val.replace(",", "").strip())


def parse_invoice_text(raw_text: str) -> dict[str, Any]:
    vendor_m = VENDOR_RE.search(raw_text)
    inv_m = INV_RE.search(raw_text)
    date_m = DATE_RE.search(raw_text)
    tax_m = TAX_RE.search(raw_text)
    total_m = TOTAL_RE.search(raw_text)

    items: list[LineItem] = []
    for desc, qty_s, price_s in LINE_RE.findall(raw_text):
        qty = int(qty_s)
        unit = _to_float(price_s)
        items.append(LineItem(description=desc.strip(), qty=qty, unit_price=unit, line_total=round(qty * unit, 2)))

    subtotal = round(sum(i.line_total for i in items), 2)
    tax = round(_to_float(tax_m.group(1)), 2) if tax_m else 0.0
    reported_total = round(_to_float(total_m.group(1)), 2) if total_m else round(subtotal + tax, 2)
    reconciled = abs((subtotal + tax) - reported_total) < 0.01

    return {
        "vendor": vendor_m.group(1).strip() if vendor_m else "Unknown",
        "invoice_id": inv_m.group(1).strip() if inv_m else "N/A",
        "date": date_m.group(1).strip() if date_m else "",
        "line_items": [asdict(i) for i in items],
        "subtotal": subtotal,
        "tax": tax,
        "total": reported_total,
        "reconciled": reconciled,
    }


def export_items_csv(parsed: dict[str, Any]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["invoice_id", "date", "vendor", "description", "qty", "unit_price", "line_total"])
    for item in parsed["line_items"]:
        writer.writerow(
            [
                parsed["invoice_id"],
                parsed["date"],
                parsed["vendor"],
                item["description"],
                item["qty"],
                f"{item['unit_price']:.2f}",
                f"{item['line_total']:.2f}",
            ]
        )
    return buf.getvalue()


if __name__ == "__main__":
    sample_doc = """
Vendor: CloudFlow Services LLC
Invoice #: INV-2026-0419
Date: 2026-12-20
- Telegram Bot Backend Module | 1 x $650.00
- Google Sheets Webhook Sync | 2 x $150.00
- Automated QA & Deploy Docs | 1 x $200.00
Tax: $0.00
Total: $1,150.00
""".strip()
    result = parse_invoice_text(sample_doc)
    print(json.dumps(result, indent=2))
