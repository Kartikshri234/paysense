import base64
import csv
from datetime import datetime
from decimal import Decimal
import secrets
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from .dedup import build_dedup_hash
from .gmail import (
    GmailSyncError,
    build_auth_url,
    exchange_code_for_tokens,
    fetch_user_email,
    is_gmail_configured,
    save_gmail_tokens,
    sync_gmail_alerts,
)
from .models import Account, Category, GmailConnection, ImportBatch, Transaction
from .parsers import clean_merchant_name
from .reimbursements import (
    find_reimbursement_candidates,
    pair_all_reimbursements,
    pair_reimbursement,
    unpair_reimbursement,
)
from .security import encrypt_value, mask_last4, mask_vpa
from .services import (
    ensure_default_categories,
    process_sms_import,
    process_statement_bytes,
    record_user_category_override,
    refresh_user_anomalies,
)
from .tasks import import_sms_task, import_statement_task, sync_gmail_task


@login_required
def transactions_view(request):
    ensure_default_categories()
    categories = Category.objects.filter(user__isnull=True)
    qs = Transaction.objects.filter(user=request.user).select_related("category")

    show_duplicates = request.GET.get("duplicates") == "1"
    if not show_duplicates:
        qs = qs.filter(is_duplicate=False)

    cat_slug = (request.GET.get("category") or "").strip()
    if cat_slug:
        qs = qs.filter(category__slug=cat_slug)

    direction = (request.GET.get("direction") or "").strip()
    if direction in {"debit", "credit"}:
        qs = qs.filter(direction=direction)

    month_filter = (request.GET.get("month") or "").strip()
    if month_filter and len(month_filter) == 7 and "-" in month_filter:
        try:
            y, m = month_filter.split("-")
            qs = qs.filter(tx_datetime__year=int(y), tx_datetime__month=int(m))
        except ValueError:
            pass

    if request.GET.get("anomalies") == "1":
        qs = qs.filter(is_anomaly=True)

    q = (request.GET.get("q") or "").strip()
    if q:
        qs = qs.filter(
            Q(merchant_clean__icontains=q) | Q(merchant_raw__icontains=q) | Q(utr__icontains=q)
        )

    candidates = find_reimbursement_candidates(request.user)
    return render(
        request,
        "ledger/transactions.html",
        {
            "transactions": qs[:200],
            "total_count": qs.count(),
            "categories": categories,
            "reimbursement_candidates": candidates,
            "filters": {
                "category": cat_slug,
                "direction": direction,
                "month": month_filter,
                "q": q,
                "anomalies": request.GET.get("anomalies") == "1",
                "duplicates": show_duplicates,
            },
        },
    )


@login_required
def add_transaction_view(request):
    ensure_default_categories()
    categories = Category.objects.filter(user__isnull=True)

    if request.method == "POST":
        merchant = (request.POST.get("merchant") or "").strip()
        direction = "credit" if request.POST.get("direction") == "credit" else "debit"
        raw_amount = request.POST.get("amount", "")
        raw_date = request.POST.get("tx_date", "")
        cat_id = request.POST.get("category_id")
        notes = (request.POST.get("notes") or "").strip()

        try:
            amount = Decimal(raw_amount)
            if amount <= 0:
                raise ValueError
        except Exception:
            messages.error(request, "Enter a valid positive amount.")
            return redirect("add_transaction")

        try:
            dt = datetime.strptime(raw_date, "%Y-%m-%d")
            now_t = timezone.localtime()
            dt = dt.replace(hour=now_t.hour, minute=now_t.minute)
            tx_dt = timezone.make_aware(dt, timezone.get_current_timezone())
        except ValueError:
            tx_dt = timezone.now()

        category = Category.objects.filter(id=cat_id).first() if cat_id else None
        merchant_clean = clean_merchant_name(merchant or "Manual Entry")
        dedup_hash = build_dedup_hash(direction, amount, tx_dt, merchant_clean, "")

        Transaction.objects.create(
            user=request.user,
            category=category,
            direction=direction,
            amount=amount,
            tx_datetime=tx_dt,
            merchant_raw=merchant or merchant_clean,
            merchant_clean=merchant_clean,
            source="manual",
            dedup_hash=dedup_hash,
            categorized_by="manual",
            ml_confidence=1.0,
            notes=notes,
        )
        refresh_user_anomalies(request.user)
        messages.success(request, f"Added {direction} of ₹{amount:,.2f} ({merchant_clean}).")
        if request.POST.get("next") == "dashboard":
            return redirect("dashboard")
        return redirect("transactions")

    return render(
        request,
        "ledger/transaction_form.html",
        {"categories": categories, "today_iso": timezone.localdate().isoformat()},
    )


