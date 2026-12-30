"""Dynamic daily Safe-to-Spend calculator with weekend weighting and smooth recovery."""

import calendar
from dataclasses import dataclass
from datetime import date


@dataclass
class SafeToSpendResult:
    today: date
    days_in_month: int
    remaining_days: int
    is_weekend: bool
    weekend_weight: float
    monthly_income: float
    fixed_total: float
    savings_target: float
    vault_locked: float
    discretionary_pool: float
    spent_before_today: float
    spent_today: float
    remaining_pool_start_of_day: float
    today_allowance: float
    remaining_today: float
    flat_daily_average: float
    suggested_vault_lock: float
    pace_delta: float  # positive = ahead of plan (under budget), negative = overspent
    status: str  # "on_track", "ahead", "tight", "over_budget", "needs_setup"
    explanation: str


def _day_weight(d: date, weekend_weight: float) -> float:
    return weekend_weight if d.weekday() >= 5 else 1.0


def compute_safe_to_spend(
    *,
    today: date,
    monthly_income: float,
    fixed_total: float,
    savings_target: float,
    spent_before_today: float,
    spent_today: float,
    vault_locked: float = 0.0,
    weekend_weight: float = 1.35,
    recovery_days: int = 4,
) -> SafeToSpendResult:
    days_in_month = calendar.monthrange(today.year, today.month)[1]
    remaining_days = max(days_in_month - today.day + 1, 1)
    we_weight = min(max(float(weekend_weight), 0.6), 2.5)
    is_we = today.weekday() >= 5

    if monthly_income <= 0:
        return SafeToSpendResult(
            today=today,
            days_in_month=days_in_month,
            remaining_days=remaining_days,
            is_weekend=is_we,
            weekend_weight=round(we_weight, 2),
            monthly_income=0.0,
            fixed_total=round(fixed_total, 2),
            savings_target=round(savings_target, 2),
            vault_locked=round(vault_locked, 2),
            discretionary_pool=0.0,
            spent_before_today=round(spent_before_today, 2),
            spent_today=round(spent_today, 2),
            remaining_pool_start_of_day=0.0,
            today_allowance=0.0,
            remaining_today=0.0,
            flat_daily_average=0.0,
            suggested_vault_lock=0.0,
            pace_delta=0.0,
            status="needs_setup",
            explanation="Finish onboarding with your monthly income and fixed bills to unlock your daily limit.",
        )

    discretionary_pool = max(monthly_income - fixed_total - savings_target - vault_locked, 0.0)
    remaining_pool_sod = discretionary_pool - spent_before_today

    all_weights = [
        _day_weight(date(today.year, today.month, d), we_weight) for d in range(1, days_in_month + 1)
    ]
    total_weight = sum(all_weights) or float(days_in_month)
    elapsed_weight = sum(all_weights[: today.day - 1])
    remaining_weight = sum(all_weights[today.day - 1 :]) or 1.0
    today_weight = all_weights[today.day - 1]

    expected_spent_before_today = discretionary_pool * (elapsed_weight / total_weight)
    pace_delta = expected_spent_before_today - spent_before_today
    flat_daily = discretionary_pool / float(days_in_month)

    # Ideal allowance for today from the original schedule.
    baseline_today = discretionary_pool * (today_weight / total_weight)

    if remaining_pool_sod <= 0:
        today_allowance = 0.0
    elif pace_delta < 0:
        # Smooth recovery: absorb the overspend over `recovery_days` instead of dropping tomorrow to ₹0.
        effective_recovery = min(max(recovery_days, 1), remaining_days)
        recovery_slice = abs(pace_delta) / effective_recovery
        smoothed = max(baseline_today - recovery_slice, 0.0)
        weighted_remaining = remaining_pool_sod * (today_weight / remaining_weight)
        # Never allow more than the remaining pool itself; use the safer of smoothed vs remaining weighted pace.
        today_allowance = min(smoothed, weighted_remaining * 1.15, remaining_pool_sod)
    else:
        # Under budget: distribute remaining pool smoothly across remaining days by weekday/weekend weight.
        today_allowance = remaining_pool_sod * (today_weight / remaining_weight)

    today_allowance = round(max(today_allowance, 0.0), 2)
    remaining_today = round(today_allowance - spent_today, 2)
    suggested_vault_lock = round(max(remaining_today, 0.0), 2) if spent_today >= 0 and remaining_today > 0 else 0.0

    if remaining_pool_sod <= 0:
        status = "over_budget"
        explanation = (
            f"Monthly variable pool is exhausted by ₹{abs(remaining_pool_sod):,.0f}. "
            "Pause discretionary spends or adjust your savings target."
        )
    elif remaining_today < 0:
        status = "tight"
        spread_days = min(max(recovery_days, 1), max(remaining_days - 1, 1))
        per_day = abs(remaining_today) / spread_days
        explanation = (
            f"You are ₹{abs(remaining_today):,.0f} over today's limit. "
            f"Tomorrow will ease down by ~₹{per_day:,.0f}/day over the next {spread_days} days."
        )
    elif pace_delta >= flat_daily * 0.5:
        status = "ahead"
        explanation = (
            f"You're ₹{pace_delta:,.0f} ahead of schedule this month"
            + (" (weekend-weighted limit active)." if is_we else ".")
        )
    else:
        status = "on_track"
        day_label = "Weekend" if is_we else "Weekday"
        explanation = (
            f"{day_label} allowance based on ₹{remaining_pool_sod:,.0f} left across {remaining_days} days "
            f"(weekend weight {we_weight:.2f}x)."
        )

    return SafeToSpendResult(
        today=today,
        days_in_month=days_in_month,
        remaining_days=remaining_days,
        is_weekend=is_we,
        weekend_weight=round(we_weight, 2),
        monthly_income=round(monthly_income, 2),
        fixed_total=round(fixed_total, 2),
        savings_target=round(savings_target, 2),
        vault_locked=round(vault_locked, 2),
        discretionary_pool=round(discretionary_pool, 2),
        spent_before_today=round(spent_before_today, 2),
        spent_today=round(spent_today, 2),
        remaining_pool_start_of_day=round(remaining_pool_sod, 2),
        today_allowance=today_allowance,
        remaining_today=remaining_today,
        flat_daily_average=round(flat_daily, 2),
        suggested_vault_lock=suggested_vault_lock,
        pace_delta=round(pace_delta, 2),
        status=status,
        explanation=explanation,
    )


