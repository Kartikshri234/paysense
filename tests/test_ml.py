from datetime import date, datetime, timedelta
from django.utils import timezone
from ml.anomaly import detect_anomalies
from ml.categorizer import predict_category
from ml.forecasting import forecast_month_spend
from ml.recurring import detect_recurring_payments


def test_categorizer_handles_upi_narrations():
    cat, conf, method = predict_category("Zomato Online", "UPI/6352/DR/ZOMAT/ICIC", "zomato@paytm", "debit")
    assert cat == "food"
    assert conf > 0.25
    assert method in {"ml", "rule"}

    cat_health, _, _ = predict_category("Apollo Pharmacy", "", "apollo@hdfcbank", "debit")
    assert cat_health == "health"


def test_anomaly_detector_flags_obvious_spike():
    tz = timezone.get_current_timezone()
    rows = []
    for i in range(18):
        rows.append(
            {
                "id": i + 1,
                "amount": 220.0 + (i % 4) * 15,
                "category_slug": "food",
                "tx_datetime": timezone.make_aware(datetime(2026, 11, (i % 25) + 1, 13, 0), tz),
            }
        )
    rows.append(
        {
            "id": 99,
            "amount": 3800.0,
            "category_slug": "food",
            "tx_datetime": timezone.make_aware(datetime(2026, 11, 20, 22, 0), tz),
        }
    )
    flags = detect_anomalies(rows)
    assert any(f.tx_id == 99 for f in flags)


def test_recurring_detector_finds_monthly_subscription():
    tz = timezone.get_current_timezone()
    rows = [
        {"merchant_clean": "Netflix India Autopay", "category_slug": "subscriptions", "amount": 199.0, "tx_datetime": timezone.make_aware(datetime(2026, 9, 15, 9, 0), tz)},
        {"merchant_clean": "Netflix India Autopay", "category_slug": "subscriptions", "amount": 199.0, "tx_datetime": timezone.make_aware(datetime(2026, 10, 15, 9, 0), tz)},
        {"merchant_clean": "Netflix India Autopay", "category_slug": "subscriptions", "amount": 199.0, "tx_datetime": timezone.make_aware(datetime(2026, 11, 15, 9, 0), tz)},
        {"merchant_clean": "Sharma Chai Stall", "category_slug": "food", "amount": 30.0, "tx_datetime": timezone.make_aware(datetime(2026, 11, 1, 10, 0), tz)},
        {"merchant_clean": "Sharma Chai Stall", "category_slug": "food", "amount": 30.0, "tx_datetime": timezone.make_aware(datetime(2026, 11, 2, 10, 0), tz)},
    ]
    rec = detect_recurring_payments(rows)
    assert len(rec) == 1
    assert rec[0].merchant_clean == "Netflix India Autopay"
    assert rec[0].cadence == "monthly"


def test_forecast_bands_are_ordered():
    daily = {date(2026, 11, d): 400.0 if date(2026, 11, d).weekday() < 5 else 650.0 for d in range(1, 31)}
    for d in range(1, 16):
        daily[date(2026, 12, d)] = 420.0
    fc = forecast_month_spend(2026, 12, date(2026, 12, 15), daily)
    assert fc.projected_p10 <= fc.projected_p50 <= fc.projected_p90
    assert len(fc.labels) == 31
