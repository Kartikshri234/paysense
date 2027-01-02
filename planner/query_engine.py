"""Deterministic natural-language query parser mapped to safe, read-only Django ORM queries."""

import calendar
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
import re
from django.utils import timezone

from ledger.models import Transaction

CATEGORY_SYNONYMS: dict[str, str] = {
    "food": "food",
    "dining": "food",
    "eating": "food",
    "eat": "food",
    "restaurant": "food",
    "restaurants": "food",
    "snacks": "food",
    "snack": "food",
    "chai": "food",
    "tea": "food",
    "coffee": "food",
    "dinner": "food",
    "lunch": "food",
    "grocery": "groceries",
    "groceries": "groceries",
    "vegetables": "groceries",
    "kirana": "groceries",
    "travel": "travel",
    "commute": "travel",
    "cab": "travel",
    "cabs": "travel",
    "auto": "travel",
    "fuel": "travel",
    "petrol": "travel",
    "bill": "bills",
    "bills": "bills",
    "utility": "bills",
    "utilities": "bills",
    "electricity": "bills",
    "wifi": "bills",
    "broadband": "bills",
    "recharge": "bills",
    "rent": "rent",
    "hostel": "rent",
    "pg": "rent",
    "shopping": "shopping",
    "clothes": "shopping",
    "fashion": "shopping",
    "electronics": "shopping",
    "entertainment": "entertainment",
    "movies": "entertainment",
    "movie": "entertainment",
    "cinema": "entertainment",
    "health": "health",
    "medical": "health",
    "medicine": "health",
    "medicines": "health",
    "pharmacy": "health",
    "doctor": "health",
    "education": "education",
    "college": "education",
    "books": "education",
    "course": "education",
    "courses": "education",
    "subscription": "subscriptions",
    "subscriptions": "subscriptions",
    "subs": "subscriptions",
    "personal": "personal",
    "salon": "personal",
    "grooming": "personal",
    "laundry": "personal",
    "investment": "investments",
    "investments": "investments",
    "sip": "investments",
    "mutual fund": "investments",
    "income": "income",
    "salary": "income",
    "stipend": "income",
}

MONTH_MAP = {m.lower(): i for i, m in enumerate(calendar.month_name) if m}
MONTH_MAP.update({m.lower(): i for i, m in enumerate(calendar.month_abbr) if m})

EXAMPLE_QUERIES = [
    "How much did I spend on food on weekends last month?",
    "Top 5 merchants this year",
    "Small payments under 100 this month",
    "Biggest expenses in the last 30 days",
    "Average spend on travel",
    "Total income this year",
]


@dataclass
class LedgerQueryResult:
    question: str
    answer: str
    headline: str
    metric: str
    filters: list[str] = field(default_factory=list)
    audit_trace: str = ""
    rows: list[dict] = field(default_factory=list)
    columns: list[str] = field(default_factory=list)


def _extract_limit(text: str, default: int = 5) -> int:
    match = re.search(r"\btop\s+(\d{1,2})\b", text)
    if match:
        return min(max(int(match.group(1)), 1), 20)
    return default


def _extract_timeframe(text: str, today: date) -> tuple[date | None, date | None, str]:
    if "today" in text:
        return today, today, "today"
    if "yesterday" in text:
        y = today - timedelta(days=1)
        return y, y, "yesterday"
    if "last 7 days" in text or "past week" in text or "this week" in text:
        return today - timedelta(days=6), today, "last 7 days"
    if "last 30 days" in text or "past 30 days" in text:
        return today - timedelta(days=29), today, "last 30 days"
    if "last 90 days" in text or "last quarter" in text:
        return today - timedelta(days=89), today, "last 90 days"
    if "last month" in text:
        prev_end = today.replace(day=1) - timedelta(days=1)
        return prev_end.replace(day=1), prev_end, f"{calendar.month_name[prev_end.month]} {prev_end.year}"
    if "this month" in text:
        return today.replace(day=1), today, f"{calendar.month_name[today.month]} {today.year}"
    if "last year" in text:
        y = today.year - 1
        return date(y, 1, 1), date(y, 12, 31), str(y)
    if "this year" in text or "ytd" in text:
        return date(today.year, 1, 1), today, f"{today.year} YTD"
    if "all time" in text or "ever" in text:
        return None, None, "all time"

    # Match explicit month names (e.g. "in november", "nov 2026").
    month_pattern = r"\b(" + "|".join(sorted(MONTH_MAP.keys(), key=len, reverse=True)) + r")(?:\s+(20\d{2}))?\b"
    m_match = re.search(month_pattern, text)
    if m_match:
        m_num = MONTH_MAP[m_match.group(1)]
        yr = int(m_match.group(2)) if m_match.group(2) else today.year
        if not m_match.group(2) and m_num > today.month:
            yr -= 1
        last_day = calendar.monthrange(yr, m_num)[1]
        return date(yr, m_num, 1), date(yr, m_num, last_day), f"{calendar.month_name[m_num]} {yr}"

    # Match bare year (e.g. "in 2026").
    y_match = re.search(r"\b(20\d{2})\b", text)
    if y_match:
        yr = int(y_match.group(1))
        return date(yr, 1, 1), date(yr, 12, 31), str(yr)

    return None, None, "all time"


