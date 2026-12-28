import pytest
from decimal import Decimal
from django.contrib.auth import get_user_model
from django.urls import reverse

from core.models import FinancialProfile
from ledger.models import Transaction
from ledger.services import ensure_default_categories, process_sms_import


@pytest.mark.django_db
def test_full_user_flow_sms_import_dedup_and_optimize(client):
    ensure_default_categories()
    user = get_user_model().objects.create_user(username="alice", password="strongpassword123")
    FinancialProfile.objects.create(
        user=user,
        monthly_income=Decimal("30000"),
        savings_target=Decimal("6000"),
        onboarding_completed=True,
    )
    client.force_login(user)

    sms = "Rs 249.00 paid to ZOMATO ONLINE (zomato@paytm) on 18-12-26 via UPI. UTR: 635219847512."
    b1 = process_sms_import(user, sms)
    b2 = process_sms_import(user, sms)
    assert b1.imported_count == 1
    assert b2.imported_count == 0
    assert b2.duplicate_count == 1
    assert Transaction.objects.filter(user=user, is_duplicate=False).count() == 1

    assert client.get(reverse("dashboard")).status_code == 200
    assert client.get(reverse("monthly_plan")).status_code == 200
    assert client.get(reverse("transactions")).status_code == 200
    assert client.get(reverse("reports")).status_code == 200
    assert client.get(reverse("ml_metrics")).status_code == 200

    api_res = client.get(reverse("api_safe_to_spend"))
    assert api_res.status_code == 200
    assert "today_allowance" in api_res.json()

    preview_res = client.post(
        reverse("api_sms_preview"),
        data={"raw_text": sms},
        content_type="application/json",
    )
    assert preview_res.status_code == 200
    assert preview_res.json()["count"] == 1
