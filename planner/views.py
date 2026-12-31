import calendar
from decimal import Decimal
import json
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone

from core.models import AuditEvent, FixedCommitment
from ledger.models import Transaction
from ml.evaluate import METRICS_PATH
from .models import ModelRun, MonthlyPlan
from .query_engine import EXAMPLE_QUERIES, run_ledger_query
from .retrain import run_retrain_with_guard
from .services import (
    get_goals_with_eta,
    get_leakage_for_user,
    get_month_category_spend,
    get_or_create_profile,
    get_planned_vs_actual_for_user,
    get_reality_check_for_user,
    get_recurring_for_user,
    get_vault_total_balance,
    get_yearly_summary_for_user,
    preview_optimized_plan,
    save_monthly_plan,
)


@login_required
def monthly_plan_view(request):
    today = timezone.localdate()
    profile = get_or_create_profile(request.user)

    if request.method == "POST":
        raw_target = request.POST.get("savings_target", profile.savings_target)
        try:
            target = max(float(raw_target), 0.0)
        except ValueError:
            target = float(profile.savings_target)
        plan, result = save_monthly_plan(request.user, today.year, today.month, target)
        messages.success(
            request,
            f"Saved {calendar.month_name[today.month]} plan with ₹{result.effective_savings:,.0f} monthly savings target.",
        )
        return redirect("monthly_plan")

    preview = preview_optimized_plan(request.user, ref_date=today)
    active_plan = MonthlyPlan.objects.filter(
        user=request.user, year=today.year, month=today.month
    ).first()
    goals = get_goals_with_eta(request.user, preview.effective_savings)
    slider_max = int(
        max(
            preview.achievable_max_savings * 1.25,
            preview.monthly_income * 0.6,
            preview.effective_savings,
            5000,
        )
    )

    return render(
        request,
        "planner/monthly_plan.html",
        {
            "today": today,
            "month_label": f"{calendar.month_name[today.month]} {today.year}",
            "profile": profile,
            "preview": preview,
            "active_plan": active_plan,
            "goals": goals,
            "slider_max": slider_max,
            "vault_balance": get_vault_total_balance(request.user),
        },
    )


def _build_month_close(user, year: int, month: int, yearly: dict, pva: list[dict], leakage: dict) -> dict:
    profile = get_or_create_profile(user)
    plan = MonthlyPlan.objects.filter(user=user, year=year, month=month).first()
    target_savings = float(plan.savings_target) if plan else float(profile.savings_target)
    month_income = yearly["income"][month - 1]
    month_expenses = yearly["expenses"][month - 1]
    actual_savings = round(month_income - month_expenses, 2)
    shortfall = round(max(target_savings - actual_savings, 0.0), 2)
    met_target = actual_savings >= target_savings and (month_income > 0 or month_expenses > 0)

    over_cats = [r for r in pva if r["over"]]
    over_cats.sort(key=lambda r: r["actual"] - r["planned"], reverse=True)
    if over_cats:
        top_over = over_cats[0]
        over_amt = round(top_over["actual"] - top_over["planned"])
        headline = (
            f"Largest overspend: {top_over['name']} (+₹{over_amt:,}). "
            f"Small UPI payments (≤ ₹{int(leakage['threshold'])}) totaled ₹{round(leakage['total']):,}."
        )
    elif month_expenses == 0:
        headline = "No variable transactions recorded for this month yet."
    else:
        headline = (
            f"All tracked categories stayed inside budget. "
            f"Small UPI payments (≤ ₹{int(leakage['threshold'])}) totaled ₹{round(leakage['total']):,}."
        )
    return {
        "month_income": round(month_income, 2),
        "month_expenses": round(month_expenses, 2),
        "actual_savings": actual_savings,
        "target_savings": round(target_savings, 2),
        "shortfall": shortfall,
        "met_target": met_target,
        "headline": headline,
    }


