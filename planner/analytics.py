"""Reality check, micro-spend leakage detection, planned-vs-actual, and yearly trends."""

import calendar
from collections import Counter, defaultdict
from datetime import date
import math


def compute_reality_check(
    estimates: dict[str, tuple[str, float]],
    actual_monthly_avg: dict[str, float],
) -> list[dict]:
    """
    Compare what users *think* they spend vs actual trailing averages.
    estimates: {slug: (category_name, estimated_amount)}
    """
    rows: list[dict] = []
    for slug, (name, est) in estimates.items():
        actual = float(actual_monthly_avg.get(slug, 0.0))
        if est <= 0 and actual <= 0:
            continue
        gap = actual - est
        gap_pct = (gap / est * 100.0) if est > 0 else (100.0 if actual > 0 else 0.0)
        if gap > 250:
            status = "underestimated"
        elif gap < -250:
            status = "overestimated"
        else:
            status = "accurate"
        rows.append(
            {
                "slug": slug,
                "name": name,
                "estimated": round(est, 2),
                "actual": round(actual, 2),
                "gap": round(gap, 2),
                "gap_pct": round(gap_pct, 1),
                "status": status,
            }
        )
    return sorted(rows, key=lambda r: abs(r["gap"]), reverse=True)


def compute_micro_spend_leakage(
    tx_rows: list[dict], threshold: float = 100.0
) -> dict:
    """Summarize silent small UPI payments (e.g. chai, snacks, auto) <= threshold."""
    total_spend = sum(float(r["amount"]) for r in tx_rows)
    micro_txs = [r for r in tx_rows if float(r["amount"]) <= threshold]
    micro_total = sum(float(r["amount"]) for r in micro_txs)

    by_merchant: dict[str, dict] = defaultdict(lambda: {"count": 0, "total": 0.0})
    for r in micro_txs:
        m = r["merchant_clean"]
        by_merchant[m]["count"] += 1
        by_merchant[m]["total"] += float(r["amount"])

    top_merchants = sorted(
        [{"merchant": k, "count": v["count"], "total": round(v["total"], 2)} for k, v in by_merchant.items()],
        key=lambda x: x["total"],
        reverse=True,
    )[:5]

    share_pct = round((micro_total / total_spend) * 100.0, 1) if total_spend > 0 else 0.0
    return {
        "threshold": threshold,
        "count": len(micro_txs),
        "total": round(micro_total, 2),
        "annualized": round(micro_total * 12, 2),
        "share_pct": share_pct,
        "top_merchants": top_merchants,
    }


def compute_planned_vs_actual(
    planned_by_slug: dict[str, tuple[str, str, float]],
    actual_by_slug: dict[str, float],
) -> list[dict]:
    """planned_by_slug: {slug: (name, color, planned_amount)}"""
    rows: list[dict] = []
    seen = set()
    for slug, (name, color, planned) in planned_by_slug.items():
        seen.add(slug)
        actual = float(actual_by_slug.get(slug, 0.0))
        variance = planned - actual  # positive = under budget
        used_pct = round((actual / planned) * 100.0, 1) if planned > 0 else (100.0 if actual > 0 else 0.0)
        rows.append(
            {
                "slug": slug,
                "name": name,
                "color": color,
                "planned": round(planned, 2),
                "actual": round(actual, 2),
                "variance": round(variance, 2),
                "used_pct": min(used_pct, 250.0),
                "over": actual > planned and planned > 0,
            }
        )
    # Include unbudgeted spend categories too.
    for slug, actual in actual_by_slug.items():
        if slug not in seen and actual > 0:
            rows.append(
                {
                    "slug": slug,
                    "name": slug.replace("-", " ").title(),
                    "color": "#94a3b8",
                    "planned": 0.0,
                    "actual": round(actual, 2),
                    "variance": round(-actual, 2),
                    "used_pct": 100.0,
                    "over": True,
                }
            )
    return sorted(rows, key=lambda r: r["actual"], reverse=True)


def compute_goal_eta_months(remaining_amount: float, monthly_savings: float) -> int | None:
    if remaining_amount <= 0:
        return 0
    if monthly_savings <= 0:
        return None
    return int(math.ceil(remaining_amount / monthly_savings))


def compute_yearly_summary(year: int, monthly_debits: dict[int, float], monthly_credits: dict[int, float], fallback_income: float = 0.0) -> dict:
    labels: list[str] = []
    income_series: list[float] = []
    expense_series: list[float] = []
    savings_series: list[float] = []
    total_income = 0.0
    total_expense = 0.0

    for m in range(1, 13):
        labels.append(calendar.month_abbr[m])
        exp = float(monthly_debits.get(m, 0.0))
        inc = float(monthly_credits.get(m, 0.0))
        if inc <= 0 and exp > 0 and fallback_income > 0:
            inc = float(fallback_income)
        sav = inc - exp
        income_series.append(round(inc, 2))
        expense_series.append(round(exp, 2))
        savings_series.append(round(sav, 2))
        total_income += inc
        total_expense += exp

    total_savings = total_income - total_expense
    savings_rate = round((total_savings / total_income) * 100.0, 1) if total_income > 0 else 0.0
    return {
        "year": year,
        "labels": labels,
        "income": income_series,
        "expenses": expense_series,
        "savings": savings_series,
        "total_income": round(total_income, 2),
        "total_expenses": round(total_expense, 2),
        "total_savings": round(total_savings, 2),
        "savings_rate": savings_rate,
    }
