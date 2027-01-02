from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from django.db.models import Sum
from django.utils import timezone

from core.models import FinancialProfile, FixedCommitment, SavingsGoal
from ledger.models import Category, Transaction
from ledger.services import ensure_default_categories
from ml.forecasting import MonthForecast, forecast_month_spend
from ml.recurring import RecurringItem, detect_recurring_payments
from .analytics import (
    compute_goal_eta_months,
    compute_micro_spend_leakage,
    compute_planned_vs_actual,
    compute_reality_check,
    compute_yearly_summary,
)
from .models import CategoryBudget, CategoryEstimate, DailyVaultEntry, MonthlyPlan
from .optimizer import CategoryInput, OptimizationPlanResult, optimize_monthly_budget
from .safe_to_spend import SafeToSpendResult, build_daily_schedule, compute_safe_to_spend

NON_VARIABLE_SLUGS = {"rent", "investments", "transfers", "income"}
EXCLUDED_REPORT_SLUGS = {"transfers", "income"}


def get_or_create_profile(user) -> FinancialProfile:
    profile, _ = FinancialProfile.objects.get_or_create(user=user)
    return profile


def get_active_fixed_total(user) -> float:
    total = (
        FixedCommitment.objects.filter(user=user, is_active=True).aggregate(s=Sum("amount"))["s"]
        or Decimal("0.00")
    )
    return float(total)


def get_vault_month_total(user, year: int, month: int) -> float:
    locks = (
        DailyVaultEntry.objects.filter(
            user=user, date__year=year, date__month=month, entry_type="lock"
        ).aggregate(s=Sum("amount"))["s"]
        or Decimal("0.00")
    )
    return float(locks)


def get_vault_total_balance(user) -> float:
    deposits = (
        DailyVaultEntry.objects.filter(
            user=user, entry_type__in=["lock", "manual"]
        ).aggregate(s=Sum("amount"))["s"]
        or Decimal("0.00")
    )
    withdrawals = (
        DailyVaultEntry.objects.filter(user=user, entry_type="withdraw").aggregate(s=Sum("amount"))["s"]
        or Decimal("0.00")
    )
    return max(float(deposits - withdrawals), 0.0)


def _valid_debit_qs(user):
    return (
        Transaction.objects.filter(
            user=user,
            direction="debit",
            is_duplicate=False,
            is_self_transfer=False,
            is_refund=False,
            is_reimbursed=False,
        )
        .select_related("category")
    )


def get_variable_spend_by_day(user, since_date: date | None = None) -> dict[date, float]:
    qs = _valid_debit_qs(user).select_related(None).exclude(category__slug__in=NON_VARIABLE_SLUGS)
    if since_date:
        qs = qs.filter(tx_datetime__date__gte=since_date)
    totals: dict[date, float] = defaultdict(float)
    for tx in qs.only("tx_datetime", "amount"):
        totals[timezone.localtime(tx.tx_datetime).date()] += float(tx.amount)
    return dict(totals)


def get_month_category_spend(user, year: int, month: int, variable_only: bool = False) -> dict[str, float]:
    qs = _valid_debit_qs(user).filter(tx_datetime__year=year, tx_datetime__month=month)
    if variable_only:
        qs = qs.exclude(category__slug__in=NON_VARIABLE_SLUGS)
    else:
        qs = qs.exclude(category__slug__in=EXCLUDED_REPORT_SLUGS)
    by_slug: dict[str, float] = defaultdict(float)
    for tx in qs:
        slug = tx.category.slug if tx.category else "other"
        by_slug[slug] += float(tx.amount)
    return dict(by_slug)


def get_trailing_category_averages(user, ref_date: date, months: int = 3) -> dict[str, float]:
    cutoff = (ref_date.replace(day=1) - timedelta(days=months * 31)).replace(day=1)
    qs = _valid_debit_qs(user).filter(
        tx_datetime__date__gte=cutoff,
        tx_datetime__date__lt=ref_date.replace(day=1),
    ).exclude(category__slug__in=NON_VARIABLE_SLUGS)

    month_keys: set[tuple[int, int]] = set()
    totals: dict[str, float] = defaultdict(float)
    for tx in qs:
        dt = timezone.localtime(tx.tx_datetime)
        month_keys.add((dt.year, dt.month))
        slug = tx.category.slug if tx.category else "other"
        totals[slug] += float(tx.amount)

    # Fall back to current-month-to-date totals when no prior closed months exist yet.
    if not month_keys:
        cur = get_month_category_spend(user, ref_date.year, ref_date.month, variable_only=True)
        return cur

    denom = max(len(month_keys), 1)
    return {slug: round(val / denom, 2) for slug, val in totals.items()}


