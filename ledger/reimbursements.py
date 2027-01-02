"""Detect and manage pass-through / reimbursement pairs across different UPI parties."""

from dataclasses import dataclass
from decimal import Decimal
import re
from django.db import transaction as db_transaction
from django.utils import timezone

from core.models import AuditEvent
from .models import Transaction
from .services import refresh_user_anomalies

EXCLUDED_CREDIT_WORDS = re.compile(
    r"\b(salary|payroll|stipend|scholarship|dividend|interest|cash\s+deposit|neft\s+cr)\b",
    re.IGNORECASE,
)


@dataclass
class ReimbursementCandidate:
    debit: Transaction
    credit: Transaction
    amount: Decimal
    day_diff: int


def find_reimbursement_candidates(
    user,
    *,
    max_days_after: int = 5,
    max_days_before: int = 1,
    min_amount: float = 10.0,
) -> list[ReimbursementCandidate]:
    """
    Find unmatched debit/credit pairs with identical amounts within a short window.
    Useful when paying a bill or fee on behalf of friends/family who transfer the amount back.
    """
    base_qs = Transaction.objects.filter(
        user=user,
        is_duplicate=False,
        is_self_transfer=False,
        is_refund=False,
        is_reimbursed=False,
        amount__gte=Decimal(str(min_amount)),
    ).select_related("category")

    debits = list(base_qs.filter(direction="debit").order_by("tx_datetime", "id"))
    credits = list(base_qs.filter(direction="credit").order_by("tx_datetime", "id"))

    eligible_credits = [
        c
        for c in credits
        if not EXCLUDED_CREDIT_WORDS.search(f"{c.merchant_clean} {c.merchant_raw}")
    ]
    if not debits or not eligible_credits:
        return []

    # Build all valid edges and greedily pick the closest date matches first (1-to-1).
    edges: list[tuple[int, int, Decimal, Transaction, Transaction]] = []
    for dr in debits:
        dr_date = timezone.localtime(dr.tx_datetime).date()
        dr_amt = dr.amount.quantize(Decimal("0.01"))
        for cr in eligible_credits:
            if cr.amount.quantize(Decimal("0.01")) != dr_amt:
                continue
            cr_date = timezone.localtime(cr.tx_datetime).date()
            diff = (cr_date - dr_date).days
            if -max_days_before <= diff <= max_days_after:
                # Prefer same-day / post-debit repayments over slightly-earlier transfers.
                sort_penalty = abs(diff) if diff >= 0 else abs(diff) + 1
                edges.append((sort_penalty, diff, dr_amt, dr, cr))

    # Larger amounts break ties first so high-value exam/bill reimbursements surface cleanly.
    edges.sort(key=lambda e: (e[0], -e[2], e[3].tx_datetime, e[3].id))

    used_dr: set[int] = set()
    used_cr: set[int] = set()
    pairs: list[ReimbursementCandidate] = []
    for _, diff, amt, dr, cr in edges:
        if dr.id in used_dr or cr.id in used_cr:
            continue
        used_dr.add(dr.id)
        used_cr.add(cr.id)
        pairs.append(ReimbursementCandidate(debit=dr, credit=cr, amount=amt, day_diff=diff))

    pairs.sort(key=lambda p: (-p.amount, p.debit.tx_datetime))
    return pairs


def pair_reimbursement(user, debit_id: int, credit_id: int) -> bool:
    with db_transaction.atomic():
        dr = (
            Transaction.objects.select_for_update()
            .filter(id=debit_id, user=user, direction="debit", is_duplicate=False, is_reimbursed=False)
            .first()
        )
        cr = (
            Transaction.objects.select_for_update()
            .filter(id=credit_id, user=user, direction="credit", is_duplicate=False, is_reimbursed=False)
            .first()
        )
        if not dr or not cr or dr.amount.quantize(Decimal("0.01")) != cr.amount.quantize(Decimal("0.01")):
            return False

        dr.is_reimbursed = True
        dr.paired_transaction = cr
        dr.is_anomaly = False
        dr.anomaly_score = None
        dr.anomaly_reason = ""
        dr.save(
            update_fields=[
                "is_reimbursed",
                "paired_transaction",
                "is_anomaly",
                "anomaly_score",
                "anomaly_reason",
                "updated_at",
            ]
        )

        cr.is_reimbursed = True
        cr.paired_transaction = dr
        cr.save(update_fields=["is_reimbursed", "paired_transaction", "updated_at"])

        AuditEvent.objects.create(
            user=user,
            action="reimbursement_paired",
            detail=f"Paired ₹{dr.amount:.0f}: {dr.merchant_clean} <-> {cr.merchant_clean}",
        )

    refresh_user_anomalies(user)
    return True


def pair_all_reimbursements(user) -> int:
    candidates = find_reimbursement_candidates(user)
    count = 0
    for c in candidates:
        if pair_reimbursement(user, c.debit.id, c.credit.id):
            count += 1
    return count


def unpair_reimbursement(user, tx_id: int) -> bool:
    with db_transaction.atomic():
        tx = (
            Transaction.objects.select_for_update()
            .filter(id=tx_id, user=user, is_reimbursed=True)
            .select_related("paired_transaction")
            .first()
        )
        if not tx:
            return False
        partner = tx.paired_transaction
        tx.is_reimbursed = False
        tx.paired_transaction = None
        tx.save(update_fields=["is_reimbursed", "paired_transaction", "updated_at"])
        if partner and partner.user_id == user.id:
            partner.is_reimbursed = False
            partner.paired_transaction = None
            partner.save(update_fields=["is_reimbursed", "paired_transaction", "updated_at"])

        AuditEvent.objects.create(
            user=user,
            action="reimbursement_unpaired",
            detail=f"Unpaired ₹{tx.amount:.0f} ({tx.merchant_clean})",
        )

    refresh_user_anomalies(user)
    return True
