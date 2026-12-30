from dataclasses import asdict
from decimal import Decimal
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from core.models import SavingsGoal
from ledger.parsers import parse_sms_batch
from .analytics import compute_goal_eta_months
from .models import DailyVaultEntry
from .query_engine import run_ledger_query
from .services import (
    build_forecast_for_user,
    build_safe_to_spend_for_user,
    preview_optimized_plan,
)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def safe_to_spend_api(request):
    res = build_safe_to_spend_for_user(request.user)
    data = asdict(res)
    data["today"] = res.today.isoformat()
    return Response(data)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def optimize_preview_api(request):
    raw_savings = request.data.get("savings_target")
    try:
        savings_target = float(raw_savings) if raw_savings is not None else None
    except (TypeError, ValueError):
        return Response({"error": "Invalid savings_target."}, status=status.HTTP_400_BAD_REQUEST)

    result = preview_optimized_plan(request.user, savings_target=savings_target)
    goals_eta = []
    for g in SavingsGoal.objects.filter(user=request.user):
        eta = compute_goal_eta_months(float(g.remaining_amount), result.effective_savings)
        goals_eta.append({"id": g.id, "title": g.title, "eta_months": eta})

    remaining_days = build_safe_to_spend_for_user(request.user).days_in_month
    daily_estimate = round(result.discretionary_pool / max(remaining_days, 1), 2)

    return Response(
        {
            "monthly_income": result.monthly_income,
            "fixed_total": result.fixed_total,
            "requested_savings": result.requested_savings,
            "effective_savings": result.effective_savings,
            "discretionary_pool": result.discretionary_pool,
            "daily_estimate": daily_estimate,
            "achievable_max_savings": result.achievable_max_savings,
            "baseline_50_30_20_savings": result.baseline_50_30_20_savings,
            "feasible": result.feasible,
            "summary": result.summary,
            "allocations": [asdict(a) for a in result.allocations],
            "goals_eta": goals_eta,
        }
    )


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def forecast_api(request):
    today = timezone.localdate()
    year = int(request.query_params.get("year", today.year))
    month = int(request.query_params.get("month", today.month))
    forecast = build_forecast_for_user(request.user, year=year, month=month, today=today)
    return Response(asdict(forecast))


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def lock_vault_api(request):
    sts = build_safe_to_spend_for_user(request.user)
    raw_amt = request.data.get("amount", sts.suggested_vault_lock)
    try:
        amount = Decimal(str(raw_amt)).quantize(Decimal("0.01"))
    except Exception:
        return Response({"error": "Invalid amount."}, status=status.HTTP_400_BAD_REQUEST)
    if amount <= 0:
        return Response({"error": "Nothing left to lock into vault today."}, status=status.HTTP_400_BAD_REQUEST)

    entry = DailyVaultEntry.objects.create(
        user=request.user,
        date=sts.today,
        amount=amount,
        entry_type="lock",
        note="Locked from daily Safe-to-Spend surplus",
    )
    return Response(
        {"id": entry.id, "amount": float(entry.amount), "date": entry.date.isoformat()},
        status=status.HTTP_201_CREATED,
    )


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def sms_preview_api(request):
    raw_text = request.data.get("raw_text", "")
    parsed = parse_sms_batch(raw_text)
    rows = [
        {
            "direction": p.direction,
            "amount": float(p.amount),
            "date": p.tx_datetime.strftime("%Y-%m-%d %H:%M"),
            "merchant_clean": p.merchant_clean,
            "vpa": p.vpa,
            "utr": p.utr,
            "is_refund_hint": p.is_refund_hint,
        }
        for p in parsed
    ]
    return Response({"count": len(rows), "transactions": rows})


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def ask_ledger_api(request):
    question = (request.data.get("question") or "").strip()
    res = run_ledger_query(request.user, question)
    return Response(asdict(res))