@login_required
def update_tx_category_view(request, tx_id: int):
    if request.method == "POST":
        tx = get_object_or_404(Transaction, id=tx_id, user=request.user)
        cat = get_object_or_404(Category, id=request.POST.get("category_id"))
        tx.category = cat
        tx.categorized_by = "override"
        tx.ml_confidence = 1.0
        tx.save(update_fields=["category", "categorized_by", "ml_confidence", "updated_at"])
        record_user_category_override(request.user, tx.merchant_clean, cat)
        refresh_user_anomalies(request.user)
        messages.success(request, f"Updated '{tx.merchant_clean}' to {cat.name} and saved preference.")
    return redirect(request.META.get("HTTP_REFERER") or "transactions")


@login_required
def delete_transaction_view(request, tx_id: int):
    if request.method == "POST":
        Transaction.objects.filter(id=tx_id, user=request.user).delete()
        refresh_user_anomalies(request.user)
        messages.info(request, "Transaction deleted.")
    return redirect(request.META.get("HTTP_REFERER") or "transactions")


@login_required
def import_view(request):
    if request.method == "POST":
        mode = request.POST.get("mode", "sms")
        if mode == "sms":
            raw_text = (request.POST.get("raw_text") or "").strip()
            if not raw_text:
                messages.error(request, "Paste at least one bank or UPI message first.")
                return redirect("import_data")
            batch = ImportBatch.objects.create(user=request.user, source_type="sms", status="pending")
            if settings.CELERY_TASK_ALWAYS_EAGER:
                batch = process_sms_import(request.user, raw_text, batch=batch)
            else:
                import_sms_task.delay(request.user.id, batch.id, raw_text)
        elif mode == "file":
            uploaded = request.FILES.get("statement_file")
            if not uploaded:
                messages.error(request, "Choose a CSV or PDF statement file.")
                return redirect("import_data")
            if uploaded.size > settings.MAX_UPLOAD_MB * 1024 * 1024:
                messages.error(request, f"File exceeds {settings.MAX_UPLOAD_MB} MB limit.")
                return redirect("import_data")
            fname = uploaded.name.lower()
            if fname.endswith(".pdf"):
                source_type = "pdf"
            elif fname.endswith(".csv"):
                source_type = "csv"
            elif fname.endswith(".eml"):
                source_type = "eml"
            else:
                messages.error(request, "Only .csv, .pdf, and .eml files are supported.")
                return redirect("import_data")
            content = uploaded.read()
            batch = ImportBatch.objects.create(
                user=request.user, source_type=source_type, filename=uploaded.name, status="pending"
            )
            if settings.CELERY_TASK_ALWAYS_EAGER:
                batch = process_statement_bytes(
                    request.user, content, source_type=source_type, filename=uploaded.name, batch=batch
                )
            else:
                encoded = base64.b64encode(content).decode("ascii")
                import_statement_task.delay(request.user.id, batch.id, encoded, source_type, uploaded.name)
        else:
            messages.error(request, "Unknown import mode.")
            return redirect("import_data")

        if batch.status == "failed":
            messages.error(request, batch.error_message or "Import failed.")
        elif batch.status == "pending":
            messages.info(request, "Statement queued for background processing.")
        else:
            messages.success(
                request,
                f"Imported {batch.imported_count} new transactions ({batch.duplicate_count} duplicates skipped).",
            )
        return redirect("import_data")

    batches = ImportBatch.objects.filter(user=request.user)[:12]
    gmail_connection = GmailConnection.objects.filter(user=request.user).first()
    gmail_redirect_uri = settings.GOOGLE_OAUTH_REDIRECT_URI or request.build_absolute_uri(
        reverse("gmail_callback")
    )
    return render(
        request,
        "ledger/import.html",
        {
            "batches": batches,
            "gmail_connection": gmail_connection,
            "gmail_configured": is_gmail_configured(),
            "gmail_redirect_uri": gmail_redirect_uri,
            "default_gmail_query": GmailConnection.DEFAULT_QUERY,
        },
    )


