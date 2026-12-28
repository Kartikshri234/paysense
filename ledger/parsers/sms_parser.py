from datetime import datetime
import re
from django.utils import timezone
from .common import (
    ParsedTransaction,
    clean_merchant_name,
    extract_utr,
    extract_vpa,
    parse_decimal_amount,
)

AMOUNT_RE = re.compile(
    r"(?:rs\.?|inr|₹)\s*([\d,]+(?:\.\d{1,2})?)",
    re.IGNORECASE,
)
ACCOUNT_RE = re.compile(
    r"(?:a/c|acct?|account|card)\s*(?:no\.?|ending|with)?\s*[*xX]*(\d{3,6})",
    re.IGNORECASE,
)
DATE_PATTERNS = [
    (re.compile(r"\b(\d{1,2}[-/]\d{1,2}[-/]\d{2,4})(?:\s+(\d{1,2}:\d{2}(?::\d{2})?))?\b"), ["%d-%m-%y", "%d-%m-%Y", "%d/%m/%y", "%d/%m/%Y"]),
    (re.compile(r"\b(\d{1,2}[-\s][A-Za-z]{3}[-\s]\d{2,4})(?:\s+(\d{1,2}:\d{2}(?::\d{2})?))?\b"), ["%d-%b-%y", "%d-%b-%Y", "%d %b %y", "%d %b %Y"]),
    (re.compile(r"\b([A-Za-z]{3}\s+\d{1,2},?\s+\d{4})(?:\s+(\d{1,2}:\d{2}(?:\s*[AP]M)?))?\b", re.IGNORECASE), ["%b %d, %Y", "%b %d %Y"]),
]
MERCHANT_CUE_RES = [
    re.compile(r"(?:paid\s+to|sent\s+to|transfer(?:red)?\s+to|towards|at)\s+([A-Za-z0-9&'.@\-\s/]{2,50}?)(?:\s+(?:on|via|ref|utr|upi|using|from|avl|bal|not\s+you)|\.|,|$)", re.IGNORECASE),
    re.compile(r"(?:received\s+from|credited\s+by|from)\s+([A-Za-z0-9&'.@\-\s/]{2,50}?)(?:\s+(?:on|via|ref|utr|upi|to|avl|bal)|\.|,|$)", re.IGNORECASE),
    re.compile(r"(?:info[:\s]+)(upi/[^\n,;]{4,70})", re.IGNORECASE),
]

DEBIT_WORDS = re.compile(r"\b(debited|spent|paid|sent|withdrawn|purchase|deducted)\b", re.IGNORECASE)
CREDIT_WORDS = re.compile(r"\b(credited|received|deposited|refund|refunded|reversed|cashback)\b", re.IGNORECASE)
REFUND_WORDS = re.compile(r"\b(refund|refunded|reversal|reversed|chargeback)\b", re.IGNORECASE)
ALERT_SPLIT_RE = re.compile(
    r"(?=\b(?:Dear\s+(?:Customer|UPI|SBI|HDFC|ICICI)|Rs\.?\s*[\d,.]+\s+(?:debited|credited|spent|paid)|INR\s*[\d,.]+\s+(?:debited|credited)|Sent\s+Rs\.?|Paid\s+Rs\.?|You\s+have\s+(?:paid|sent|received))\b)",
    re.IGNORECASE,
)


def _extract_datetime(text: str, fallback: datetime | None = None) -> datetime:
    for pattern, formats in DATE_PATTERNS:
        match = pattern.search(text)
        if not match:
            continue
        date_str = re.sub(r"\s+", " ", match.group(1)).strip()
        time_str = match.group(2).strip() if match.group(2) else ""
        for fmt in formats:
            candidate_fmts = [fmt]
            if time_str:
                if "M" in time_str.upper():
                    candidate_fmts = [f"{fmt} %I:%M %p", f"{fmt} %I:%M%p", fmt]
                elif time_str.count(":") == 2:
                    candidate_fmts = [f"{fmt} %H:%M:%S", fmt]
                else:
                    candidate_fmts = [f"{fmt} %H:%M", fmt]
            for full_fmt in candidate_fmts:
                try:
                    raw = f"{date_str} {time_str}".strip() if "%" in full_fmt and " " in full_fmt and full_fmt != fmt else date_str
                    dt = datetime.strptime(raw, full_fmt)
                    return timezone.make_aware(dt, timezone.get_current_timezone())
                except ValueError:
                    continue
    return fallback or timezone.now()


def _detect_direction(text: str) -> str:
    debit_match = DEBIT_WORDS.search(text)
    credit_match = CREDIT_WORDS.search(text)
    if debit_match and credit_match:
        return "debit" if debit_match.start() < credit_match.start() else "credit"
    if credit_match:
        return "credit"
    return "debit"


def _extract_merchant(text: str, vpa: str) -> str:
    for cue in MERCHANT_CUE_RES:
        match = cue.search(text)
        if match:
            candidate = match.group(1).strip()
            if candidate:
                return candidate
    if vpa:
        return vpa
    return text[:60].strip()


def parse_sms_message(message: str, default_dt: datetime | None = None) -> ParsedTransaction | None:
    text = " ".join((message or "").split())
    if len(text) < 10:
        return None
    if not (DEBIT_WORDS.search(text) or CREDIT_WORDS.search(text)):
        return None

    amount_match = AMOUNT_RE.search(text)
    if not amount_match:
        return None
    amount = parse_decimal_amount(amount_match.group(1))
    if amount is None:
        return None

    direction = _detect_direction(text)
    vpa = extract_vpa(text)
    utr = extract_utr(text)
    acct_match = ACCOUNT_RE.search(text)
    account_last4 = acct_match.group(1)[-4:] if acct_match else ""
    merchant_raw = _extract_merchant(text, vpa)
    merchant_clean = clean_merchant_name(merchant_raw, vpa=vpa)
    tx_dt = _extract_datetime(text, fallback=default_dt)
    is_refund_hint = bool(REFUND_WORDS.search(text)) and direction == "credit"

    return ParsedTransaction(
        direction=direction,
        amount=amount,
        tx_datetime=tx_dt,
        merchant_raw=merchant_raw[:255],
        merchant_clean=merchant_clean,
        vpa=vpa,
        utr=utr,
        account_last4=account_last4,
        source="sms",
        raw_text=text,
        is_refund_hint=is_refund_hint,
    )


def parse_sms_batch(raw_text: str) -> list[ParsedTransaction]:
    """Parse one or many pasted bank/UPI SMS alerts into structured transactions."""
    if not raw_text or not raw_text.strip():
        return []

    blocks = [b.strip() for b in re.split(r"\n\s*\n+", raw_text.strip()) if b.strip()]
    chunks: list[str] = []
    for block in blocks:
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if len(lines) > 1 and sum(1 for ln in lines if AMOUNT_RE.search(ln)) > 1:
            chunks.extend(lines)
        else:
            split_parts = [p.strip() for p in ALERT_SPLIT_RE.split(block) if p.strip()]
            chunks.extend(split_parts if len(split_parts) > 1 else [block])

    results: list[ParsedTransaction] = []
    for chunk in chunks:
        parsed = parse_sms_message(chunk)
        if parsed is not None:
            results.append(parsed)
    return results
