from datetime import date, datetime
from decimal import Decimal
import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from core.models import FinancialProfile
from ledger.models import Account, Category, MerchantOverride, Transaction
from ledger.parsers import parse_csv_bytes, parse_eml_bytes
from ledger.security import decrypt_value
from ledger.services import ensure_default_categories
from planner.models import ModelRun
from planner.query_engine import run_ledger_query
from planner.retrain import run_retrain_with_guard
from planner.safe_to_spend import build_daily_schedule, compute_safe_to_spend


def test_parse_eml_plain_and_html():
    plain_eml = (
        b"From: alerts@hdfcbank.net\r\n"
        b"Subject: UPI Alert\r\n"
        b"Date: Fri, 18 Dec 2026 14:20:00 +0530\r\n"
        b"Content-Type: text/plain; charset=utf-8\r\n\r\n"
        b"Dear Customer, Rs. 320.00 debited from A/c XX4821 to SWIGGY (swiggy@icici) Ref 635299112233."
    )
    rows = parse_eml_bytes(plain_eml)
    assert len(rows) == 1
    assert rows[0].amount == Decimal("320.00")
    assert rows[0].utr == "635299112233"

    html_eml = (
        b"Subject: Debit Notification\r\n"
        b"Content-Type: text/html; charset=utf-8\r\n\r\n"
        b"<html><body><p>INR <b>149.00</b> paid to APOLLO PHARMACY on 18-12-26. UTR: 635288776655</p></body></html>"
    )
    rows_html = parse_eml_bytes(html_eml)
    assert len(rows_html) == 1
    assert rows_html[0].amount == Decimal("149.00")


def test_daily_schedule_covers_month():
    today = date(2026, 12, 15)
    sts = compute_safe_to_spend(
        today=today,
        monthly_income=30000,
        fixed_total=9000,
        savings_target=6000,
        spent_before_today=7500,
        spent_today=200,
        weekend_weight=1.35,
    )
    daily = {date(2026, 12, 5): 1200.0, date(2026, 12, 10): 150.0, today: 200.0}
    sched = build_daily_schedule(sts, daily)
    assert len(sched) == 31
    assert sched[4]["state"] == "past_over"
    assert sched[9]["state"] == "past_ok"
    assert sched[14]["state"] == "today"
    assert sched[20]["state"] == "upcoming"


@pytest.mark.django_db
def test_accounts_encryption_and_sample_csv(client):
    user = get_user_model().objects.create_user(username="bob", password="strongpassword123")
    client.force_login(user)

    res = client.post(
        reverse("accounts"),
        {"action": "create", "label": "HDFC Main", "account_type": "upi", "vpa": "bobsharma@ybl", "last4": "4821"},
    )
    assert res.status_code == 302
    acct = Account.objects.get(user=user)
    assert acct.vpa_masked != "bobsharma@ybl"
    assert "@ybl" in acct.vpa_masked
    assert decrypt_value(acct.vpa_encrypted) == "bobsharma@ybl"
    assert acct.last4_masked == "XX4821"

    csv_res = client.get(reverse("sample_csv"))
    assert csv_res.status_code == 200
    parsed = parse_csv_bytes(csv_res.content)
    assert len(parsed) == 5


@pytest.mark.django_db
def test_nl_ledger_query_engine_and_routes(client):
    cats = ensure_default_categories()
    user = get_user_model().objects.create_user(username="cara", password="strongpassword123")
    FinancialProfile.objects.create(
        user=user, monthly_income=Decimal("30000"), savings_target=Decimal("6000"), onboarding_completed=True
    )
    tz = timezone.get_current_timezone()
    # Saturday Dec 19, 2026 & Monday Dec 21, 2026
    Transaction.objects.create(
        user=user, category=cats["food"], direction="debit", amount=Decimal("450"),
        tx_datetime=timezone.make_aware(datetime(2026, 12, 19, 20, 0), tz),
        merchant_raw="Zomato", merchant_clean="Zomato Online", dedup_hash="h1",
    )
    Transaction.objects.create(
        user=user, category=cats["food"], direction="debit", amount=Decimal("50"),
        tx_datetime=timezone.make_aware(datetime(2026, 12, 21, 16, 0), tz),
        merchant_raw="Chai", merchant_clean="Sharma Chai", dedup_hash="h2",
    )
    Transaction.objects.create(
        user=user, category=cats["income"], direction="credit", amount=Decimal("30000"),
        tx_datetime=timezone.make_aware(datetime(2026, 12, 1, 10, 0), tz),
        merchant_raw="Salary", merchant_clean="Payroll", dedup_hash="h3",
    )

    today = date(2026, 12, 30)
    r_we = run_ledger_query(user, "How much did I spend on food on weekends this month?", today=today)
    assert "450" in r_we.headline

    r_micro = run_ledger_query(user, "Small payments under 100 this month", today=today)
    assert "50" in r_micro.headline

    r_top = run_ledger_query(user, "Top 5 merchants this month", today=today)
    assert r_top.headline == "Zomato Online"

    r_save = run_ledger_query(user, "How much did I save this month?", today=today)
    assert "29,500" in r_save.headline

    client.force_login(user)
    assert client.get(reverse("ask_ledger") + "?q=food+in+December+2026").status_code == 200
    assert client.get(reverse("accounts")).status_code == 200
    api_ask = client.post(
        reverse("api_ask_ledger"), data={"question": "top merchants in December 2026"}, content_type="application/json"
    )
    assert api_ask.status_code == 200
    assert api_ask.json()["headline"] == "Zomato Online"


@pytest.mark.django_db
def test_retrain_with_guard_records_model_run(tmp_path):
    cats = ensure_default_categories()
    user = get_user_model().objects.create_user(username="dev", password="strongpassword123")
    MerchantOverride.objects.create(
        user=user, normalized_merchant="campus canteen snacks", category=cats["food"], hit_count=2
    )
    run = run_retrain_with_guard(
        samples_per_category=60,
        seed=42,
        metrics_path=tmp_path / "eval_metrics.json",
        model_path=tmp_path / "model.joblib",
    )
    assert ModelRun.objects.filter(id=run.id).exists()
    assert run.override_count == 1
    assert 0.0 <= run.val_hybrid_f1 <= 1.0