def _gmail_redirect_uri(request) -> str:
    return settings.GOOGLE_OAUTH_REDIRECT_URI or request.build_absolute_uri(reverse("gmail_callback"))


@login_required
def gmail_connect_view(request):
    if not is_gmail_configured():
        messages.error(
            request,
            "Set GOOGLE_OAUTH_CLIENT_ID and GOOGLE_OAUTH_CLIENT_SECRET in .env to connect Gmail.",
        )
        return redirect("import_data")
    state = secrets.token_urlsafe(24)
    request.session["gmail_oauth_state"] = state
    return redirect(build_auth_url(state=state, redirect_uri=_gmail_redirect_uri(request)))


@login_required
def gmail_callback_view(request):
    expected_state = request.session.pop("gmail_oauth_state", None)
    state = request.GET.get("state", "")
    if not expected_state or not state or not secrets.compare_digest(expected_state, state):
        messages.error(request, "Invalid Gmail OAuth state. Please try connecting again.")
        return redirect("import_data")

    if request.GET.get("error"):
        messages.error(request, f"Gmail authorization cancelled: {request.GET.get('error')}")
        return redirect("import_data")

    code = request.GET.get("code", "").strip()
    if not code:
        messages.error(request, "Missing authorization code from Google.")
        return redirect("import_data")

    try:
        tokens = exchange_code_for_tokens(code, redirect_uri=_gmail_redirect_uri(request))
        access_token = tokens.get("access_token", "")
        email = fetch_user_email(access_token) if access_token else ""
        save_gmail_tokens(request.user, tokens, email=email)
    except GmailSyncError as exc:
        messages.error(request, str(exc))
        return redirect("import_data")

    messages.success(request, f"Connected read-only Gmail sync ({email or 'Google account'}).")
    return redirect("import_data")


@login_required
def gmail_sync_view(request):
    if request.method != "POST":
        return redirect("import_data")

    conn = GmailConnection.objects.filter(user=request.user).first()
    if conn is None:
        messages.error(request, "Connect a Gmail account first.")
        return redirect("import_data")

    query = (request.POST.get("query") or conn.last_query or GmailConnection.DEFAULT_QUERY).strip()
    batch = ImportBatch.objects.create(
        user=request.user,
        source_type="gmail",
        filename=conn.email or "Gmail",
        status="pending",
    )
    if settings.CELERY_TASK_ALWAYS_EAGER:
        batch = sync_gmail_alerts(request.user, query=query, batch=batch)
    else:
        sync_gmail_task.delay(request.user.id, batch.id, query)

    if batch.status == "failed":
        messages.error(request, batch.error_message or "Gmail sync failed.")
    elif batch.status == "pending":
        messages.info(request, "Gmail sync queued in the background.")
    else:
        messages.success(
            request,
            f"Gmail sync complete: {batch.imported_count} imported, {batch.duplicate_count} duplicates skipped.",
        )
    return redirect("import_data")


@login_required
def gmail_disconnect_view(request):
    if request.method == "POST":
        GmailConnection.objects.filter(user=request.user).delete()
        messages.info(request, "Disconnected Gmail account.")
    return redirect("import_data")


@login_required
def export_csv_view(request):
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = 'attachment; filename="paysense_transactions.csv"'
    writer = csv.writer(response)
    writer.writerow(["Date", "Direction", "Amount", "Merchant", "Category", "UTR", "Source", "Flags"])
    qs = Transaction.objects.filter(user=request.user, is_duplicate=False).select_related("category")
    for tx in qs:
        flags = []
        if tx.is_self_transfer:
            flags.append("self_transfer")
        if tx.is_refund:
            flags.append("refund")
        if tx.is_reimbursed:
            flags.append("reimbursed")
        if tx.is_anomaly:
            flags.append("anomaly")
        writer.writerow(
            [
                timezone.localtime(tx.tx_datetime).strftime("%Y-%m-%d %H:%M"),
                tx.direction,
                f"{tx.amount:.2f}",
                tx.merchant_clean,
                tx.category.name if tx.category else "Other",
                tx.utr,
                tx.source,
                ",".join(flags),
            ]
        )
    return response