def get_reference_category_inputs(user, ref_date: date | None = None) -> list[CategoryInput]:
    ref_date = ref_date or timezone.localdate()
    ensure_default_categories()
    categories = [
        c for c in Category.objects.filter(user__isnull=True) if c.slug not in NON_VARIABLE_SLUGS
    ]
    estimates = {
        e.category.slug: e
        for e in CategoryEstimate.objects.filter(user=user).select_related("category")
    }
    trailing = get_trailing_category_averages(user, ref_date=ref_date)

    inputs: list[CategoryInput] = []
    for cat in categories:
        est_obj = estimates.get(cat.slug)
        est_amt = float(est_obj.estimated_amount) if est_obj else 0.0
        min_floor = float(est_obj.min_essential_floor) if est_obj else 0.0
        hist_amt = float(trailing.get(cat.slug, 0.0))
        # Prefer actual trailing history when available; fall back to onboarding estimate.
        ref_amt = hist_amt if hist_amt > 0 else est_amt
        if ref_amt > 0:
            inputs.append(
                CategoryInput(
                    slug=cat.slug,
                    name=cat.name,
                    is_essential=cat.is_essential,
                    reference_amount=ref_amt,
                    min_floor=min_floor,
                )
            )
    return inputs


def build_forecast_for_user(user, year: int | None = None, month: int | None = None, today: date | None = None) -> MonthForecast:
    today = today or timezone.localdate()
    year = year or today.year
    month = month or today.month
    profile = get_or_create_profile(user)
    fixed_total = get_active_fixed_total(user)
    since = today - timedelta(days=180)
    daily_totals = get_variable_spend_by_day(user, since_date=since)
    discretionary_pool = max(float(profile.monthly_income) - fixed_total - float(profile.savings_target), 0.0)
    fallback_daily = discretionary_pool / 30.0 if discretionary_pool > 0 else 0.0

    return forecast_month_spend(
        year=year,
        month=month,
        today=today,
        daily_totals=daily_totals,
        fallback_daily_budget=fallback_daily,
        fallback_weekend_weight=profile.weekend_weight,
        fixed_total_already_paid_excluded=fixed_total,
    )


def build_safe_to_spend_for_user(user, today: date | None = None) -> SafeToSpendResult:
    today = today or timezone.localdate()
    profile = get_or_create_profile(user)
    fixed_total = get_active_fixed_total(user)
    vault_locked = get_vault_month_total(user, today.year, today.month)

    month_start = today.replace(day=1)
    daily_totals = get_variable_spend_by_day(user, since_date=month_start)
    spent_before_today = sum(
        val for d, val in daily_totals.items() if d.year == today.year and d.month == today.month and d < today
    )
    spent_today = daily_totals.get(today, 0.0)

    # Use learned weekend ratio once enough historical data exists.
    forecast = build_forecast_for_user(user, today.year, today.month, today=today)
    weekend_weight = forecast.learned_weekend_weight or profile.weekend_weight

    # If the user saved a monthly plan for this month, respect its savings target.
    active_plan = MonthlyPlan.objects.filter(user=user, year=today.year, month=today.month).first()
    savings_target = float(active_plan.savings_target) if active_plan else float(profile.savings_target)
    monthly_income = float(active_plan.monthly_income) if active_plan else float(profile.monthly_income)

    return compute_safe_to_spend(
        today=today,
        monthly_income=monthly_income,
        fixed_total=fixed_total,
        savings_target=savings_target,
        spent_before_today=spent_before_today,
        spent_today=spent_today,
        vault_locked=vault_locked,
        weekend_weight=weekend_weight,
        recovery_days=profile.recovery_days,
    )


def build_daily_schedule_for_user(user, sts: SafeToSpendResult | None = None) -> list[dict]:
    sts = sts or build_safe_to_spend_for_user(user)
    month_start = sts.today.replace(day=1)
    daily_totals = get_variable_spend_by_day(user, since_date=month_start)
    return build_daily_schedule(sts, daily_totals)


def preview_optimized_plan(
    user, savings_target: float | None = None, ref_date: date | None = None
) -> OptimizationPlanResult:
    ref_date = ref_date or timezone.localdate()
    profile = get_or_create_profile(user)
    fixed_total = get_active_fixed_total(user)
    target = float(profile.savings_target) if savings_target is None else float(savings_target)
    inputs = get_reference_category_inputs(user, ref_date=ref_date)
    return optimize_monthly_budget(
        monthly_income=float(profile.monthly_income),
        fixed_total=fixed_total,
        savings_target=target,
        categories=inputs,
    )


