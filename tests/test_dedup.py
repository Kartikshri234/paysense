from datetime import datetime, timedelta
from decimal import Decimal
from django.utils import timezone
from ledger.dedup import (
    ExistingTxView,
    detect_refund_pair,
    detect_self_transfer,
    is_duplicate_transaction,
)


def _dt(day: int, hour: int = 12):
    return timezone.make_aware(datetime(2026, 12, day, hour, 0), timezone.get_current_timezone())


def test_exact_utr_duplicate_detected():
    existing = [
        ExistingTxView(1, "debit", Decimal("249.00"), _dt(18, 12), "Zomato Online", utr="635219847512")
    ]
    is_dup, reason = is_duplicate_transaction(
        "debit", Decimal("249.00"), _dt(18, 18), "Zomato", "635219847512", existing
    )
    assert is_dup is True
    assert reason.startswith("utr_match")


def test_fuzzy_duplicate_without_utr():
    existing = [
        ExistingTxView(1, "debit", Decimal("349.00"), _dt(18, 13), "Swiggy Bangalore", utr="")
    ]
    is_dup, reason = is_duplicate_transaction(
        "debit", Decimal("349.00"), _dt(18, 19), "Swiggy", "", existing
    )
    assert is_dup is True
    assert reason.startswith("fuzzy_match")


def test_different_utrs_same_amount_and_merchant_not_duplicate():
    existing = [
        ExistingTxView(1, "debit", Decimal("500.00"), _dt(14, 12), "University Exam Fee", utr="111111111111")
    ]
    is_dup, _ = is_duplicate_transaction(
        "debit", Decimal("500.00"), _dt(14, 13), "University Exam Fee", "222222222222", existing
    )
    assert is_dup is False


def test_different_amount_not_duplicate():
    existing = [
        ExistingTxView(1, "debit", Decimal("349.00"), _dt(18, 13), "Swiggy", utr="111111111111")
    ]
    is_dup, _ = is_duplicate_transaction(
        "debit", Decimal("499.00"), _dt(18, 13), "Swiggy", "222222222222", existing
    )
    assert is_dup is False


def test_self_transfer_detection():
    assert detect_self_transfer("Self Transfer Own Acct", "") is True
    assert detect_self_transfer("Kartik HDFC", "kartik@hdfcbank", user_vpas={"kartik@hdfcbank"}) is True
    assert detect_self_transfer("Zomato Online", "zomato@paytm", user_vpas={"kartik@hdfcbank"}) is False


def test_refund_pair_detection():
    existing = [
        ExistingTxView(1, "debit", Decimal("249.00"), _dt(15, 20), "Zomato Online", utr="123456789012")
    ]
    assert detect_refund_pair("credit", Decimal("249.00"), _dt(17, 10), "Zomato", False, existing) is True
    assert detect_refund_pair("credit", Decimal("32000.00"), _dt(17, 10), "Payroll", False, existing) is False