@login_required
def reports_view(request):
    today = timezone.localdate()
    try:
        year = int(request.GET.get("year", today.year))
        month = int(request.GET.get("month", today.month))
        month = min(max(month, 1), 12)
    except ValueError:
        year, month = today.year, today.month

    planned_vs_actual = get_planned_vs_actual_for_user(request.user, year, month)
    reality_check = get_reality_check_for_user(request.user, ref_date=today)
    leakage = get_leakage_for_user(request.user, year, month, threshold=100.0)
    yearly = get_yearly_summary_for_user(request.user, year)
    raw_recurring = get_recurring_for_user(request.user)
    locked_names = {
        n.strip().lower()
        for n in FixedCommitment.objects.filter(user=request.user).values_list("name", flat=True)
    }
    recurring = []
    for r in raw_recurring:
        recurring.append(
            {
                "merchant_clean": r.merchant_clean,
                "category_slug": r.category_slug,
                "cadence": r.cadence,
                "typical_amount": r.typical_amount,
                "monthly_cost": r.monthly_cost,
                "last_paid": r.last_paid,
                "next_expected": r.next_expected,
                "locked": r.merchant_clean.strip().lower() in locked_names,
            }
        )
    recurring_total = sum(r["monthly_cost"] for r in recurring)
    month_close = _build_month_close(request.user, year, month, yearly, planned_vs_actual, leakage)

    month_choices = [(i, calendar.month_name[i]) for i in range(1, 13)]

    return render(
        request,
        "planner/reports.html",
        {
            "year": year,
            "month": month,
            "month_name": calendar.month_name[month],
            "month_choices": month_choices,
            "planned_vs_actual": planned_vs_actual,
            "reality_check": reality_check,
            "leakage": leakage,
            "yearly": yearly,
            "yearly_json": json.dumps(yearly),
            "pva_json": json.dumps(planned_vs_actual),
            "recurring": recurring,
            "recurring_total": round(recurring_total, 2),
            "month_close": month_close,
        },
    )


@login_required
def lock_recurring_view(request):
    if request.method == "POST":
        name = (request.POST.get("name") or "").strip()
        year = request.POST.get("year") or timezone.localdate().year
        month = request.POST.get("month") or timezone.localdate().month
        category_slug = (request.POST.get("category_slug") or "").strip()
        try:
            amount = Decimal(str(request.POST.get("amount") or "0")).quantize(Decimal("0.01"))
            due_day = min(max(int(request.POST.get("due_day") or 1), 1), 28)
        except Exception:
            messages.error(request, "Invalid recurring payment details.")
            return redirect(f"{reverse('reports')}?year={year}&month={month}")

        if name and amount > 0:
            exists = FixedCommitment.objects.filter(user=request.user, name__iexact=name).exists()
            if exists:
                messages.info(request, f"'{name}' is already locked as a fixed commitment.")
            else:
                ctype_map = {
                    "rent": "rent",
                    "investments": "sip",
                    "bills": "bill",
                    "subscriptions": "subscription",
                }
                FixedCommitment.objects.create(
                    user=request.user,
                    name=name[:100],
                    amount=amount,
                    due_day=due_day,
                    commitment_type=ctype_map.get(category_slug, "subscription"),
                )
                AuditEvent.objects.create(
                    user=request.user,
                    action="recurring_locked",
                    detail=f"Locked recurring bill '{name}' (₹{amount:.0f}/mo)",
                )
                messages.success(request, f"Locked '{name}' (₹{amount:,.0f}/mo) as a fixed commitment.")
        return redirect(f"{reverse('reports')}?year={year}&month={month}")
    return redirect("reports")


