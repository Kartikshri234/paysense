"""Read-only Gmail OAuth2 client and bank/UPI alert email sync service."""

from __future__ import annotations

import base64
from datetime import timedelta
import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from django.conf import settings
from django.utils import timezone

from .models import GmailConnection, ImportBatch
from .parsers import ParsedTransaction, parse_eml_bytes
from .security import decrypt_value, encrypt_value
from .services import ingest_parsed_transactions

GMAIL_READONLY_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GMAIL_API_BASE = "https://gmail.googleapis.com/gmail/v1/users/me"


class GmailSyncError(Exception):
    """Raised when Gmail OAuth or API sync fails."""


def is_gmail_configured() -> bool:
    return bool(settings.GOOGLE_OAUTH_CLIENT_ID and settings.GOOGLE_OAUTH_CLIENT_SECRET)


def _http_json(
    url: str,
    *,
    method: str = "GET",
    data: dict | None = None,
    headers: dict[str, str] | None = None,
    timeout: int = 15,
) -> dict:
    req_headers = dict(headers or {})
    body = None
    if data is not None:
        body = urlencode(data).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/x-www-form-urlencoded")
    req = Request(url, data=body, headers=req_headers, method=method)
    try:
        with urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="ignore")
        raise GmailSyncError(f"Google API error ({exc.code}): {detail[:240]}") from exc
    except URLError as exc:
        raise GmailSyncError(f"Network error contacting Google: {exc.reason}") from exc


def build_auth_url(state: str, redirect_uri: str) -> str:
    if not is_gmail_configured():
        raise GmailSyncError("Google OAuth client credentials are not configured.")
    params = {
        "client_id": settings.GOOGLE_OAUTH_CLIENT_ID,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": GMAIL_READONLY_SCOPE,
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
        "state": state,
    }
    return f"{GOOGLE_AUTH_URL}?{urlencode(params)}"


def exchange_code_for_tokens(code: str, redirect_uri: str) -> dict:
    if not is_gmail_configured():
        raise GmailSyncError("Google OAuth client credentials are not configured.")
    return _http_json(
        GOOGLE_TOKEN_URL,
        method="POST",
        data={
            "code": code,
            "client_id": settings.GOOGLE_OAUTH_CLIENT_ID,
            "client_secret": settings.GOOGLE_OAUTH_CLIENT_SECRET,
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
        },
    )


def refresh_access_token(refresh_token: str) -> dict:
    if not is_gmail_configured():
        raise GmailSyncError("Google OAuth client credentials are not configured.")
    return _http_json(
        GOOGLE_TOKEN_URL,
        method="POST",
        data={
            "refresh_token": refresh_token,
            "client_id": settings.GOOGLE_OAUTH_CLIENT_ID,
            "client_secret": settings.GOOGLE_OAUTH_CLIENT_SECRET,
            "grant_type": "refresh_token",
        },
    )


def fetch_user_email(access_token: str) -> str:
    payload = _http_json(
        f"{GMAIL_API_BASE}/profile",
        headers={"Authorization": f"Bearer {access_token}"},
    )
    return (payload.get("emailAddress") or "").strip()


def save_gmail_tokens(user, token_payload: dict, email: str = "") -> GmailConnection:
    conn, _ = GmailConnection.objects.get_or_create(user=user)
    access_token = token_payload.get("access_token", "")
    refresh_token = token_payload.get("refresh_token", "")
    expires_in = int(token_payload.get("expires_in") or 3600)

    if access_token:
        conn.access_token_encrypted = encrypt_value(access_token)
    if refresh_token:
        conn.refresh_token_encrypted = encrypt_value(refresh_token)
    if email:
        conn.email = email
    conn.token_expires_at = timezone.now() + timedelta(seconds=max(expires_in - 60, 60))
    conn.save()
    return conn


