from collections import defaultdict
from datetime import timedelta
from decimal import Decimal
import re
from django.db import transaction as db_transaction
from django.utils import timezone

from ml.anomaly import detect_anomalies
from ml.categorizer import predict_category
from .dedup import (
    ExistingTxView,
    build_dedup_hash,
    detect_refund_pair,
    detect_self_transfer,
    is_duplicate_transaction,
)
from .models import (
    Account,
    Category,
    DEFAULT_CATEGORIES,
    ImportBatch,
    MerchantOverride,
    Transaction,
)
from .parsers import (
    ParsedTransaction,
    clean_merchant_name,
    parse_csv_bytes,
    parse_eml_bytes,
    parse_pdf_bytes,
    parse_sms_batch,
)
from .security import decrypt_value, encrypt_value, mask_last4, mask_vpa


def ensure_default_categories() -> dict[str, Category]:
    existing = {c.slug: c for c in Category.objects.filter(user__isnull=True)}
    created_any = False
    for slug, name, is_essential, color in DEFAULT_CATEGORIES:
        if slug not in existing:
            cat = Category.objects.create(
                user=None,
                slug=slug,
                name=name,
                is_essential=is_essential,
                color=color,
            )
            existing[slug] = cat
            created_any = True
    if created_any:
        existing = {c.slug: c for c in Category.objects.filter(user__isnull=True)}
    return existing


def get_category_for_user(user, slug: str) -> Category | None:
    cat = Category.objects.filter(user=user, slug=slug).first()
    if cat:
        return cat
    return Category.objects.filter(user__isnull=True, slug=slug).first()


def _normalize_merchant_key(name: str) -> str:
    return re.sub(r"\s+", " ", (name or "").strip().lower())


def get_user_overrides_map(user) -> dict[str, Category]:
    return {
        o.normalized_merchant: o.category
        for o in MerchantOverride.objects.filter(user=user).select_related("category")
    }


def record_user_category_override(user, merchant_clean: str, category: Category) -> None:
    key = _normalize_merchant_key(merchant_clean)
    if not key or key == "unknown merchant":
        return
    obj, created = MerchantOverride.objects.get_or_create(
        user=user,
        normalized_merchant=key,
        defaults={"category": category, "hit_count": 1},
    )
    if not created:
        obj.category = category
        obj.hit_count += 1
        obj.save(update_fields=["category", "hit_count", "updated_at"])


def _get_user_vpas(user) -> set[str]:
    vpas: set[str] = set()
    for acct in Account.objects.filter(user=user).exclude(vpa_encrypted=""):
        val = decrypt_value(acct.vpa_encrypted)
        if val:
            vpas.add(val.lower())
    return vpas


def _load_existing_window(user, parsed_items: list[ParsedTransaction]) -> list[ExistingTxView]:
    if not parsed_items:
        return []
    min_dt = min(p.tx_datetime for p in parsed_items) - timedelta(days=12)
    max_dt = max(p.tx_datetime for p in parsed_items) + timedelta(days=3)
    qs = Transaction.objects.filter(user=user, tx_datetime__gte=min_dt, tx_datetime__lte=max_dt).only(
        "id", "direction", "amount", "tx_datetime", "merchant_clean", "utr", "is_duplicate"
    )
    return [
        ExistingTxView(
            id=t.id,
            direction=t.direction,
            amount=t.amount,
            tx_datetime=t.tx_datetime,
            merchant_clean=t.merchant_clean,
            utr=t.utr,
            is_duplicate=t.is_duplicate,
        )
        for t in qs
    ]


def refresh_user_anomalies(user) -> int:
    cutoff = timezone.now() - timedelta(days=180)
    txs = list(
        Transaction.objects.filter(
            user=user,
            direction="debit",
            is_duplicate=False,
            is_self_transfer=False,
            is_refund=False,
            is_reimbursed=False,
            tx_datetime__gte=cutoff,
        ).select_related("category")
    )
    if not txs:
        return 0

    rows = [
        {
            "id": t.id,
            "amount": float(t.amount),
            "category_slug": t.category.slug if t.category else "other",
            "tx_datetime": t.tx_datetime,
        }
        for t in txs
    ]
    flags = {f.tx_id: f for f in detect_anomalies(rows)}
    to_update = []
    for t in txs:
        flag = flags.get(t.id)
        new_flag = flag is not None
        new_score = flag.score if flag else None
        new_reason = flag.reason if flag else ""
        if t.is_anomaly != new_flag or t.anomaly_score != new_score or t.anomaly_reason != new_reason:
            t.is_anomaly = new_flag
            t.anomaly_score = new_score
            t.anomaly_reason = new_reason
            to_update.append(t)
    if to_update:
        Transaction.objects.bulk_update(to_update, ["is_anomaly", "anomaly_score", "anomaly_reason"])
    return len(flags)