def save_monthly_plan(user, year: int, month: int, savings_target: float) -> tuple[MonthlyPlan, OptimizationPlanResult]:
    result = preview_optimized_plan(user, savings_target=savings_target, ref_date=date(year, month, 15))
    profile = get_or_create_profile(user)
    profile.savings_target = Decimal(str(round(result.effective_savings, 2)))
    profile.save(update_fields=["savings_target", "updated_at"])

    plan, _ = MonthlyPlan.objects.update_or_create(
        user=user,
        year=year,
        month=month,
        defaults={
            "mode": "optimized",
            "monthly_income": Decimal(str(result.monthly_income)),
            "fixed_total": Decimal(str(result.fixed_total)),
            "savings_target": Decimal(str(result.effective_savings)),
            "discretionary_pool": Decimal(str(result.discretionary_pool)),
            "projected_savings": Decimal(str(result.effective_savings)),
            "notes": result.summary,
        },
    )

    cats = {c.slug: c for c in Category.objects.filter(user__isnull=True)}
    plan.category_budgets.all().delete()
    for alloc in result.allocations:
        cat = cats.get(alloc.slug)
        if not cat:
            continue
        CategoryBudget.objects.create(
            plan=plan,
            category=cat,
            planned_amount=Decimal(str(alloc.planned_amount)),
            baseline_amount=Decimal(str(alloc.baseline_amount)),
            rationale=alloc.rationale,
        )
    return plan, result


def get_recurring_for_user(user) -> list[RecurringItem]:
    cutoff = timezone.now() - timedelta(days=180)
    txs = list(_valid_debit_qs(user).filter(tx_datetime__gte=cutoff))
    rows = [
        {
            "merchant_clean": t.merchant_clean,
            "category_slug": t.category.slug if t.category else "other",
            "amount": float(t.amount),
            "tx_datetime": timezone.localtime(t.tx_datetime),
        }
        for t in txs
    ]
    return detect_recurring_payments(rows)


def get_reality_check_for_user(user, ref_date: date | None = None) -> list[dict]:
    ref_date = ref_date or timezone.localdate()
    estimates = {
        e.category.slug: (e.category.name, float(e.estimated_amount))
        for e in CategoryEstimate.objects.filter(user=user).select_related("category")
    }
    trailing = get_trailing_category_averages(user, ref_date=ref_date)
    return compute_reality_check(estimates, trailing)


def get_leakage_for_user(user, year: int, month: int, threshold: float = 100.0) -> dict:
    txs = _valid_debit_qs(user).filter(tx_datetime__year=year, tx_datetime__month=month).exclude(
        category__slug__in=NON_VARIABLE_SLUGS
    )
    rows = [{"merchant_clean": t.merchant_clean, "amount": float(t.amount)} for t in txs]
    return compute_micro_spend_leakage(rows, threshold=threshold)


def get_planned_vs_actual_for_user(user, year: int, month: int) -> list[dict]:
    plan = MonthlyPlan.objects.filter(user=user, year=year, month=month).prefetch_related(
        "category_budgets__category"
    ).first()
    planned_map: dict[str, tuple[str, str, float]] = {}
    if plan:
        for cb in plan.category_budgets.all():
            planned_map[cb.category.slug] = (cb.category.name, cb.category.color, float(cb.planned_amount))
    else:
        for est in CategoryEstimate.objects.filter(user=user).select_related("category"):
            if est.estimated_amount > 0:
                planned_map[est.category.slug] = (
                    est.category.name,
                    est.category.color,
                    float(est.estimated_amount),
                )
    actual_map = get_month_category_spend(user, year, month, variable_only=True)
    return compute_planned_vs_actual(planned_map, actual_map)


def get_yearly_summary_for_user(user, year: int) -> dict:
    profile = get_or_create_profile(user)
    debits: dict[int, float] = defaultdict(float)
    credits: dict[int, float] = defaultdict(float)

    txs = Transaction.objects.filter(
        user=user,
        tx_datetime__year=year,
        is_duplicate=False,
        is_self_transfer=False,
        is_refund=False,
        is_reimbursed=False,
    ).select_related("category")
    for tx in txs:
        slug = tx.category.slug if tx.category else "other"
        if slug == "transfers":
            continue
        m = timezone.localtime(tx.tx_datetime).month
        if tx.direction == "debit":
            debits[m] += float(tx.amount)
        else:
            credits[m] += float(tx.amount)

    return compute_yearly_summary(
        year=year,
        monthly_debits=dict(debits),
        monthly_credits=dict(credits),
        fallback_income=float(profile.monthly_income),
    )


def get_goals_with_eta(user, monthly_savings: float) -> list[dict]:
    goals = SavingsGoal.objects.filter(user=user)
    out = []
    for g in goals:
        rem = float(g.remaining_amount)
        out.append(
            {
                "id": g.id,
                "title": g.title,
                "target_amount": float(g.target_amount),
                "saved_amount": float(g.saved_amount),
                "remaining_amount": rem,
                "progress_pct": g.progress_pct,
                "target_date": g.target_date,
                "eta_months": compute_goal_eta_months(rem, monthly_savings),
            }
        )
    return out
