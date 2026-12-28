"""Weekday/weekend-weighted monthly burn-rate forecasting with P10/P50/P90 bands."""

import calendar
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
import numpy as np

Z_90 = 1.2816  # 10th / 90th percentile multiplier under normal residual approximation.


@dataclass
class MonthForecast:
    year: int
    month: int
    days_in_month: int
    days_elapsed: int
    spent_to_date: float
    projected_p10: float
    projected_p50: float
    projected_p90: float
    weekday_avg: float
    weekend_avg: float
    learned_weekend_weight: float
    labels: list[str]
    actual_cumulative: list[float | None]
    p50_cumulative: list[float]
    p10_cumulative: list[float]
    p90_cumulative: list[float]


def estimate_weekend_weight(
    historical_daily: dict[date, float], fallback_weight: float = 1.35
) -> tuple[float, float, float]:
    """Return (weekday_avg, weekend_avg, weekend_weight) with light shrinkage when history is short."""
    weekdays = [amt for d, amt in historical_daily.items() if d.weekday() < 5]
    weekends = [amt for d, amt in historical_daily.items() if d.weekday() >= 5]

    if not weekdays and not weekends:
        return 0.0, 0.0, round(fallback_weight, 2)

    wd_avg = float(np.mean(weekdays)) if weekdays else 0.0
    we_avg = float(np.mean(weekends)) if weekends else wd_avg * fallback_weight

    if wd_avg <= 1.0 or len(weekends) < 4 or len(weekdays) < 10:
        return round(wd_avg, 2), round(we_avg, 2), round(fallback_weight, 2)

    raw_ratio = we_avg / wd_avg
    raw_ratio = min(max(raw_ratio, 0.6), 2.5)
    # Blend learned ratio with fallback based on sample count so small samples don't swing wildly.
    alpha = min(len(weekends) / 16.0, 1.0)
    blended = alpha * raw_ratio + (1 - alpha) * fallback_weight
    return round(wd_avg, 2), round(we_avg, 2), round(blended, 2)


def forecast_month_spend(
    year: int,
    month: int,
    today: date,
    daily_totals: dict[date, float],
    fallback_daily_budget: float = 0.0,
    fallback_weekend_weight: float = 1.35,
    fixed_total_already_paid_excluded: float = 0.0,
) -> MonthForecast:
    """
    Forecast cumulative variable spending across the month.
    `daily_totals` maps calendar dates (current + prior months) to variable debit totals.
    """
    days_in_month = calendar.monthrange(year, month)[1]
    month_start = date(year, month, 1)

    if (today.year, today.month) == (year, month):
        days_elapsed = today.day
    elif (today.year, today.month) > (year, month):
        days_elapsed = days_in_month
    else:
        days_elapsed = 0

    # History excludes future dates in the target month.
    history = {d: float(v) for d, v in daily_totals.items() if d < month_start}
    cur_month_days = {
        d: float(v) for d, v in daily_totals.items() if d.year == year and d.month == month and d <= today
    }

    # Combine prior days + current elapsed days (including zero-spend days in the current month).
    wd_vals: list[float] = []
    we_vals: list[float] = []
    combined_by_day: dict[date, float] = {}

    if history:
        first_hist = min(history)
        cur = first_hist
        while cur < month_start:
            val = history.get(cur, 0.0)
            combined_by_day[cur] = val
            (we_vals if cur.weekday() >= 5 else wd_vals).append(val)
            cur += date.resolution

    for day_num in range(1, days_elapsed + 1):
        d = date(year, month, day_num)
        val = cur_month_days.get(d, 0.0)
        combined_by_day[d] = val
        (we_vals if d.weekday() >= 5 else wd_vals).append(val)

    wd_avg, we_avg, we_weight = estimate_weekend_weight(combined_by_day, fallback_weekend_weight)

    if wd_avg <= 0 and fallback_daily_budget > 0:
        wd_avg = fallback_daily_budget
        we_avg = fallback_daily_budget * we_weight

    # Estimate daily volatility for uncertainty band width.
    wd_std = float(np.std(wd_vals, ddof=1)) if len(wd_vals) >= 5 else wd_avg * 0.45
    we_std = float(np.std(we_vals, ddof=1)) if len(we_vals) >= 4 else we_avg * 0.55

    # If the user's current month pace differs clearly from history, blend softly.
    cur_elapsed_vals = [cur_month_days.get(date(year, month, d), 0.0) for d in range(1, days_elapsed + 1)]
    spent_to_date = float(sum(cur_elapsed_vals))

    labels: list[str] = []
    actual_cum: list[float | None] = []
    p50_cum: list[float] = []
    p10_cum: list[float] = []
    p90_cum: list[float] = []

    running_actual = 0.0
    running_p50 = 0.0
    cum_variance = 0.0

    for day_num in range(1, days_in_month + 1):
        d = date(year, month, day_num)
        labels.append(f"{day_num:02d}")
        if day_num <= days_elapsed:
            running_actual += cur_month_days.get(d, 0.0)
            running_p50 = running_actual
            actual_cum.append(round(running_actual, 2))
            p50_cum.append(round(running_actual, 2))
            p10_cum.append(round(running_actual, 2))
            p90_cum.append(round(running_actual, 2))
        else:
            is_we = d.weekday() >= 5
            day_mean = we_avg if is_we else wd_avg
            day_std = we_std if is_we else wd_std
            running_p50 += day_mean
            cum_variance += day_std ** 2
            spread = Z_90 * float(np.sqrt(cum_variance))
            actual_cum.append(None)
            p50_cum.append(round(running_p50, 2))
            p10_cum.append(round(max(running_actual, running_p50 - spread), 2))
            p90_cum.append(round(running_p50 + spread, 2))

    # Avoid zero variance collapse when history is constant.
    final_p50 = p50_cum[-1] if p50_cum else 0.0
    final_p10 = p10_cum[-1] if p10_cum else 0.0
    final_p90 = p90_cum[-1] if p90_cum else 0.0

    return MonthForecast(
        year=year,
        month=month,
        days_in_month=days_in_month,
        days_elapsed=days_elapsed,
        spent_to_date=round(spent_to_date + fixed_total_already_paid_excluded, 2),
        projected_p10=round(final_p10 + fixed_total_already_paid_excluded, 2),
        projected_p50=round(final_p50 + fixed_total_already_paid_excluded, 2),
        projected_p90=round(final_p90 + fixed_total_already_paid_excluded, 2),
        weekday_avg=round(wd_avg, 2),
        weekend_avg=round(we_avg, 2),
        learned_weekend_weight=round(we_weight, 2),
        labels=labels,
        actual_cumulative=actual_cum,
        p50_cumulative=p50_cum,
        p10_cumulative=p10_cum,
        p90_cumulative=p90_cum,
    )