def ingest_parsed_transactions(
    user,
    parsed_items: list[ParsedTransaction],
    source_type: str,
    batch: ImportBatch | None = None,
    account: Account | None = None,
) -> ImportBatch:
    categories = ensure_default_categories()
    overrides = get_user_overrides_map(user)
    user_vpas = _get_user_vpas(user)
    existing_pool = _load_existing_window(user, parsed_items)

    if batch is None:
        batch = ImportBatch.objects.create(
            user=user,
            source_type=source_type,
            status="processing",
            total_rows=len(parsed_items),
        )
    else:
        batch.status = "processing"
        batch.total_rows = len(parsed_items)
        batch.save(update_fields=["status", "total_rows"])

    imported = 0
    duplicates = 0
    created_objects: list[Transaction] = []

    with db_transaction.atomic():
        for item in parsed_items:
            merchant_clean = item.merchant_clean or clean_merchant_name(item.merchant_raw, item.vpa)
            is_dup, _ = is_duplicate_transaction(
                direction=item.direction,
                amount=item.amount,
                tx_datetime=item.tx_datetime,
                merchant_clean=merchant_clean,
                utr=item.utr,
                existing=existing_pool,
            )
            is_self = detect_self_transfer(item.merchant_raw, item.vpa, user_vpas=user_vpas, raw_text=item.raw_text)
            is_refund = detect_refund_pair(
                direction=item.direction,
                amount=item.amount,
                tx_datetime=item.tx_datetime,
                merchant_clean=merchant_clean,
                is_refund_hint=item.is_refund_hint,
                existing=existing_pool,
            )

            norm_key = _normalize_merchant_key(merchant_clean)
            if is_self:
                cat = categories.get("transfers")
                conf, method = 1.0, "rule"
            elif norm_key in overrides:
                cat = overrides[norm_key]
                conf, method = 1.0, "override"
            else:
                slug, conf, method = predict_category(
                    merchant_clean=merchant_clean,
                    merchant_raw=item.merchant_raw,
                    vpa=item.vpa,
                    direction=item.direction,
                )
                cat = categories.get(slug) or get_category_for_user(user, slug) or categories.get("other")

            dedup_hash = build_dedup_hash(
                item.direction, item.amount, item.tx_datetime, merchant_clean, item.utr
            )
            tx = Transaction(
                user=user,
                account=account,
                category=cat,
                import_batch=batch,
                direction=item.direction,
                amount=item.amount,
                tx_datetime=item.tx_datetime,
                merchant_raw=item.merchant_raw[:255],
                merchant_clean=merchant_clean[:160],
                vpa_encrypted=encrypt_value(item.vpa),
                vpa_masked=mask_vpa(item.vpa),
                utr=item.utr[:64],
                source=item.source,
                raw_text=item.raw_text,
                dedup_hash=dedup_hash,
                is_duplicate=is_dup,
                is_self_transfer=is_self,
                is_refund=is_refund,
                ml_confidence=conf,
                categorized_by=method,
            )
            created_objects.append(tx)
            if is_dup:
                duplicates += 1
            else:
                imported += 1
                existing_pool.append(
                    ExistingTxView(
                        id=None,
                        direction=item.direction,
                        amount=item.amount,
                        tx_datetime=item.tx_datetime,
                        merchant_clean=merchant_clean,
                        utr=item.utr,
                        is_duplicate=False,
                    )
                )

        if created_objects:
            Transaction.objects.bulk_create(created_objects)

        batch.imported_count = imported
        batch.duplicate_count = duplicates
        batch.status = "completed"
        batch.completed_at = timezone.now()
        batch.save(
            update_fields=["imported_count", "duplicate_count", "status", "completed_at"]
        )

    refresh_user_anomalies(user)
    return batch


def process_sms_import(user, raw_text: str, batch: ImportBatch | None = None) -> ImportBatch:
    parsed = parse_sms_batch(raw_text)
    if not parsed:
        if batch is None:
            batch = ImportBatch.objects.create(user=user, source_type="sms", status="failed")
        batch.status = "failed"
        batch.error_message = "No valid bank or UPI transaction messages found."
        batch.completed_at = timezone.now()
        batch.save(update_fields=["status", "error_message", "completed_at"])
        return batch
    return ingest_parsed_transactions(user, parsed, source_type="sms", batch=batch)


def process_statement_bytes(
    user, content: bytes, source_type: str, filename: str = "", batch: ImportBatch | None = None
) -> ImportBatch:
    try:
        if source_type == "csv":
            parsed = parse_csv_bytes(content)
        elif source_type == "pdf":
            parsed = parse_pdf_bytes(content)
        elif source_type == "eml":
            parsed = parse_eml_bytes(content)
        else:
            raise ValueError(f"Unsupported source type: {source_type}")
    except Exception as exc:
        if batch is None:
            batch = ImportBatch.objects.create(
                user=user, source_type=source_type, filename=filename, status="failed"
            )
        batch.status = "failed"
        batch.error_message = str(exc)
        batch.completed_at = timezone.now()
        batch.save(update_fields=["status", "error_message", "completed_at"])
        return batch

    if not parsed:
        if batch is None:
            batch = ImportBatch.objects.create(
                user=user, source_type=source_type, filename=filename, status="failed"
            )
        batch.status = "failed"
        batch.error_message = f"No transactions could be parsed from {filename or source_type}."
        batch.completed_at = timezone.now()
        batch.save(update_fields=["status", "error_message", "completed_at"])
        return batch

    if batch is None:
        batch = ImportBatch.objects.create(
            user=user, source_type=source_type, filename=filename, status="processing"
        )
    return ingest_parsed_transactions(user, parsed, source_type=source_type, batch=batch)
