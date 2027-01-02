from datetime import datetime
from decimal import Decimal
import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from core.models import AuditEvent, FinancialProfile
from ledger.models import Transaction
from ledger.parsers.pdf_parser import _parse_bank_balance_delta_text
from ledger.reimbursements import (
    find_reimbursement_candidates,
    pair_reimbursement,
    unpair_reimbursement,
)
from ledger.services import ensure_default_categories
from planner.query_engine import run_ledger_query
from planner.services import build_safe_to_spend_for_user, get_yearly_summary_for_user


@pytest.mark.django_db
def test_reimbursement_pairing_and_budget_exclusion(client):
    cats = ensure_default_categories()
    user = get_user_model().objects.create_user(username="rhea", password="strongpassword123")
    FinancialProfile.objects.create(
        user=user, monthly_income=Decimal("20000"), savings_target=Decimal("2000"), onboarding_completed=True
    )
    tz = timezone.get_current_timezone()

    # Paid university exam fee for a friend, reimbursed 2 days later by a different party.
    dr = Transaction.objects.create(
        user=user, category=cats["education"], direction="debit", amount=Decimal("1850.00"),
        tx_datetime=timezone.make_aware(datetime(2026, 12, 14, 11, 0), tz),
        merchant_raw="Exam Fee", merchant_clean="State University", utr="100000000001", dedup_hash="r1",
    )
    cr = Transaction.objects.create(
        user=user, category=cats["other"], direction="credit", amount=Decimal("1850.00"),
        tx_datetime=timezone.make_aware(datetime(2026, 12, 16, 12, 0), tz),
        merchant_raw="Friend Transfer", merchant_clean="Friend A", utr="100000000002", dedup_hash="r2",
    )
    # Normal personal food spend & salary credit (salary must never be suggested as reimbursement).
    Transaction.objects.create(
        user=user, category=cats["food"], direction="debit", amount=Decimal("500.00"),
        tx_datetime=timezone.make_aware(datetime(2026, 12, 10, 13, 0), tz),
        merchant_raw="Lunch", merchant_clean="Cafe One", utr="100000000003", dedup_hash="r3",
    )
    Transaction.objects.create(
        user=user, category=cats["income"], direction="credit", amount=Decimal("500.00"),
        tx_datetime=timezone.make_aware(datetime(2026, 12, 10, 14, 0), tz),
        merchant_raw="NEFT CR SALARY", merchant_clean="Company Salary", utr="100000000004", dedup_hash="r4",
    )
    # Tiny verification ping should be ignored.
    Transaction.objects.create(
        user=user, category=cats["other"], direction="debit", amount=Decimal("1.00"),
        tx_datetime=timezone.make_aware(datetime(2026, 12, 12, 10, 0), tz),
        merchant_raw="Test", merchant_clean="Test", utr="100000000005", dedup_hash="r5",
    )
    Transaction.objects.create(
        user=user, category=cats["other"], direction="credit", amount=Decimal("1.00"),
        tx_datetime=timezone.make_aware(datetime(2026, 12, 12, 11, 0), tz),
        merchant_raw="Test", merchant_clean="Test", utr="100000000006", dedup_hash="r6",
    )

    candidates = find_reimbursement_candidates(user)
    assert len(candidates) == 1
    assert candidates[0].debit.id == dr.id
    assert candidates[0].credit.id == cr.id
    assert candidates[0].day_diff == 2

    # Confirm via web endpoint.
    client.force_login(user)
    res = client.post(reverse("pair_reimbursement"), {"debit_id": dr.id, "credit_id": cr.id})
    assert res.status_code == 302
    assert AuditEvent.objects.filter(user=user, action="reimbursement_paired").count() == 1

    dr.refresh_from_db()
    cr.refresh_from_db()
    assert dr.is_reimbursed is True
    assert cr.is_reimbursed is True
    assert dr.counts_as_spend is False

    # Reports, Ask Ledger, and Safe-to-Spend should exclude the reimbursed ₹1,850 pair
    # (leaving ₹500 food + ₹1 test ping = ₹501).
    yearly = get_yearly_summary_for_user(user, 2026)
    assert yearly["expenses"][11] == 501.0
    assert yearly["income"][11] == 501.0

    sts = build_safe_to_spend_for_user(user, today=datetime(2026, 12, 20).date())
    assert sts.spent_before_today == 501.0

    ask_res = run_ledger_query(user, "total spent in December 2026", today=datetime(2026, 12, 20).date())
    assert "501" in ask_res.headline

    # Unpairing restores both transactions cleanly.
    assert unpair_reimbursement(user, dr.id) is True
    dr.refresh_from_db()
    cr.refresh_from_db()
    assert dr.is_reimbursed is False
    assert cr.is_reimbursed is False


def test_parse_bank_balance_delta_text_synthetic():
    sample_text = """
Statement of account
Date Narration Chq./Ref.No. Value Dt Withdrawal Amt. Deposit Amt. Closing Balance
02/12/26 UPI-ALPHA CAFE-12345@YBL-YESB0YBLUPI-111122223333
PAYMENT FROM PHONE 0000111122223333 02/12/26 150.00 9,850.00
03/12/26 UPI-FRIEND BETA-98765@OKICICI-222233334444 0000222233334444 03/12/26 500.00 10,350.00
04/12/26 UPI-AUTOPAY-CLOUD STORAGE-AXIS-333344445555 0000333344445555 04/12/26 200.00 10,150.00
STATEMENT SUMMARY :-
Opening Balance Dr Count Cr Count Debits Credits Closing Bal
10,000.00 2 1 350.00 500.00 10,150.00
"""
    rows = _parse_bank_balance_delta_text(sample_text)
    assert len(rows) == 3
    assert rows[0].direction == "debit"
    assert rows[0].amount == Decimal("150.00")
    assert rows[1].direction == "credit"
    assert rows[1].amount == Decimal("500.00")
    assert rows[2].direction == "debit"
    assert rows[2].amount == Decimal("200.00")
    assert rows[2].utr == "0000333344445555"
