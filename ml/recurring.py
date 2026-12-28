"""Detect recurring UPI autopay mandates and subscriptions via interval clustering."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from statistics import median
import re

CADENCE_WINDOWS = [
    ("weekly", 6, 8, 4.33),
    ("biweekly", 12, 16, 2.17),
    ("monthly", 25, 35, 1.0),
    ("quarterly", 84, 96, 0.33),
]


@dataclass
class RecurringItem:
    merchant_clean: str
    category_slug: str
    cadence: str
    typical_amount: float
    monthly_cost: float
    occurrences: int
    last_paid: date
    next_expected: date


def _norm_merchant(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (name or "").lower()).strip()


def detect_recurring_payments(tx_rows: list[dict], min_occurrences: int = 2) -> list[RecurringItem]:
    """Each row expects: merchant_clean, category_slug, amount, tx_datetime."""
    grouped: dict[str, list[dict]] = defaultdict(list)
    for row in tx_rows:
        if row.get("category_slug") in {"transfers", "income"}:
            continue
        key = _norm_merchant(row["merchant_clean"])
        if key and key != "unknown merchant":
            grouped[key].append(row)

    results: list[RecurringItem] = []
    for _, items in grouped.items():
        items_sorted = sorted(items, key=lambda r: r["tx_datetime"])
        if len(items_sorted) < min_occurrences:
            continue

        # Collapse multiple same-day payments to avoid mistaking cafés/tea stalls for subscriptions.
        by_day: dict[date, dict] = {}
        for item in items_sorted:
            d = item["tx_datetime"].date()
            if d not in by_day:
                by_day[d] = item
        dedup_days = [by_day[d] for d in sorted(by_day)]
        if len(dedup_days) < min_occurrences:
            continue

        amounts = [float(r["amount"]) for r in dedup_days]
        med_amt = median(amounts)
        if med_amt <= 0:
            continue

        # Amounts must stay reasonably tight (<= 15% relative deviation).
        if max(abs(a - med_amt) / med_amt for a in amounts) > 0.15:
            continue

        gaps = [
            (dedup_days[i]["tx_datetime"].date() - dedup_days[i - 1]["tx_datetime"].date()).days
            for i in range(1, len(dedup_days))
        ]
        if not gaps:
            continue
        med_gap = median(gaps)

        matched_cadence = None
        for label, lo, hi, multiplier in CADENCE_WINDOWS:
            if lo <= med_gap <= hi:
                # For 3+ occurrences, verify most gaps stay inside the cadence window.
                in_window = sum(1 for g in gaps if lo - 2 <= g <= hi + 2)
                if in_window / len(gaps) >= 0.7:
                    matched_cadence = (label, multiplier, round(med_gap))
                    break

        if not matched_cadence:
            continue

        label, multiplier, step_days = matched_cadence
        last_item = dedup_days[-1]
        last_paid = last_item["tx_datetime"].date()
        results.append(
            RecurringItem(
                merchant_clean=last_item["merchant_clean"],
                category_slug=last_item["category_slug"],
                cadence=label,
                typical_amount=round(med_amt, 2),
                monthly_cost=round(med_amt * multiplier, 2),
                occurrences=len(dedup_days),
                last_paid=last_paid,
                next_expected=last_paid + timedelta(days=int(step_days)),
            )
        )

    return sorted(results, key=lambda r: r.monthly_cost, reverse=True)
