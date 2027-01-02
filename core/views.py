import calendar
from decimal import Decimal
import json
from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm
from django.db.models import Sum
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from ledger.models import Account, Category, GmailConnection, ImportBatch, MerchantOverride, Transaction
from ledger.reimbursements import find_reimbursement_candidates
from ledger.services import ensure_default_categories
from planner.models import CategoryEstimate, DailyVaultEntry, MonthlyPlan
from planner.services import (
    NON_VARIABLE_SLUGS,
    build_daily_schedule_for_user,
    build_forecast_for_user,
    build_safe_to_spend_for_user,
    get_active_fixed_total,
    get_goals_with_eta,
    get_leakage_for_user,
    get_month_category_spend,
    get_or_create_profile,
    get_recurring_for_user,
    get_vault_total_balance,
)
from .models import AuditEvent, FixedCommitment, SavingsGoal


def register_view(request):
    if request.user.is_authenticated:
        return redirect("dashboard")
    form = UserCreationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        ensure_default_categories()
        get_or_create_profile(user)
        login(request, user)
        messages.success(request, "Account created. Set up your monthly plan to get your daily limit.")
        return redirect("onboarding")
    return render(request, "auth/register.html", {"form": form})


def login_view(request):
    if request.user.is_authenticated:
        return redirect("dashboard")
    form = AuthenticationForm(request, data=request.POST or None)
    if request.method == "POST" and form.is_valid():
        login(request, form.get_user())
        return redirect(request.GET.get("next") or "dashboard")
    return render(request, "auth/login.html", {"form": form})


def logout_view(request):
    logout(request)
    return redirect("login")


@login_required
def dashboard_view(request):
    today = timezone.localdate()
    profile = get_or_create_profile(request.user)
    if not profile.onboarding_completed and profile.monthly_income <= 0:
        return redirect("onboarding")

    ensure_default_categories()
    sts = build_safe_to_spend_for_user(request.user, today=today)
    daily_schedule = build_daily_schedule_for_user(request.user, sts=sts)
    quick_categories = [
        c for c in Category.objects.filter(user__isnull=True) if c.slug not in {"income", "transfers"}
    ]
    forecast = build_forecast_for_user(request.user, today.year, today.month, today=today)
    cat_spend = get_month_category_spend(request.user, today.year, today.month, variable_only=False)
    cats_by_slug = {c.slug: c for c in Category.objects.filter(user__isnull=True)}

    breakdown_labels = []
    breakdown_values = []
    breakdown_colors = []
    for slug, amt in sorted(cat_spend.items(), key=lambda kv: kv[1], reverse=True):
        if amt <= 0:
            continue
        cat = cats_by_slug.get(slug)
        breakdown_labels.append(cat.name if cat else slug.title())
        breakdown_values.append(round(amt, 2))
        breakdown_colors.append(cat.color if cat else "#94a3b8")

    leakage = get_leakage_for_user(request.user, today.year, today.month, threshold=100.0)
    recurring = get_recurring_for_user(request.user)[:4]
    recent_txs = (
        Transaction.objects.filter(user=request.user, is_duplicate=False)
        .select_related("category")[:8]
    )
    anomalies = (
        Transaction.objects.filter(user=request.user, is_duplicate=False, is_anomaly=True)
        .select_related("category")
        .order_by("-anomaly_score", "-tx_datetime")[:4]
    )
    projected_savings = round(sts.monthly_income - forecast.projected_p50, 2)
    goals = get_goals_with_eta(request.user, max(sts.savings_target, 0.0))[:3]
    reimbursement_count = len(find_reimbursement_candidates(request.user))

    forecast_payload = {
        "labels": forecast.labels,
        "actual": forecast.actual_cumulative,
        "p50": forecast.p50_cumulative,
        "p10": forecast.p10_cumulative,
        "p90": forecast.p90_cumulative,
        "budgetLine": round(sts.discretionary_pool, 2),
    }
    breakdown_payload = {
        "labels": breakdown_labels,
        "values": breakdown_values,
        "colors": breakdown_colors,
    }

    return render(
        request,
        "core/dashboard.html",
        {
            "today": today,
            "month_name": calendar.month_name[today.month],
            "profile": profile,
            "sts": sts,
            "daily_schedule": daily_schedule,
            "quick_categories": quick_categories,
            "forecast": forecast,
            "projected_savings": projected_savings,
            "leakage": leakage,
            "recurring": recurring,
            "recent_txs": recent_txs,
            "anomalies": anomalies,
            "goals": goals,
            "reimbursement_count": reimbursement_count,
            "vault_balance": get_vault_total_balance(request.user),
            "forecast_json": json.dumps(forecast_payload),
            "breakdown_json": json.dumps(breakdown_payload),
        },
    )


