import base64
from datetime import timedelta
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from ledger import gmail
from ledger.models import GmailConnection, ImportBatch, Transaction
from ledger.security import decrypt_value


def _make_raw_eml(subject: str, body: str, date_hdr: str = "Wed, 18 Dec 2026 14:22:00 +0530") -> bytes:
    return (
        f"From: alerts@hdfcbank.net\r\n"
        f"To: user@gmail.com\r\n"
        f"Subject: {subject}\r\n"
        f"Date: {date_hdr}\r\n"
        f"Content-Type: text/plain; charset=utf-8\r\n\r\n"
        f"{body}\r\n"
    ).encode("utf-8")


@pytest.mark.django_db
def test_gmail_oauth_connect_callback_and_token_encryption(settings, monkeypatch):
    settings.GOOGLE_OAUTH_CLIENT_ID = "client-123"
    settings.GOOGLE_OAUTH_CLIENT_SECRET = "secret-456"

    user = get_user_model().objects.create_user(username="gmailuser", password="password123")
    client = Client()
    client.force_login(user)

    resp = client.get(reverse("gmail_connect"))
    assert resp.status_code == 302
    assert "accounts.google.com/o/oauth2/v2/auth" in resp["Location"]
    assert "gmail.readonly" in resp["Location"]

    state = client.session["gmail_oauth_state"]

    # Reject mismatched state
    bad_cb = client.get(reverse("gmail_callback"), {"state": "wrong", "code": "abc"})
    assert bad_cb.status_code == 302
    assert not GmailConnection.objects.filter(user=user).exists()

    # Re-initiate to get a fresh state and complete callback
    client.get(reverse("gmail_connect"))
    state = client.session["gmail_oauth_state"]

    from ledger import views as ledger_views

    monkeypatch.setattr(
        ledger_views,
        "exchange_code_for_tokens",
        lambda code, redirect_uri: {
            "access_token": "plain-access-token",
            "refresh_token": "plain-refresh-token",
            "expires_in": 3600,
        },
    )
    monkeypatch.setattr(ledger_views, "fetch_user_email", lambda token: "kartik@gmail.com")

    ok_cb = client.get(reverse("gmail_callback"), {"state": state, "code": "auth-code-1"})
    assert ok_cb.status_code == 302

    conn = GmailConnection.objects.get(user=user)
    assert conn.email == "kartik@gmail.com"
    assert conn.access_token_encrypted != "plain-access-token"
    assert conn.refresh_token_encrypted != "plain-refresh-token"
    assert decrypt_value(conn.access_token_encrypted) == "plain-access-token"
    assert decrypt_value(conn.refresh_token_encrypted) == "plain-refresh-token"


@pytest.mark.django_db
def test_gmail_sync_imports_dedups_refreshes_and_disconnects(settings, monkeypatch):
    settings.GOOGLE_OAUTH_CLIENT_ID = "client-123"
    settings.GOOGLE_OAUTH_CLIENT_SECRET = "secret-456"

    user = get_user_model().objects.create_user(username="syncuser", password="password123")
    conn = gmail.save_gmail_tokens(
        user,
        {
            "access_token": "expired-token",
            "refresh_token": "valid-refresh-token",
            "expires_in": 3600,
        },
        email="sync@gmail.com",
    )
    # Force token expiry to verify refresh flow
    conn.token_expires_at = timezone.now() - timedelta(minutes=5)
    conn.save(update_fields=["token_expires_at"])

    raw_eml = _make_raw_eml(
        "HDFC Bank UPI Alert",
        "Rs 349.00 paid to ZOMATO ONLINE on 18-12-26 via UPI. VPA zomato@icici. UTR: 778899001122.",
    )
    seen_tokens: list[str] = []

    monkeypatch.setattr(
        gmail,
        "refresh_access_token",
        lambda rt: {"access_token": "fresh-access-token", "expires_in": 3600},
    )

    def fake_list(token, query, max_results=50):
        seen_tokens.append(token)
        return ["msg-1"]

    def fake_fetch(token, msg_id):
        assert token == "fresh-access-token"
        return raw_eml

    monkeypatch.setattr(gmail, "list_alert_message_ids", fake_list)
    monkeypatch.setattr(gmail, "fetch_raw_message_bytes", fake_fetch)

    client = Client()
    client.force_login(user)

    resp = client.post(reverse("gmail_sync"), {"query": "UPI newer_than:7d"})
    assert resp.status_code == 302
    assert seen_tokens == ["fresh-access-token"]

    tx = Transaction.objects.get(user=user, is_duplicate=False)
    assert tx.amount == Decimal("349.00")
    assert tx.utr == "778899001122"
    assert "zomato" in tx.merchant_clean.lower()

    batch = ImportBatch.objects.filter(user=user, source_type="gmail").first()
    assert batch is not None
    assert batch.status == "completed"
    assert batch.imported_count == 1
    assert batch.duplicate_count == 0

    # Second sync should skip the duplicate transaction
    client.post(reverse("gmail_sync"), {"query": "UPI newer_than:7d"})
    latest_batch = ImportBatch.objects.filter(user=user, source_type="gmail").first()
    assert latest_batch.imported_count == 0
    assert latest_batch.duplicate_count == 1

    # Disconnect removes GmailConnection
    disc = client.post(reverse("gmail_disconnect"))
    assert disc.status_code == 302
    assert not GmailConnection.objects.filter(user=user).exists()
