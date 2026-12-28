import csv
from datetime import datetime
import io
import re
from django.utils import timezone
from .common import (
    ParsedTransaction,
    clean_merchant_name,
    extract_utr,
    extract_vpa,
    parse_decimal_amount,
)

DATE_FORMATS = [
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d",
    "%d/%m/%Y %H:%M:%S",
    "%d/%m/%Y %H:%M",
    "%d/%m/%Y",
    "%d-%m-%Y",
    "%d/%m/%y",
    "%d-%m-%y",
    "%d-%b-%Y",
    "%d-%b-%y",
    "%d %b %Y",
    "%b %d, %Y",
    "%b %d %Y",
]

DATE_HEADERS = ("date", "tx_date", "transaction date", "txn date", "value date", "datetime")
DESC_HEADERS = ("description", "narration", "merchant", "details", "particulars", "remark", "remarks")
DEBIT_HEADERS = ("debit", "withdrawal", "withdrawal amt", "paid", "dr")
CREDIT_HEADERS = ("credit", "deposit", "deposit amt", "received", "cr")
AMOUNT_HEADERS = ("amount", "amt", "transaction amount")
TYPE_HEADERS = ("type", "direction", "dr/cr", "txn type")
UTR_HEADERS = ("utr", "ref", "ref no", "reference", "transaction id", "txn id", "utr no")


def _normalize_header(h: str) -> str:
    return re.sub(r"\s+", " ", (h or "").strip().lower().replace("_", " ").replace(".", ""))


def _find_col(headers: list[str], candidates: tuple[str, ...]) -> int | None:
    norm = [_normalize_header(h) for h in headers]
    for candidate in candidates:
        for idx, h in enumerate(norm):
            if h == candidate or candidate in h:
                return idx
    return None


def _parse_date(raw: str) -> datetime | None:
    cleaned = re.sub(r"\s+", " ", (raw or "").strip())
    if not cleaned:
        return None
    for fmt in DATE_FORMATS:
        try:
            dt = datetime.strptime(cleaned, fmt)
            return timezone.make_aware(dt, timezone.get_current_timezone())
        except ValueError:
            continue
    return None


def parse_csv_bytes(content: bytes) -> list[ParsedTransaction]:
    text = content.decode("utf-8-sig", errors="replace")
    reader = csv.reader(io.StringIO(text))
    rows = [row for row in reader if any(cell.strip() for cell in row)]
    if len(rows) < 2:
        return []

    # Skip optional bank preamble lines until we locate the real header row.
    header_idx = 0
    for i, row in enumerate(rows[:15]):
        norm_cells = [_normalize_header(c) for c in row]
        if any(c in DATE_HEADERS for c in norm_cells) and any(
            c in DESC_HEADERS or c in AMOUNT_HEADERS or c in DEBIT_HEADERS for c in norm_cells
        ):
            header_idx = i
            break

    headers = rows[header_idx]
    date_col = _find_col(headers, DATE_HEADERS)
    desc_col = _find_col(headers, DESC_HEADERS)
    debit_col = _find_col(headers, DEBIT_HEADERS)
    credit_col = _find_col(headers, CREDIT_HEADERS)
    amount_col = _find_col(headers, AMOUNT_HEADERS)
    type_col = _find_col(headers, TYPE_HEADERS)
    utr_col = _find_col(headers, UTR_HEADERS)

    if date_col is None or (debit_col is None and amount_col is None):
        raise ValueError("CSV must include a date column and either amount or debit/credit columns.")

    results: list[ParsedTransaction] = []
    for row in rows[header_idx + 1 :]:
        if len(row) <= date_col:
            continue
        tx_dt = _parse_date(row[date_col])
        if tx_dt is None:
            continue

        direction = "debit"
        amount = None

        if debit_col is not None and debit_col < len(row):
            debit_val = parse_decimal_amount(row[debit_col])
            if debit_val is not None:
                amount = debit_val
                direction = "debit"

        if amount is None and credit_col is not None and credit_col < len(row):
            credit_val = parse_decimal_amount(row[credit_col])
            if credit_val is not None:
                amount = credit_val
                direction = "credit"

        if amount is None and amount_col is not None and amount_col < len(row):
            raw_amt = row[amount_col].strip()
            parsed = parse_decimal_amount(raw_amt)
            if parsed is not None:
                amount = parsed
                if raw_amt.startswith("-") or raw_amt.startswith("("):
                    direction = "debit"
                elif raw_amt.startswith("+"):
                    direction = "credit"
                if type_col is not None and type_col < len(row):
                    t = row[type_col].strip().lower()
                    if t in {"cr", "credit", "received", "deposit", "income"}:
                        direction = "credit"
                    elif t in {"dr", "debit", "paid", "withdrawal", "expense"}:
                        direction = "debit"

        if amount is None:
            continue

        raw_desc = row[desc_col].strip() if desc_col is not None and desc_col < len(row) else "Unknown"
        vpa = extract_vpa(raw_desc)
        utr = ""
        if utr_col is not None and utr_col < len(row):
            utr = row[utr_col].strip().upper()
        if not utr:
            utr = extract_utr(raw_desc)

        is_refund_hint = direction == "credit" and bool(
            re.search(r"\b(refund|reversal|reversed|cashback)\b", raw_desc, re.IGNORECASE)
        )
        results.append(
            ParsedTransaction(
                direction=direction,
                amount=amount,
                tx_datetime=tx_dt,
                merchant_raw=raw_desc[:255],
                merchant_clean=clean_merchant_name(raw_desc, vpa=vpa),
                vpa=vpa,
                utr=utr[:64],
                source="csv",
                raw_text=" | ".join(c.strip() for c in row if c.strip()),
                is_refund_hint=is_refund_hint,
            )
        )
    return results