@login_required
def onboarding_view(request):
    ensure_default_categories()
    profile = get_or_create_profile(request.user)
    variable_categories = [
        c for c in Category.objects.filter(user__isnull=True) if c.slug not in NON_VARIABLE_SLUGS
    ]

    if request.method == "POST":
        action = request.POST.get("action", "save_profile")

        if action == "add_commitment":
            name = (request.POST.get("name") or "").strip()
            raw_amt = request.POST.get("amount", "0")
            try:
                amount = Decimal(raw_amt)
            except Exception:
                amount = Decimal("0")
            if name and amount > 0:
                due_day = min(max(int(request.POST.get("due_day") or 1), 1), 28)
                ctype = request.POST.get("commitment_type") or "bill"
                FixedCommitment.objects.create(
                    user=request.user,
                    name=name,
                    amount=amount,
                    due_day=due_day,
                    commitment_type=ctype,
                )
                messages.success(request, f"Added fixed commitment: {name}.")
            else:
                messages.error(request, "Provide a valid commitment name and positive amount.")
            return redirect("onboarding")

        if action == "delete_commitment":
            cid = request.POST.get("commitment_id")
            FixedCommitment.objects.filter(user=request.user, id=cid).delete()
            messages.info(request, "Removed fixed commitment.")
            return redirect("onboarding")

        # Save core monthly income / savings / preference + category estimates.
        try:
            income = max(Decimal(request.POST.get("monthly_income") or "0"), Decimal("0"))
            savings = max(Decimal(request.POST.get("savings_target") or "0"), Decimal("0"))
            payday = min(max(int(request.POST.get("payday_day") or 1), 1), 28)
            recovery_days = min(max(int(request.POST.get("recovery_days") or 4), 1), 14)
        except Exception:
            messages.error(request, "Please check your numeric inputs.")
            return redirect("onboarding")

        profile.monthly_income = income
        profile.savings_target = savings
        profile.payday_day = payday
        profile.recovery_days = recovery_days
        profile.rollover_preference = (
            "vault" if request.POST.get("rollover_preference") == "vault" else "rollover"
        )
        profile.onboarding_completed = True
        profile.save()

        for cat in variable_categories:
            raw_est = request.POST.get(f"est_{cat.slug}", "").strip()
            raw_floor = request.POST.get(f"floor_{cat.slug}", "").strip()
            if raw_est == "" and raw_floor == "":
                continue
            try:
                est_val = max(Decimal(raw_est or "0"), Decimal("0"))
                floor_val = max(Decimal(raw_floor or "0"), Decimal("0"))
            except Exception:
                continue
            CategoryEstimate.objects.update_or_create(
                user=request.user,
                category=cat,
                defaults={"estimated_amount": est_val, "min_essential_floor": floor_val},
            )

        messages.success(request, "Monthly setup saved. Your daily limit and optimizer are updated.")
        return redirect("monthly_plan")

    commitments = FixedCommitment.objects.filter(user=request.user)
    existing_estimates = {
        e.category_id: e for e in CategoryEstimate.objects.filter(user=request.user)
    }
    estimate_rows = [
        {
            "category": cat,
            "estimated": existing_estimates[cat.id].estimated_amount if cat.id in existing_estimates else "",
            "floor": existing_estimates[cat.id].min_essential_floor if cat.id in existing_estimates else "",
        }
        for cat in variable_categories
    ]
    fixed_total = get_active_fixed_total(request.user)
    estimated_variable_total = float(
        CategoryEstimate.objects.filter(user=request.user).aggregate(s=Sum("estimated_amount"))["s"] or 0
    )

    return render(
        request,
        "core/onboarding.html",
        {
            "profile": profile,
            "commitments": commitments,
            "fixed_total": fixed_total,
            "estimate_rows": estimate_rows,
            "estimated_variable_total": estimated_variable_total,
            "commitment_types": FixedCommitment.TYPE_CHOICES,
        },
    )


@login_required
def goals_view(request):
    profile = get_or_create_profile(request.user)
    if request.method == "POST":
        action = request.POST.get("action", "create")
        if action == "create":
            title = (request.POST.get("title") or "").strip()
            try:
                target = Decimal(request.POST.get("target_amount") or "0")
                saved = Decimal(request.POST.get("saved_amount") or "0")
            except Exception:
                target, saved = Decimal("0"), Decimal("0")
            target_date = request.POST.get("target_date") or None
            if title and target > 0:
                SavingsGoal.objects.create(
                    user=request.user,
                    title=title,
                    target_amount=target,
                    saved_amount=max(saved, Decimal("0")),
                    target_date=target_date,
                )
                messages.success(request, f"Created savings goal: {title}.")
        elif action == "contribute":
            goal = get_object_or_404(SavingsGoal, id=request.POST.get("goal_id"), user=request.user)
            try:
                add_amt = Decimal(request.POST.get("amount") or "0")
            except Exception:
                add_amt = Decimal("0")
            if add_amt > 0:
                goal.saved_amount += add_amt
                goal.save(update_fields=["saved_amount"])
                messages.success(request, f"Added ₹{add_amt:,.0f} toward {goal.title}.")
        elif action == "delete":
            SavingsGoal.objects.filter(user=request.user, id=request.POST.get("goal_id")).delete()
            messages.info(request, "Deleted savings goal.")
        return redirect("goals")

    goals = get_goals_with_eta(request.user, float(profile.savings_target))
    return render(
        request,
        "core/goals.html",
        {
            "goals": goals,
            "monthly_savings_target": float(profile.savings_target),
            "vault_balance": get_vault_total_balance(request.user),
        },
    )


