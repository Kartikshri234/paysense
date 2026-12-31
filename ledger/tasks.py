import base64
from celery import shared_task
from django.contrib.auth import get_user_model
from .gmail import sync_gmail_alerts
from .models import ImportBatch
from .services import process_sms_import, process_statement_bytes


@shared_task
def import_sms_task(user_id: int, batch_id: int, raw_text: str) -> int:
    user = get_user_model().objects.get(pk=user_id)
    batch = ImportBatch.objects.get(pk=batch_id, user=user)
    result = process_sms_import(user, raw_text, batch=batch)
    return result.id


@shared_task
def import_statement_task(user_id: int, batch_id: int, content_b64: str, source_type: str, filename: str) -> int:
    user = get_user_model().objects.get(pk=user_id)
    batch = ImportBatch.objects.get(pk=batch_id, user=user)
    raw = base64.b64decode(content_b64.encode("ascii"))
    result = process_statement_bytes(user, raw, source_type=source_type, filename=filename, batch=batch)
    return result.id


@shared_task
def sync_gmail_task(user_id: int, batch_id: int, query: str) -> int:
    user = get_user_model().objects.get(pk=user_id)
    batch = ImportBatch.objects.get(pk=batch_id, user=user)
    result = sync_gmail_alerts(user, query=query, batch=batch)
    return result.id