def _extract_category(text: str) -> str | None:
    for kw in sorted(CATEGORY_SYNONYMS.keys(), key=len, reverse=True):
        if re.search(rf"\b{re.escape(kw)}\b", text):
            return CATEGORY_SYNONYMS[kw]
    return None


def _extract_merchant(text: str) -> str | None:
    # Check quoted string first.
    q_match = re.search(r'["\']([^"\']{2,40})["\']', text)
    if q_match:
        return q_match.group(1).strip()

    known_brands = [
        "zomato", "swiggy", "dominos", "blinkit", "zepto", "dmart", "bigbasket",
        "uber", "ola", "rapido", "myntra", "amazon", "flipkart", "ajio",
        "netflix", "spotify", "apollo", "medplus", "bookmyshow", "pvr",
        "groww", "zerodha", "airtel", "jio", "irctc", "chai",
    ]
    for brand in known_brands:
        if re.search(rf"\b{brand}\b", text):
            return brand
    return None


def _extract_amount_bounds(text: str) -> tuple[float | None, float | None]:
    max_amt = None
    min_amt = None
    m_under = re.search(r"(?:under|below|less\s+than|<=)\s*(?:₹|rs\.?|inr)?\s*([\d,]+(?:\.\d+)?)", text)
    if m_under:
        max_amt = float(m_under.group(1).replace(",", ""))
    m_over = re.search(r"(?:over|above|more\s+than|greater\s+than|>=)\s*(?:₹|rs\.?|inr)?\s*([\d,]+(?:\.\d+)?)", text)
    if m_over:
        min_amt = float(m_over.group(1).replace(",", ""))
    return min_amt, max_amt


