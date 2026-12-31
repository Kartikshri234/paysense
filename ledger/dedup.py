from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
import hashlib
import re
from difflib import SequenceMatcher

SELF_TRANSFER_WORDS = re.compile(
    r"\b(self\s*transfer|own\s*account|to\s*self|wallet\s*top\s*-?\s*up|wallet\s*load|phonepe\s*wallet)\b",
    re.IGNORECASE,
)


@dataclass
class ExistingTxView:
    id: int | None
    direction: str
    amount: Decimal
    tx_datetime: object
    merchant_clean: str
    utr: str = ""
    is_duplicate: bool = False


def build_dedup_hash(direction: str, amount: Decimal, tx_datetime, merchant_clean: str, utr: str = "") -> str:
    if utr:
        key = f"utr:{direction}:{utr.strip().upper()}"
    else:
        date_key = tx_datetime.strftime("%Y-%m-%d")
        norm_merchant = re.sub(r"\s+", " ", (merchant_clean or "").strip().lower())
        key = f"sig:{direction}:{Decimal(amount):.2f}:{date_key}:{norm_merchant}"
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _merchant_similarity(a: str, b: str) -> float:
    left = re.sub(r"[^a-z0-9]+", " ", (a or "").lower()).strip()
    right = re.sub(r"[^a-z0-9]+", " ", (b or "").lower()).strip()
    if not left or not right:
        return 0.0
    if left in right or right in left:
        return 0.92
    return SequenceMatcher(None, left, right).ratio()


def is_duplicate_transaction(
    direction: str,
    amount: Decimal,
    tx_datetime,
    merchant_clean: str,
    utr: str,
    existing: list[ExistingTxView],
    window_hours: int = 36,
    min_similarity: float = 0.65,
) -> tuple[bool, str]:
    """Detect duplicates across SMS alerts and bank/PhonePe statements."""
    utr_norm = (utr or "").strip().upper()
    amt = Decimal(amount).quantize(Decimal("0.01"))

    for item in existing:
        if item.is_duplicate or item.direction != direction:
            continue

        # 1. When both rows carry bank UTR/RRN numbers, trust them: equal = duplicate, different = distinct txns.
        item_utr = (item.utr or "").strip().upper()
        if utr_norm and item_utr:
            if utr_norm == item_utr:
                return True, f"utr_match:{utr_norm}"
            continue

        # 2. Fuzzy match only when at least one source is missing a UTR (e.g. an abbreviated SMS alert).
        if Decimal(item.amount).quantize(Decimal("0.01")) != amt:
            continue
        delta = abs(tx_datetime - item.tx_datetime)
        if delta <= timedelta(hours=window_hours):
            sim = _merchant_similarity(merchant_clean, item.merchant_clean)
            if sim >= min_similarity:
                return True, f"fuzzy_match:{sim:.2f}"
            # Same amount within 10 minutes is usually the same UPI payment when one source omits merchant text.
            if delta <= timedelta(minutes=10) and (
                "unknown" in merchant_clean.lower() or "unknown" in item.merchant_clean.lower()
            ):
                return True, "time_amount_match"

    return False, ""


def detect_self_transfer(
    merchant_raw: str,
    vpa: str,
    user_vpas: set[str] | None = None,
    raw_text: str = "",
) -> bool:
    combined = f"{merchant_raw} {raw_text}"
    if SELF_TRANSFER_WORDS.search(combined):
        return True
    if vpa and user_vpas:
        if vpa.strip().lower() in {u.strip().lower() for u in user_vpas if u}:
            return True
    return False


def detect_refund_pair(
    direction: str,
    amount: Decimal,
    tx_datetime,
    merchant_clean: str,
    is_refund_hint: bool,
    existing: list[ExistingTxView],
    max_days: int = 10,
) -> bool:
    if direction != "credit":
        return False
    if is_refund_hint:
        return True

    amt = Decimal(amount).quantize(Decimal("0.01"))
    for item in existing:
        if item.direction != "debit" or item.is_duplicate:
            continue
        if Decimal(item.amount).quantize(Decimal("0.01")) != amt:
            continue
        delta = tx_datetime - item.tx_datetime
        if timedelta(0) <= delta <= timedelta(days=max_days):
            if _merchant_similarity(merchant_clean, item.merchant_clean) >= 0.65:
                return True
    return False