@login_required
def reports_export_json_view(request):
    today = timezone.localdate()
    try:
        year = int(request.GET.get("year", today.year))
        month = min(max(int(request.GET.get("month", today.month)), 1), 12)
    except ValueError:
        year, month = today.year, today.month

    planned_vs_actual = get_planned_vs_actual_for_user(request.user, year, month)
    reality_check = get_reality_check_for_user(request.user, ref_date=today)
    leakage = get_leakage_for_user(request.user, year, month, threshold=100.0)
    yearly = get_yearly_summary_for_user(request.user, year)
    month_close = _build_month_close(request.user, year, month, yearly, planned_vs_actual, leakage)
    payload = {
        "generated_at": timezone.now().isoformat(),
        "year": year,
        "month": month,
        "month_name": calendar.month_name[month],
        "month_close": month_close,
        "planned_vs_actual": planned_vs_actual,
        "reality_check": reality_check,
        "micro_spend_leakage": leakage,
        "yearly_summary": yearly,
        "category_spend": get_month_category_spend(request.user, year, month),
    }
    AuditEvent.objects.create(
        user=request.user,
        action="report_exported",
        detail=f"Exported JSON report for {year}-{month:02d}",
    )
    resp = JsonResponse(payload, json_dumps_params={"indent": 2})
    resp["Content-Disposition"] = f'attachment; filename="paysense_report_{year}_{month:02d}.json"'
    return resp


@login_required
def ml_metrics_view(request):
    if request.method == "POST":
        run = run_retrain_with_guard()
        AuditEvent.objects.create(
            user=request.user,
            action="model_retrain",
            detail=f"{run.version} ({'promoted' if run.promoted else 'blocked'}) val={run.val_hybrid_f1:.3f}",
        )
        if run.promoted:
            messages.success(request, f"Model {run.version} promoted — {run.notes}")
        else:
            messages.warning(request, f"Model {run.version} kept out of production — {run.notes}")
        return redirect("ml_metrics")

    metrics = None
    if METRICS_PATH.exists():
        try:
            metrics = json.loads(METRICS_PATH.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            metrics = None
    runs = ModelRun.objects.all()[:10]

    # Breakdown of how the user's real ledger transactions were categorized and their confidence distribution.
    tx_qs = Transaction.objects.filter(user=request.user, is_duplicate=False)
    method_counts = {"ml": 0, "rule": 0, "override": 0, "manual": 0}
    conf_buckets = {"< 0.42 (rule fallback)": 0, "0.42 – 0.70": 0, "0.70 – 0.90": 0, "≥ 0.90": 0}
    for method, conf in tx_qs.values_list("categorized_by", "ml_confidence"):
        method_counts[method] = method_counts.get(method, 0) + 1
        if method == "ml" and conf is not None:
            if conf < 0.42:
                conf_buckets["< 0.42 (rule fallback)"] += 1
            elif conf < 0.70:
                conf_buckets["0.42 – 0.70"] += 1
            elif conf < 0.90:
                conf_buckets["0.70 – 0.90"] += 1
            else:
                conf_buckets["≥ 0.90"] += 1
        elif method == "rule":
            conf_buckets["< 0.42 (rule fallback)"] += 1

    chart_payload = {
        "benchmark": {
            "labels": ["Validation (noisy)", "Unseen merchants"],
            "rules": [
                metrics["validation_split"]["baseline_macro_f1"] if metrics else 0,
                metrics["unseen_merchant_split"]["baseline_macro_f1"] if metrics else 0,
            ],
            "ml": [
                metrics["validation_split"]["ml_macro_f1"] if metrics else 0,
                metrics["unseen_merchant_split"]["ml_macro_f1"] if metrics else 0,
            ],
            "hybrid": [
                metrics["validation_split"]["hybrid_macro_f1"] if metrics else 0,
                metrics["unseen_merchant_split"]["hybrid_macro_f1"] if metrics else 0,
            ],
        },
        "confidence": {
            "labels": list(conf_buckets.keys()),
            "values": list(conf_buckets.values()),
        },
    }

    return render(
        request,
        "planner/ml_metrics.html",
        {
            "metrics": metrics,
            "runs": runs,
            "method_counts": method_counts,
            "total_tx": sum(method_counts.values()),
            "ml_chart_json": json.dumps(chart_payload),
        },
    )


@login_required
def ask_ledger_view(request):
    question = (request.GET.get("q") or "").strip()
    result = run_ledger_query(request.user, question) if question else None
    return render(
        request,
        "planner/ask.html",
        {
            "question": question,
            "result": result,
            "examples": EXAMPLE_QUERIES,
        },
    )