def run_ledger_query(user, question: str, today: date | None = None) -> LedgerQueryResult:
    today = today or timezone.localdate()
    raw_q = (question or "").strip()
    text = raw_q.lower()
    if not raw_q:
        return LedgerQueryResult(
            question="",
            answer="Ask a question like 'How much did I spend on food on weekends last month?'",
            headline="—",
            metric="empty",
        )

    is_credit = bool(re.search(r"\b(income|earned|received|salary|stipend|credited|refunds?)\b", text))
    direction = "credit" if is_credit else "debit"

    if re.search(r"\btop\b.*\bmerchant|\bwhere\b.*spend\s+(?:the\s+)?most|\bmost\s+frequent", text):
        metric = "top_merchants"
    elif re.search(r"\btop\b.*\bcategor|\bwhich\s+categor|\bbiggest\s+categor", text):
        metric = "top_categories"
    elif re.search(r"\bbiggest\b|\blargest\b|\bhighest\b|\bmost\s+expensive\b", text):
        metric = "biggest"
    elif re.search(r"\baverage\b|\bavg\b|\btypical\b", text):
        metric = "average"
    elif re.search(r"\bhow\s+many\b|\bcount\b|\bnumber\s+of\b", text):
        metric = "count"
    elif re.search(r"\bsave\b|\bsaved\b|\bsavings\b", text) and not is_credit:
        metric = "savings"
    else:
        metric = "sum"

    start_date, end_date, time_label = _extract_timeframe(text, today)
    day_mode = None
    if re.search(r"\bweekends?\b", text):
        day_mode = "weekend"
    elif re.search(r"\bweekdays?\b", text):
        day_mode = "weekday"

    category_slug = _extract_category(text)
    merchant_term = _extract_merchant(text)
    # If the user asked explicitly about a merchant brand, avoid over-restricting with category synonyms.
    if merchant_term and category_slug and merchant_term in {"chai"}:
        merchant_term = "chai"
    min_amt, max_amt = _extract_amount_bounds(text)
    limit = _extract_limit(text, default=5)

    filters_desc: list[str] = [f"period={time_label}"]
    audit_parts: list[str] = [
        "Transaction.objects.filter(user=current_user, is_duplicate=False, is_self_transfer=False)"
    ]

    if metric == "savings":
        qs = Transaction.objects.filter(
            user=user, is_duplicate=False, is_self_transfer=False, is_refund=False, is_reimbursed=False
        )
        if start_date:
            qs = qs.filter(tx_datetime__date__gte=start_date)
            audit_parts.append(f".filter(tx_datetime__date__gte='{start_date}')")
        if end_date:
            qs = qs.filter(tx_datetime__date__lte=end_date)
            audit_parts.append(f".filter(tx_datetime__date__lte='{end_date}')")
        txs = list(qs.select_related("category"))
        income_total = sum(float(t.amount) for t in txs if t.direction == "credit")
        expense_total = sum(
            float(t.amount)
            for t in txs
            if t.direction == "debit" and (not t.category or t.category.slug != "transfers")
        )
        net = income_total - expense_total
        return LedgerQueryResult(
            question=raw_q,
            answer=f"Net savings for {time_label}: ₹{net:,.0f} (₹{income_total:,.0f} income minus ₹{expense_total:,.0f} expenses).",
            headline=f"₹{net:,.0f}",
            metric="savings",
            filters=filters_desc,
            audit_trace="".join(audit_parts),
            columns=["Metric", "Amount"],
            rows=[
                {"a": "Credits / Income", "b": f"₹{income_total:,.0f}"},
                {"a": "Debits / Expenses", "b": f"₹{expense_total:,.0f}"},
                {"a": "Net Saved", "b": f"₹{net:,.0f}"},
            ],
        )

    qs = Transaction.objects.filter(
        user=user,
        direction=direction,
        is_duplicate=False,
        is_self_transfer=False,
        is_reimbursed=False,
    ).select_related("category")
    if direction == "debit":
        qs = qs.filter(is_refund=False).exclude(category__slug="transfers")
    filters_desc.append(f"direction={direction}")
    audit_parts.append(f".filter(direction='{direction}')")

    if start_date:
        qs = qs.filter(tx_datetime__date__gte=start_date)
        audit_parts.append(f".filter(date>='{start_date}')")
    if end_date:
        qs = qs.filter(tx_datetime__date__lte=end_date)
        audit_parts.append(f".filter(date<='{end_date}')")
    if merchant_term:
        qs = qs.filter(merchant_clean__icontains=merchant_term)
        filters_desc.append(f"merchant~{merchant_term}")
        audit_parts.append(f".filter(merchant_clean__icontains='{merchant_term}')")
    elif category_slug:
        qs = qs.filter(category__slug=category_slug)
        filters_desc.append(f"category={category_slug}")
        audit_parts.append(f".filter(category__slug='{category_slug}')")
    if min_amt is not None:
        qs = qs.filter(amount__gte=min_amt)
        filters_desc.append(f"amount>={min_amt:.0f}")
        audit_parts.append(f".filter(amount__gte={min_amt:.2f})")
    if max_amt is not None:
        qs = qs.filter(amount__lte=max_amt)
        filters_desc.append(f"amount<={max_amt:.0f}")
        audit_parts.append(f".filter(amount__lte={max_amt:.2f})")

    txs = list(qs)
    if day_mode == "weekend":
        txs = [t for t in txs if timezone.localtime(t.tx_datetime).weekday() >= 5]
        filters_desc.append("days=weekend")
        audit_parts.append(" [local weekday >= 5]")
    elif day_mode == "weekday":
        txs = [t for t in txs if timezone.localtime(t.tx_datetime).weekday() < 5]
        filters_desc.append("days=weekday")
        audit_parts.append(" [local weekday < 5]")

    total = sum(float(t.amount) for t in txs)
    count = len(txs)
    audit_trace = "".join(audit_parts)

    if count == 0:
        return LedgerQueryResult(
            question=raw_q,
            answer=f"No matching {direction} transactions found for {', '.join(filters_desc)}.",
            headline="₹0" if metric != "count" else "0",
            metric=metric,
            filters=filters_desc,
            audit_trace=audit_trace,
        )

    if metric == "top_merchants":
        grouped: dict[str, dict] = defaultdict(lambda: {"count": 0, "total": 0.0})
        for t in txs:
            grouped[t.merchant_clean]["count"] += 1
            grouped[t.merchant_clean]["total"] += float(t.amount)
        ranked = sorted(grouped.items(), key=lambda kv: kv[1]["total"], reverse=True)[:limit]
        rows = [{"a": m, "b": f"{v['count']} txns", "c": f"₹{v['total']:,.0f}"} for m, v in ranked]
        top_name, top_stats = ranked[0]
        return LedgerQueryResult(
            question=raw_q,
            answer=f"Top merchant for {time_label} is {top_name} (₹{top_stats['total']:,.0f} across {top_stats['count']} payments).",
            headline=top_name,
            metric=metric,
            filters=filters_desc,
            audit_trace=audit_trace,
            columns=["Merchant", "Count", "Total"],
            rows=rows,
        )

    if metric == "top_categories":
        grouped_c: dict[str, dict] = defaultdict(lambda: {"count": 0, "total": 0.0})
        for t in txs:
            cname = t.category.name if t.category else "Other"
            grouped_c[cname]["count"] += 1
            grouped_c[cname]["total"] += float(t.amount)
        ranked = sorted(grouped_c.items(), key=lambda kv: kv[1]["total"], reverse=True)[:limit]
        rows = [{"a": c, "b": f"{v['count']} txns", "c": f"₹{v['total']:,.0f}"} for c, v in ranked]
        top_name, top_stats = ranked[0]
        return LedgerQueryResult(
            question=raw_q,
            answer=f"Top category for {time_label} is {top_name} (₹{top_stats['total']:,.0f}).",
            headline=top_name,
            metric=metric,
            filters=filters_desc,
            audit_trace=audit_trace,
            columns=["Category", "Count", "Total"],
            rows=rows,
        )

    if metric == "biggest":
        top_txs = sorted(txs, key=lambda t: float(t.amount), reverse=True)[:limit]
        rows = [
            {
                "a": timezone.localtime(t.tx_datetime).strftime("%d %b %Y"),
                "b": t.merchant_clean,
                "c": f"₹{float(t.amount):,.0f}",
            }
            for t in top_txs
        ]
        biggest = top_txs[0]
        return LedgerQueryResult(
            question=raw_q,
            answer=f"Largest matching transaction is ₹{float(biggest.amount):,.0f} at {biggest.merchant_clean}.",
            headline=f"₹{float(biggest.amount):,.0f}",
            metric=metric,
            filters=filters_desc,
            audit_trace=audit_trace,
            columns=["Date", "Merchant", "Amount"],
            rows=rows,
        )

    if metric == "average":
        avg = total / count
        sample = sorted(txs, key=lambda t: t.tx_datetime, reverse=True)[:6]
        rows = [
            {"a": timezone.localtime(t.tx_datetime).strftime("%d %b %Y"), "b": t.merchant_clean, "c": f"₹{float(t.amount):,.0f}"}
            for t in sample
        ]
        return LedgerQueryResult(
            question=raw_q,
            answer=f"Average amount is ₹{avg:,.0f} across {count} transactions (total ₹{total:,.0f}).",
            headline=f"₹{avg:,.0f}",
            metric=metric,
            filters=filters_desc,
            audit_trace=audit_trace,
            columns=["Date", "Merchant", "Amount"],
            rows=rows,
        )

    if metric == "count":
        sample = sorted(txs, key=lambda t: t.tx_datetime, reverse=True)[:8]
        rows = [
            {"a": timezone.localtime(t.tx_datetime).strftime("%d %b %Y"), "b": t.merchant_clean, "c": f"₹{float(t.amount):,.0f}"}
            for t in sample
        ]
        return LedgerQueryResult(
            question=raw_q,
            answer=f"Found {count} matching transactions totaling ₹{total:,.0f}.",
            headline=str(count),
            metric=metric,
            filters=filters_desc,
            audit_trace=audit_trace,
            columns=["Date", "Merchant", "Amount"],
            rows=rows,
        )

    sample = sorted(txs, key=lambda t: float(t.amount), reverse=True)[:8]
    rows = [
        {"a": timezone.localtime(t.tx_datetime).strftime("%d %b %Y"), "b": t.merchant_clean, "c": f"₹{float(t.amount):,.0f}"}
        for t in sample
    ]
    verb = "received" if direction == "credit" else "spent"
    return LedgerQueryResult(
        question=raw_q,
        answer=f"You {verb} ₹{total:,.0f} across {count} matching transactions ({time_label}).",
        headline=f"₹{total:,.0f}",
        metric="sum",
        filters=filters_desc,
        audit_trace=audit_trace,
        columns=["Date", "Merchant", "Amount"],
        rows=rows,
    )
