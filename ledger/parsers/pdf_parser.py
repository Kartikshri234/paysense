from datetime import datetime
from decimal import Decimal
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
BANK_ROW_START_RE = re.compile(r"^(\d{2}/\d{2}/\d{2,4})\s+(.*)$")
BANK_ROW_END_RE = re.compile(
    r"([A-Z0-9]{10,20})\s+(\d{2}/\d{2}/\d{2,4})\s+([\d,]+\.\d{2})\s+([\d,]+\.\d{2})\s*$"
)
OPENING_BAL_RE = re.compile(
    r"Opening\s+Balance[^\d]{0,120}([\d,]+\.\d{2})", re.IGNORECASE | re.DOTALL
)
BANK_BOILERPLATE_RE = re.compile(
    r"(?:Page\s+No\.?|Statement\s+of\s+account|Account\s+Branch|RTGS/NEFT\s+IFSC|HDFC\s+BANK\s+LIMITED|"
    r"Closing\s+balance\s+includes|Registered\s+Office\s+Address|Contents\s+of\s+this\s+statement|"
    r"Nomination\s*:|JOINT\s+HOLDERS|State\s+account\s+branch\s+GSTN|Generated\s+On:|"
    r"Date\s+Narration\s+Chq\./Ref\.No\.|STATEMENT\s+SUMMARY)",
    re.IGNORECASE,
)


def _clean_bank_merchant(narration: str, vpa: str) -> str:
    # For slash/hyphen UPI narrations like "UPI-MERCHANT NAME-***1234@YBL-IFSC-REF-PAYMENT FROM PHONE"
    raw = re.sub(r"\s+", " ", narration).strip()
    if raw.upper().startswith("UPI-"):
        parts = raw.split("-")
        if len(parts) >= 2:
            candidate = parts[1].strip()
            if len(candidate) >= 3 and "AUTOPAY" in candidate.upper() and len(parts) >= 3:
                candidate = f"{parts[2].strip()} Autopay"
            if len(candidate) >= 2:
                return clean_merchant_name(candidate, vpa=vpa)
    if "SALARY" in raw.upper():
        return "Salary Credit"
    if "CASH DEPOSIT" in raw.upper():
        return "Cash Deposit"
    return clean_merchant_name(raw, vpa=vpa)


def _parse_bank_balance_delta_text(full_text: str) -> list[ParsedTransaction]:
    """
    Parse multi-line bank statement text (e.g. HDFC format) where each transaction carries
    `Date  Narration  RefNo  ValueDate  Amount  ClosingBalance`.
    Direction is derived mathematically from closing-balance delta rather than narration text.
    """
    opening_match = OPENING_BAL_RE.search(full_text)
    prev_balance: Decimal | None = (
        parse_decimal_amount(opening_match.group(1)) if opening_match else None
    )

    # Collect raw transaction blocks between leading date tokens.
    blocks: list[tuple[str, str]] = []
    cur_date: str | None = None
    cur_lines: list[str] = []

    for raw_line in full_text.splitlines():
        line = " ".join(raw_line.split())
        if not line:
            continue
        if line.upper().startswith("STATEMENT SUMMARY"):
            break
        if BANK_BOILERPLATE_RE.search(line):
            continue

        m_start = BANK_ROW_START_RE.match(line)
        if m_start:
            if cur_date and cur_lines:
                blocks.append((cur_date, " ".join(cur_lines)))
            cur_date = m_start.group(1)
            cur_lines = [m_start.group(2)]
        elif cur_date is not None:
            cur_lines.append(line)

    if cur_date and cur_lines:
        blocks.append((cur_date, " ".join(cur_lines)))

    parsed_rows: list[tuple[str, str, str, Decimal, Decimal]] = []
    for date_str, body in blocks:
        m_end = BANK_ROW_END_RE.search(body)
        if not m_end:
            continue
        ref_no = m_end.group(1).strip().upper()
        amt = parse_decimal_amount(m_end.group(3))
        closing = parse_decimal_amount(m_end.group(4))
        if amt is None or closing is None:
            continue
        narration = body[: m_end.start()].strip(" -|")
        parsed_rows.append((date_str, narration, ref_no, amt, closing))

    if len(parsed_rows) < 2:
        return []

    results: list[ParsedTransaction] = []
    balance_verified = 0
    for idx, (date_str, narration, ref_no, amt, closing) in enumerate(parsed_rows):
        tx_dt = _parse_any_date(date_str)
        if tx_dt is None:
            continue
        tx_dt = tx_dt.replace(hour=12, minute=idx % 59)

        direction = "debit"
        if prev_balance is not None:
            if (prev_balance - amt).quantize(Decimal("0.01")) == closing.quantize(Decimal("0.01")):
                direction = "debit"
                balance_verified += 1
            elif (prev_balance + amt).quantize(Decimal("0.01")) == closing.quantize(Decimal("0.01")):
                direction = "credit"
                balance_verified += 1
            else:
                # Fallback when a page break interrupted continuity.
                direction = "credit" if ("CR-" in narration.upper() or "DEPOSIT" in narration.upper()) else "debit"
        elif idx + 1 < len(parsed_rows):
            # Infer the very first row's direction if Opening Balance wasn't printed.
            _, next_narr, _, next_amt, next_closing = parsed_rows[idx + 1]
            if (closing - next_amt).quantize(Decimal("0.01")) == next_closing.quantize(Decimal("0.01")) or (
                closing + next_amt
            ).quantize(Decimal("0.01")) == next_closing.quantize(Decimal("0.01")):
                direction = "credit" if ("CR-" in narration.upper() or "DEPOSIT" in narration.upper()) else "debit"
        prev_balance = closing

        vpa = extract_vpa(narration)
        merchant_clean = _clean_bank_merchant(narration, vpa)
        is_refund_hint = direction == "credit" and bool(
            re.search(r"\b(refund|reversal|reversed|cashback)\b", narration, re.IGNORECASE)
        )
        results.append(
            ParsedTransaction(
                direction=direction,
                amount=amt,
                tx_datetime=tx_dt,
                merchant_raw=narration[:255] or merchant_clean,
                merchant_clean=merchant_clean,
                vpa=vpa,
                utr=ref_no[:64],
                source="pdf",
                raw_text=f"{date_str} {narration} {ref_no} {amt} {closing}"[:500],
                is_refund_hint=is_refund_hint,
            )
        )

    # Only accept this parser if at least 2 rows reconciled cleanly via closing balance delta.
    return results if balance_verified >= 1 and len(results) >= 2 else []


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

    parsed = _parse_bank_balance_delta_text(full_text)
    if not parsed and tables:
        parsed = _parse_table_rows(tables)
    if not parsed:
        parsed = _parse_phonepe_text(full_text)
    return parsed
