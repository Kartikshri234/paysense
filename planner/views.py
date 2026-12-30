import calendar
import json
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.utils import timezone

from ml.evaluate import METRICS_PATH
from .models import ModelRun, MonthlyPlan
from .query_engine import EXAMPLE_QUERIES, run_ledger_query
from .retrain import run_retrain_with_guard
from .services import (
    get_goals_with_eta,
    get_leakage_for_user,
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
    recurring = get_recurring_for_user(request.user)
    recurring_total = sum(r.monthly_cost for r in recurring)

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
        },
    )


@login_required
def ml_metrics_view(request):
    if request.method == "POST":
        run = run_retrain_with_guard()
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
    return render(request, "planner/ml_metrics.html", {"metrics": metrics, "runs": runs})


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
