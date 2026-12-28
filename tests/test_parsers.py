from datetime import datetime
from decimal import Decimal
from django.utils import timezone
from ledger.parsers import clean_merchant_name, parse_csv_bytes, parse_sms_batch, parse_sms_message


def test_parse_debit_sms_with_utr_and_vpa():
    msg = "Dear UPI user A/C X4821 debited by Rs. 249.00 on 18-12-26 transfer to ZOMATO ONLINE (zomato@paytm) Ref No 635219847512."
    tx = parse_sms_message(msg)
    assert tx is not None
    assert tx.direction == "debit"
    assert tx.amount == Decimal("249.00")
    assert tx.utr == "635219847512"
    assert tx.vpa == "zomato@paytm"
    assert tx.account_last4 == "4821"
    assert "Zomato" in tx.merchant_clean


def test_parse_refund_credit_sms():
    msg = "Dear Customer, Rs. 249.00 credited to A/c XX4821 on 19-12-26 as refund from ZOMATO ONLINE Ref 635399887766."
    tx = parse_sms_message(msg)
    assert tx is not None
    assert tx.direction == "credit"
    assert tx.is_refund_hint is True
    assert tx.utr == "635399887766"


def test_parse_sms_batch_multiple_messages():
    raw = (
        "Rs 65.00 paid to Sharma Chai Stall (chai@ybl) on 18/12/2026 via PhonePe. UTR: 635220118945.\n\n"
        "Sent Rs. 420.00 to UBER INDIA SYSTEMS via UPI Ref 635144920188 on 16-12-26.\n\n"
        "Your OTP is 492811. Do not share."
    )
    rows = parse_sms_batch(raw)
    assert len(rows) == 2
    assert {r.amount for r in rows} == {Decimal("65.00"), Decimal("420.00")}


def test_parse_csv_debit_credit_columns():
    csv_bytes = (
        "Transaction Date,Narration,Debit,Credit,UTR\n"
        "18/12/2026,UPI/635219847512/DR/SWIGGY/ICIC,349.00,,635219847512\n"
        "10/12/2026,NEFT SALARY PAYROLL,,32000.00,NEFT99881122\n"
    ).encode("utf-8")
    rows = parse_csv_bytes(csv_bytes)
    assert len(rows) == 2
    assert rows[0].direction == "debit"
    assert rows[0].amount == Decimal("349.00")
    assert rows[0].utr == "635219847512"
    assert rows[1].direction == "credit"
    assert rows[1].amount == Decimal("32000.00")


def test_clean_merchant_strips_upi_noise():
    cleaned = clean_merchant_name("UPI/432198765432/DR/ZOMAT/ICIC/zomato@okicici")
    assert "432198765432" not in cleaned
    assert "okicici" not in cleaned.lower()
