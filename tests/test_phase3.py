from decimal import Decimal
from datetime import datetime
import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from core.models import AuditEvent, FinancialProfile, FixedCommitment
from core.templatetags.currency import inr, inr_signed
from ledger.models import Transaction
from ledger.services import ensure_default_categories


def test_indian_currency_filters():
    assert inr(192000) == "₹1,92,000"
    assert inr(1250000) == "₹12,50,000"
    assert inr(-3550) == "-₹3,550"
    assert inr(249.5, 2) == "₹249.50"
    assert inr_signed(2015) == "+₹2,015"
    assert inr_signed(-450) == "-₹450"
    assert inr_signed(0) == "₹0"


@pytest.mark.django_db
def test_lock_recurring_and_report_json_export(client):
    cats = ensure_default_categories()
    user = get_user_model().objects.create_user(username="maya", password="strongpassword123")
    FinancialProfile.objects.create(
        user=user, monthly_income=Decimal("30000"), savings_target=Decimal("6000"), onboarding_completed=True
    )
    tz = timezone.get_current_timezone()
    Transaction.objects.create(
        user=user,
        category=cats["subscriptions"],
        direction="debit",
        amount=Decimal("199"),
        tx_datetime=timezone.make_aware(datetime(2026, 12, 15, 9, 0), tz),
        merchant_raw="Netflix",
        merchant_clean="Netflix India",
        dedup_hash="nf1",
    )
    client.force_login(user)

    # Locking twice should only create one commitment.
    for _ in range(2):
        res = client.post(
            reverse("lock_recurring"),
            {
                "name": "Netflix India",
                "amount": "199.00",
                "due_day": "15",
                "category_slug": "subscriptions",
                "year": "2026",
                "month": "12",
            },
        )
        assert res.status_code == 302
    assert FixedCommitment.objects.filter(user=user, name="Netflix India").count() == 1
    assert AuditEvent.objects.filter(user=user, action="recurring_locked").count() == 1

    rep = client.get(reverse("reports") + "?year=2026&month=12")
    assert rep.status_code == 200
    assert b"month-close review" in rep.content

    exp = client.get(reverse("reports_export_json") + "?year=2026&month=12")
    assert exp.status_code == 200
    body = exp.json()
    assert body["month_close"]["month_expenses"] == 199.0
    assert AuditEvent.objects.filter(user=user, action="report_exported").count() == 1


@pytest.mark.django_db
def test_privacy_export_wipe_and_ml_metrics_charts(client):
    cats = ensure_default_categories()
    user = get_user_model().objects.create_user(username="nina", password="strongpassword123")
    FinancialProfile.objects.create(
        user=user, monthly_income=Decimal("25000"), savings_target=Decimal("5000"), onboarding_completed=True
    )
    tz = timezone.get_current_timezone()
    Transaction.objects.create(
        user=user,
        category=cats["food"],
        direction="debit",
        amount=Decimal("250"),
        tx_datetime=timezone.make_aware(datetime(2026, 12, 10, 13, 0), tz),
        merchant_raw="Swiggy",
        merchant_clean="Swiggy",
        categorized_by="ml",
        ml_confidence=0.91,
        dedup_hash="sw1",
    )
    client.force_login(user)

    metrics_res = client.get(reverse("ml_metrics"))
    assert metrics_res.status_code == 200
    assert b"benchmarkChart" in metrics_res.content
    assert b"confidenceChart" in metrics_res.content

    export_res = client.get(reverse("privacy_export"))
    assert export_res.status_code == 200
    data = export_res.json()
    assert data["username"] == "nina"
    assert len(data["transactions"]) == 1

    # Wrong confirmation text leaves data untouched.
    client.post(reverse("privacy"), {"action": "wipe_ledger", "confirm_text": "no"})
    assert Transaction.objects.filter(user=user).count() == 1

    # Correct confirmation clears ledger transactions and logs AuditEvent.
    client.post(reverse("privacy"), {"action": "wipe_ledger", "confirm_text": "WIPE"})
    assert Transaction.objects.filter(user=user).count() == 0
    assert AuditEvent.objects.filter(user=user, action="data_wiped").count() == 1
