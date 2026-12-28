import base64
import hashlib
import re
from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings


def _get_fernet() -> Fernet:
    raw = (settings.FIELD_ENCRYPTION_KEY or "").strip()
    if raw:
        key = raw.encode("utf-8")
    else:
        # Derive a deterministic dev key from SECRET_KEY when no env key is set.
        digest = hashlib.sha256(settings.SECRET_KEY.encode("utf-8")).digest()
        key = base64.urlsafe_b64encode(digest)
    return Fernet(key)


def encrypt_value(value: str) -> str:
    cleaned = (value or "").strip()
    if not cleaned:
        return ""
    return _get_fernet().encrypt(cleaned.encode("utf-8")).decode("utf-8")


def decrypt_value(token: str) -> str:
    if not token:
        return ""
    try:
        return _get_fernet().decrypt(token.encode("utf-8")).decode("utf-8")
    except (InvalidToken, ValueError):
        return ""


def mask_vpa(vpa: str) -> str:
    cleaned = (vpa or "").strip().lower()
    if not cleaned or "@" not in cleaned:
        return ""
    handle, provider = cleaned.split("@", 1)
    if len(handle) <= 2:
        masked_handle = handle[0] + "*" * max(len(handle) - 1, 1)
    else:
        masked_handle = handle[:2] + "*" * min(len(handle) - 2, 5)
    return f"{masked_handle}@{provider}"


def mask_last4(value: str) -> str:
    digits = re.sub(r"\D", "", value or "")
    if not digits:
        return ""
    return f"XX{digits[-4:]}"