def build_daily_schedule(
    sts: SafeToSpendResult,
    daily_totals: dict[date, float],
) -> list[dict]:
    """Return per-day planned allowance vs actual spend across the current month."""
    year, month = sts.today.year, sts.today.month
    days_in_month = sts.days_in_month
    all_weights = [
        _day_weight(date(year, month, d), sts.weekend_weight) for d in range(1, days_in_month + 1)
    ]
    total_weight = sum(all_weights) or float(days_in_month)
    future_weight = sum(all_weights[sts.today.day :]) or 1.0
    pool_after_today = max(sts.remaining_pool_start_of_day - sts.spent_today, 0.0)

    schedule: list[dict] = []
    for day_num in range(1, days_in_month + 1):
        d = date(year, month, day_num)
        w = all_weights[day_num - 1]
        baseline_planned = sts.discretionary_pool * (w / total_weight) if sts.discretionary_pool > 0 else 0.0
        actual = float(daily_totals.get(d, 0.0))

        if day_num < sts.today.day:
            planned = round(baseline_planned, 0)
            state = "past_over" if actual > baseline_planned * 1.08 and actual > 0 else "past_ok"
        elif day_num == sts.today.day:
            planned = round(sts.today_allowance, 0)
            state = "today"
        else:
            planned = round(pool_after_today * (w / future_weight), 0) if pool_after_today > 0 else 0.0
            state = "upcoming"

        schedule.append(
            {
                "day": day_num,
                "iso": d.isoformat(),
                "weekday": calendar.day_abbr[d.weekday()][:2],
                "is_weekend": d.weekday() >= 5,
                "planned": int(planned),
                "actual": int(round(actual)),
                "state": state,
            }
        )
    return schedule