def _get_valid_access_token(conn: GmailConnection) -> str:
    now = timezone.now()
    access_token = decrypt_value(conn.access_token_encrypted)
    if access_token and conn.token_expires_at and conn.token_expires_at > now:
        return access_token

    refresh_token = decrypt_value(conn.refresh_token_encrypted)
    if not refresh_token:
        if access_token:
            return access_token
        raise GmailSyncError("Gmail token expired. Please reconnect your Gmail account.")

    refreshed = refresh_access_token(refresh_token)
    new_access = refreshed.get("access_token", "")
    if not new_access:
        raise GmailSyncError("Could not refresh Gmail access token. Please reconnect.")
    expires_in = int(refreshed.get("expires_in") or 3600)
    conn.access_token_encrypted = encrypt_value(new_access)
    conn.token_expires_at = now + timedelta(seconds=max(expires_in - 60, 60))
    conn.save(update_fields=["access_token_encrypted", "token_expires_at", "updated_at"])
    return new_access


def list_alert_message_ids(access_token: str, query: str, max_results: int = 50) -> list[str]:
    qs = urlencode({"q": query, "maxResults": max(1, min(max_results, 100))})
    payload = _http_json(
        f"{GMAIL_API_BASE}/messages?{qs}",
        headers={"Authorization": f"Bearer {access_token}"},
    )
    return [m["id"] for m in payload.get("messages", []) if m.get("id")]


def fetch_raw_message_bytes(access_token: str, msg_id: str) -> bytes:
    payload = _http_json(
        f"{GMAIL_API_BASE}/messages/{msg_id}?format=raw",
        headers={"Authorization": f"Bearer {access_token}"},
    )
    raw_b64 = payload.get("raw", "")
    if not raw_b64:
        return b""
    padded = raw_b64 + "=" * (-len(raw_b64) % 4)
    return base64.urlsafe_b64decode(padded.encode("ascii"))


def sync_gmail_alerts(
    user,
    query: str | None = None,
    max_results: int = 50,
    batch: ImportBatch | None = None,
) -> ImportBatch:
    """Fetch matching Gmail alert emails, parse them as RFC822, and ingest into the ledger."""
    conn = GmailConnection.objects.filter(user=user).first()
    if conn is None:
        raise GmailSyncError("No Gmail account connected.")

    effective_query = (query or conn.last_query or GmailConnection.DEFAULT_QUERY).strip()
    if batch is None:
        batch = ImportBatch.objects.create(
            user=user,
            source_type="gmail",
            filename=conn.email or "Gmail",
            status="processing",
        )

    try:
        access_token = _get_valid_access_token(conn)
        msg_ids = list_alert_message_ids(access_token, effective_query, max_results=max_results)
        parsed_items: list[ParsedTransaction] = []
        for msg_id in msg_ids:
            raw_bytes = fetch_raw_message_bytes(access_token, msg_id)
            if not raw_bytes:
                continue
            try:
                parsed_items.extend(parse_eml_bytes(raw_bytes))
            except ValueError:
                continue
    except Exception as exc:
        batch.status = "failed"
        batch.error_message = str(exc)[:255]
        batch.completed_at = timezone.now()
        batch.save(update_fields=["status", "error_message", "completed_at"])
        return batch

    conn.last_synced_at = timezone.now()
    conn.last_query = effective_query[:255]
    conn.save(update_fields=["last_synced_at", "last_query", "updated_at"])

    if not parsed_items:
        batch.status = "completed"
        batch.total_rows = 0
        batch.imported_count = 0
        batch.duplicate_count = 0
        batch.error_message = f"No bank/UPI transactions found in {len(msg_ids)} matching email(s)."
        batch.completed_at = timezone.now()
        batch.save(
            update_fields=[
                "status",
                "total_rows",
                "imported_count",
                "duplicate_count",
                "error_message",
                "completed_at",
            ]
        )
        return batch

    return ingest_parsed_transactions(user, parsed_items, source_type="gmail", batch=batch)