@login_required
def accounts_view(request):
    if request.method == "POST":
        action = request.POST.get("action", "create")
        if action == "delete":
            Account.objects.filter(id=request.POST.get("account_id"), user=request.user).delete()
            messages.info(request, "Account removed.")
            return redirect("accounts")

        label = (request.POST.get("label") or "").strip()
        account_type = request.POST.get("account_type") or "upi"
        if account_type not in dict(Account.ACCOUNT_TYPES):
            account_type = "upi"
        vpa_raw = (request.POST.get("vpa") or "").strip().lower()
        last4_raw = (request.POST.get("last4") or "").strip()

        if not label:
            messages.error(request, "Enter an account label (e.g. HDFC Savings).")
            return redirect("accounts")
        if vpa_raw and "@" not in vpa_raw:
            messages.error(request, "Enter a valid UPI ID (example: name@ybl).")
            return redirect("accounts")

        Account.objects.create(
            user=request.user,
            label=label,
            account_type=account_type,
            vpa_encrypted=encrypt_value(vpa_raw),
            vpa_masked=mask_vpa(vpa_raw),
            last4_encrypted=encrypt_value(last4_raw),
            last4_masked=mask_last4(last4_raw),
        )
        messages.success(request, f"Saved '{label}'. Sensitive identifiers are encrypted at rest.")
        return redirect("accounts")

    accounts = Account.objects.filter(user=request.user).order_by("-created_at")
    return render(
        request,
        "ledger/accounts.html",
        {"accounts": accounts, "account_types": Account.ACCOUNT_TYPES},
    )


@login_required
def pair_reimbursement_view(request):
    if request.method == "POST":
        if request.POST.get("mode") == "all":
            count = pair_all_reimbursements(request.user)
            messages.success(request, f"Paired {count} reimbursement / split-bill match(es). Budgets updated.")
        else:
            try:
                dr_id = int(request.POST.get("debit_id") or 0)
                cr_id = int(request.POST.get("credit_id") or 0)
            except ValueError:
                dr_id, cr_id = 0, 0
            if pair_reimbursement(request.user, dr_id, cr_id):
                messages.success(request, "Marked pair as reimbursed and removed from spend/income totals.")
            else:
                messages.error(request, "Could not pair those transactions.")
    return redirect(request.META.get("HTTP_REFERER") or "transactions")


@login_required
def unpair_reimbursement_view(request, tx_id: int):
    if request.method == "POST":
        if unpair_reimbursement(request.user, tx_id):
            messages.info(request, "Unpaired reimbursement. Both entries now count in totals again.")
    return redirect(request.META.get("HTTP_REFERER") or "transactions")


@login_required
def download_sample_csv_view(request):
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = 'attachment; filename="sample_upi_statement.csv"'
    writer = csv.writer(response)
    writer.writerow(["Transaction Date", "Narration", "Debit", "Credit", "UTR"])
    writer.writerow(["18/12/2026", "UPI/635219847512/DR/ZOMATO ONLINE/ICIC/zomato@paytm", "249.00", "", "635219847512"])
    writer.writerow(["18/12/2026", "Paid to Sharma Chai Stall (chai@ybl)", "55.00", "", "635220118945"])
    writer.writerow(["17/12/2026", "UPI/635198234111/DR/BLINKIT GROCERIES/YBL", "480.00", "", "635198234111"])
    writer.writerow(["16/12/2026", "Sent to UBER INDIA SYSTEMS (uber@okaxis)", "215.00", "", "635144920188"])
    writer.writerow(["19/12/2026", "REFUND FROM ZOMATO ONLINE", "", "249.00", "635399887766"])
    return response