@login_required
def privacy_view(request):
    if request.method == "POST":
        action = request.POST.get("action", "")
        confirm = (request.POST.get("confirm_text") or "").strip().upper()
        if action == "wipe_ledger":
            if confirm != "WIPE":
                messages.error(request, "Type WIPE in the confirmation box to clear financial data.")
                return redirect("privacy")
            tx_count = Transaction.objects.filter(user=request.user).count()
            Transaction.objects.filter(user=request.user).delete()
            ImportBatch.objects.filter(user=request.user).delete()
            MerchantOverride.objects.filter(user=request.user).delete()
            MonthlyPlan.objects.filter(user=request.user).delete()
            DailyVaultEntry.objects.filter(user=request.user).delete()
            AuditEvent.objects.create(
                user=request.user,
                action="data_wiped",
                detail=f"Cleared {tx_count} transactions, plans, overrides, and vault entries",
            )
            messages.success(request, f"Cleared {tx_count} transactions and derived planning data.")
            return redirect("privacy")

        if action == "delete_account":
            if confirm != "DELETE":
                messages.error(request, "Type DELETE in the confirmation box to delete your account.")
                return redirect("privacy")
            user = request.user
            logout(request)
            user.delete()
            messages.info(request, "Your account and all stored data have been permanently deleted.")
            return redirect("login")

    counts = {
        "transactions": Transaction.objects.filter(user=request.user).count(),
        "imports": ImportBatch.objects.filter(user=request.user).count(),
        "accounts": Account.objects.filter(user=request.user).count(),
        "overrides": MerchantOverride.objects.filter(user=request.user).count(),
        "plans": MonthlyPlan.objects.filter(user=request.user).count(),
        "gmail_connected": GmailConnection.objects.filter(user=request.user).exists(),
    }
    audit_events = AuditEvent.objects.filter(user=request.user)[:25]
    return render(
        request,
        "core/privacy.html",
        {"counts": counts, "audit_events": audit_events},
    )


@login_required
def export_my_data_view(request):
    profile = get_or_create_profile(request.user)
    payload = {
        "exported_at": timezone.now().isoformat(),
        "username": request.user.username,
        "profile": {
            "monthly_income": float(profile.monthly_income),
            "savings_target": float(profile.savings_target),
            "payday_day": profile.payday_day,
            "recovery_days": profile.recovery_days,
            "rollover_preference": profile.rollover_preference,
        },
        "fixed_commitments": [
            {
                "name": c.name,
                "amount": float(c.amount),
                "due_day": c.due_day,
                "type": c.commitment_type,
                "is_active": c.is_active,
            }
            for c in FixedCommitment.objects.filter(user=request.user)
        ],
        "goals": [
            {
                "title": g.title,
                "target_amount": float(g.target_amount),
                "saved_amount": float(g.saved_amount),
                "target_date": g.target_date.isoformat() if g.target_date else None,
            }
            for g in SavingsGoal.objects.filter(user=request.user)
        ],
        # Masked identifiers only — never export raw encrypted tokens or secrets.
        "accounts": [
            {
                "label": a.label,
                "account_type": a.account_type,
                "vpa_masked": a.vpa_masked,
                "last4_masked": a.last4_masked,
            }
            for a in Account.objects.filter(user=request.user)
        ],
        "transactions": [
            {
                "datetime": timezone.localtime(t.tx_datetime).isoformat(),
                "direction": t.direction,
                "amount": float(t.amount),
                "merchant": t.merchant_clean,
                "category": t.category.slug if t.category else "other",
                "vpa_masked": t.vpa_masked,
                "utr": t.utr,
                "source": t.source,
                "is_duplicate": t.is_duplicate,
                "is_self_transfer": t.is_self_transfer,
                "is_refund": t.is_refund,
                "is_anomaly": t.is_anomaly,
                "categorized_by": t.categorized_by,
                "ml_confidence": t.ml_confidence,
            }
            for t in Transaction.objects.filter(user=request.user).select_related("category")
        ],
    }
    AuditEvent.objects.create(
        user=request.user,
        action="data_exported",
        detail=f"Downloaded portable JSON archive ({len(payload['transactions'])} transactions)",
    )
    resp = JsonResponse(payload, json_dumps_params={"indent": 2})
    resp["Content-Disposition"] = 'attachment; filename="paysense_data_export.json"'
    return resp
