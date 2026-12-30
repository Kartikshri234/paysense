"""Parse forwarded RFC822 (.eml) bank or UPI alert emails into transactions."""

from email import policy
from email.parser import BytesParser
from email.utils import parsedate_to_datetime
import html
import re
from django.utils import timezone

from .common import ParsedTransaction
from .sms_parser import parse_sms_message

TAG_RE = re.compile(r"<[^>]+>")


def _html_to_text(raw_html: str) -> str:
    cleaned = re.sub(r"<(?:style|script)[^>]*>.*?</(?:style|script)>", " ", raw_html, flags=re.IGNORECASE | re.DOTALL)
    cleaned = TAG_RE.sub(" ", cleaned)
    return re.sub(r"\s+", " ", html.unescape(cleaned)).strip()


def parse_eml_bytes(content: bytes) -> list[ParsedTransaction]:
    try:
        msg = BytesParser(policy=policy.default).parsebytes(content)
    except Exception as exc:
        raise ValueError("Could not parse .eml email file.") from exc

    body_parts: list[str] = []
    if msg.get("Subject"):
        body_parts.append(str(msg.get("Subject")))

    if msg.is_multipart():
        for part in msg.walk():
            ctype = part.get_content_type()
            if ctype == "text/plain":
                payload = part.get_content()
                if payload:
                    body_parts.append(str(payload))
            elif ctype == "text/html" and len(body_parts) <= 1:
                payload = part.get_content()
                if payload:
                    body_parts.append(_html_to_text(str(payload)))
    else:
        payload = msg.get_content()
        if payload:
            raw = str(payload)
            body_parts.append(_html_to_text(raw) if msg.get_content_type() == "text/html" else raw)

    combined = "\n".join(body_parts).strip()
    if not combined:
        return []

    default_dt = None
    date_header = msg.get("Date")
    if date_header:
        try:
            dt = parsedate_to_datetime(date_header)
            if timezone.is_naive(dt):
                dt = timezone.make_aware(dt, timezone.get_current_timezone())
            default_dt = dt
        except Exception:
            default_dt = None

    tx = parse_sms_message(combined, default_dt=default_dt)
    if tx is None:
        return []
    tx.source = "sms"
    return [tx]
