from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
import re

VPA_RE = re.compile(r"\b([a-zA-Z0-9._-]{2,}@(?:ok(?:hdfcbank|icici|axis|sbi)|ybl|ibl|axl|paytm|upi|apl|ptsbi|pthdfc|ptaxis|freecharge|airtel|jio|fbl|icici|hdfcbank|sbi|kotak|barodampay|[a-z]{2,15}))\b", re.IGNORECASE)
UTR_RE = re.compile(
    r"(?:utr(?:\s*no\.?|\s*number)?|ref(?:\s*no\.?|\s*id)?|rrn|upi\s*ref|txn(?:\s*id)?|transaction\s*id)[:\s#-]*([a-zA-Z0-9]{8,24})",
    re.IGNORECASE,
)
TWELVE_DIGIT_UTR_RE = re.compile(r"(?<!\d)(\d{12})(?!\d)")
UPI_NARRATION_NOISE_RE = re.compile(
    r"\b(?:upi|dr|cr|imps|neft|rtgs|pos|ecom|paytm|phonepe|gpay|googlepay|icic|icici|hdfc|sbin|sbi|utib|axis|kkbk|kotak|yesb|barbob|pay|to|from|paid|payment|sent|ref|utr|rrn|no|txn|id|via|on|vpa|info)\b",
    re.IGNORECASE,
)
BANK_IFSC_RE = re.compile(r"\b[A-Z]{4}0[A-Z0-9]{6}\b")
LONG_DIGITS_RE = re.compile(r"\b\d{6,}\b")


@dataclass
class ParsedTransaction:
    direction: str  # "debit" or "credit"
    amount: Decimal
    tx_datetime: datetime
    merchant_raw: str
    merchant_clean: str
    vpa: str = ""
    utr: str = ""
    account_last4: str = ""
    source: str = "sms"
    raw_text: str = ""
    is_refund_hint: bool = False


def parse_decimal_amount(raw: str) -> Decimal | None:
    if not raw:
        return None
    cleaned = re.sub(r"[^\d.]", "", str(raw).replace(",", ""))
    if not cleaned:
        return None
    try:
        value = Decimal(cleaned)
        return value if value > 0 else None
    except InvalidOperation:
        return None


def extract_vpa(text: str) -> str:
    match = VPA_RE.search(text or "")
    return match.group(1).lower() if match else ""


def extract_utr(text: str) -> str:
    raw = text or ""
    match = UTR_RE.search(raw)
    if match:
        candidate = match.group(1).strip()
        # Reject common false matches like pure words.
        if any(ch.isdigit() for ch in candidate):
            return candidate.upper()
    twelve = TWELVE_DIGIT_UTR_RE.search(raw)
    if twelve:
        return twelve.group(1)
    return ""


def clean_merchant_name(raw: str, vpa: str = "") -> str:
    text = (raw or "").strip()
    if text:
        text = VPA_RE.sub(" ", text)
        text = BANK_IFSC_RE.sub(" ", text)
        text = LONG_DIGITS_RE.sub(" ", text)
        text = re.sub(r"[/\\|_*:#]+", " ", text)
        text = UPI_NARRATION_NOISE_RE.sub(" ", text)
        text = re.sub(r"[^a-zA-Z0-9&'.\-\s]", " ", text)
        text = re.sub(r"\s+", " ", text).strip(" .-")
    if len(text) < 2 and vpa:
        handle = vpa.split("@", 1)[0]
        handle = re.sub(r"[._-]+", " ", handle)
        handle = re.sub(r"\d+$", "", handle).strip()
        text = handle
    if not text:
        return "Unknown Merchant"
    if len(text) > 80:
        text = text[:80].rstrip()
    return " ".join(w.capitalize() if not w.isupper() or len(w) > 3 else w for w in text.split())
