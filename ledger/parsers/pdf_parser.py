from datetime import datetime
import io
import re
from django.utils import timezone
import pdfplumber
from .common import (
    ParsedTransaction,
    clean_merchant_name,
    extract_utr,
    extract_vpa,
    parse_decimal_amount,
)

PHONEPE_DATE_RE = re.compile(
    r"([A-Za-z]{3}\s+\d{1,2},\s+\d{4})(?:\s+(\d{1,2}:\d{2}\s*(?:am|pm)))?",
    re.IGNORECASE,
)
ROW_DATE_RE = re.compile(r"\b(\d{1,2}[-/]\d{1,2}[-/]\d{2,4}|\d{1,2}\s+[A-Za-z]{3}\s+\d{2,4})\b")
AMOUNT_RE = re.compile(r"(?:₹|rs\.?|inr)\s*([\d,]+(?:\.\d{1,2})?)", re.IGNORECASE)
PLAIN_AMOUNT_RE = re.compile(r"([\d,]+\.\d{2})")


def _parse_any_date(raw: str) -> datetime | None:
    cleaned = re.sub(r"\s+", " ", (raw or "").strip())
    for fmt in (
        "%b %d, %Y %I:%M %p",
        "%b %d, %Y",
        "%d/%m/%Y",
        "%d-%m-%Y",
        "%d/%m/%y",
        "%d-%m-%y",
        "%d %b %Y",
        "%d-%b-%Y",
        "%Y-%m-%d",
    ):
        try:
            dt = datetime.strptime(cleaned, fmt)
            return timezone.make_aware(dt, timezone.get_current_timezone())
        except ValueError:
            continue
    return None


def _parse_table_rows(tables: list[list[list[str | None]]]) -> list[ParsedTransaction]:
    results: list[ParsedTransaction] = []
    for table in tables:
        for row in table:
            cells = [" ".join((c or "").split()) for c in row]
            joined = " | ".join(c for c in cells if c)
            if len(joined) < 10:
                continue

            phonepe_match = PHONEPE_DATE_RE.search(joined)
            row_date_match = ROW_DATE_RE.search(joined)
            date_str = None
            if phonepe_match:
                date_str = f"{phonepe_match.group(1)} {phonepe_match.group(2) or ''}".strip()
            elif row_date_match:
                date_str = row_date_match.group(1)
            tx_dt = _parse_any_date(date_str) if date_str else None
            if tx_dt is None:
                continue

            amt_match = AMOUNT_RE.search(joined) or PLAIN_AMOUNT_RE.search(joined)
            if not amt_match:
                continue
            amount = parse_decimal_amount(amt_match.group(1))
            if amount is None:
                continue

            lower = joined.lower()
            direction = "credit" if ("credit" in lower or "received from" in lower or "refund" in lower) else "debit"
            vpa = extract_vpa(joined)
            utr = extract_utr(joined)

            # Pick the most descriptive cell as merchant details.
            detail_cell = max(cells, key=lambda c: len(c) if not AMOUNT_RE.fullmatch(c.strip()) else 0)
            merchant_raw = re.sub(
                r"\b(Transaction ID|UTR No\.?|Paid to|Received from)\b.*",
                "",
                detail_cell,
                flags=re.IGNORECASE,
            ).strip()
            if len(merchant_raw) < 2:
                merchant_raw = detail_cell

            is_refund_hint = direction == "credit" and bool(
                re.search(r"\b(refund|reversal|reversed|cashback)\b", lower)
            )
            results.append(
                ParsedTransaction(
                    direction=direction,
                    amount=amount,
                    tx_datetime=tx_dt,
                    merchant_raw=merchant_raw[:255],
                    merchant_clean=clean_merchant_name(merchant_raw, vpa=vpa),
                    vpa=vpa,
                    utr=utr,
                    source="pdf",
                    raw_text=joined,
                    is_refund_hint=is_refund_hint,
                )
            )
    return results


def _parse_phonepe_text(full_text: str) -> list[ParsedTransaction]:
    results: list[ParsedTransaction] = []
    lines = [ln.strip() for ln in full_text.splitlines() if ln.strip()]
    idx = 0
    while idx < len(lines):
        line = lines[idx]
        date_match = PHONEPE_DATE_RE.search(line) or ROW_DATE_RE.search(line)
        if not date_match:
            idx += 1
            continue

        block_lines = [line]
        lookahead = 1
        while idx + lookahead < len(lines) and lookahead <= 5:
            next_ln = lines[idx + lookahead]
            if PHONEPE_DATE_RE.search(next_ln) or ROW_DATE_RE.search(next_ln):
                break
            block_lines.append(next_ln)
            lookahead += 1
        block = " ".join(block_lines)

        date_str = date_match.group(0)
        tx_dt = _parse_any_date(date_str)
        amt_match = AMOUNT_RE.search(block) or PLAIN_AMOUNT_RE.search(block)
        if tx_dt and amt_match:
            amount = parse_decimal_amount(amt_match.group(1))
            if amount is not None:
                lower = block.lower()
                direction = "credit" if ("credit" in lower or "received from" in lower or "refund" in lower) else "debit"
                vpa = extract_vpa(block)
                utr = extract_utr(block)

                merchant_match = re.search(
                    r"(?:paid\s+to|received\s+from|transfer\s+to)\s+(.+?)(?:\s+(?:transaction\s+id|utr|debit|credit|₹|rs\.?|inr)|$)",
                    block,
                    re.IGNORECASE,
                )
                merchant_raw = merchant_match.group(1).strip() if merchant_match else block[:100]
                is_refund_hint = direction == "credit" and bool(
                    re.search(r"\b(refund|reversal|reversed|cashback)\b", lower)
                )
                results.append(
                    ParsedTransaction(
                        direction=direction,
                        amount=amount,
                        tx_datetime=tx_dt,
                        merchant_raw=merchant_raw[:255],
                        merchant_clean=clean_merchant_name(merchant_raw, vpa=vpa),
                        vpa=vpa,
                        utr=utr,
                        source="pdf",
                        raw_text=block,
                        is_refund_hint=is_refund_hint,
                    )
                )
        idx += lookahead
    return results


def parse_pdf_bytes(content: bytes) -> list[ParsedTransaction]:
    try:
        with pdfplumber.open(io.BytesIO(content)) as pdf:
            tables: list[list[list[str | None]]] = []
            text_chunks: list[str] = []
            for page in pdf.pages:
                page_tables = page.extract_tables() or []
                tables.extend(page_tables)
                page_text = page.extract_text() or ""
                if page_text:
                    text_chunks.append(page_text)
    except Exception as exc:
        raise ValueError(
            "Could not read PDF statement. Make sure it is not password-protected or corrupted."
        ) from exc

    full_text = "\n".join(text_chunks)
    if not full_text.strip() and not tables:
        raise ValueError("No selectable text found in PDF. Scanned image statements are not supported yet.")

    parsed = _parse_table_rows(tables) if tables else []
    if not parsed:
        parsed = _parse_phonepe_text(full_text)
    return parsed
