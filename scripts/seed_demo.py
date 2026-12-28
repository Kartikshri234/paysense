"""Seed a demo user with 5 months of realistic Indian UPI transactions, bills, and goals."""

from datetime import datetime, timedelta
from decimal import Decimal
import os
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django

django.setup()

from django.contrib.auth import get_user_model
from django.utils import timezone

from core.models import FinancialProfile, FixedCommitment, SavingsGoal
from ledger.dedup import build_dedup_hash
from ledger.models import Category, Transaction
from ledger.security import encrypt_value, mask_vpa
from ledger.services import ensure_default_categories, refresh_user_anomalies
from planner.models import CategoryEstimate
from planner.services import save_monthly_plan

DEMO_USERNAME = os.getenv("DEMO_USER", "demo")
DEMO_PASSWORD = os.getenv("DEMO_PASS", "paysense123")


def seed():
    rng = random.Random(2026)
    cats = ensure_default_categories()
    User = get_user_model()
    user, created = User.objects.get_or_create(username=DEMO_USERNAME)
    if created:
        user.set_password(DEMO_PASSWORD)
        user.save()

    profile, _ = FinancialProfile.objects.update_or_create(
        user=user,
        defaults={
            "monthly_income": Decimal("32000.00"),
            "savings_target": Decimal("7000.00"),
            "payday_day": 1,
            "recovery_days": 4,
            "rollover_preference": "rollover",
            "onboarding_completed": True,
        },
    )

    FixedCommitment.objects.filter(user=user).delete()
    fixed_items = [
        ("Hostel / Flat Rent", Decimal("8500"), 3, "rent"),
        ("Broadband WiFi", Decimal("699"), 8, "bill"),
        ("Nifty 50 SIP", Decimal("2500"), 10, "sip"),
        ("Netflix Plan", Decimal("199"), 15, "subscription"),
    ]
    for name, amt, due, ctype in fixed_items:
        FixedCommitment.objects.create(
            user=user, name=name, amount=amt, due_day=due, commitment_type=ctype
        )

    # Deliberately set slightly optimistic estimates so the Reality Check view shows useful gaps.
    estimate_map = {
        "food": (2200, 1200),
        "groceries": (2800, 2000),
        "travel": (1600, 1000),
        "bills": (900, 600),
        "shopping": (1500, 500),
        "entertainment": (700, 200),
        "health": (500, 300),
        "education": (600, 300),
        "subscriptions": (400, 200),
        "personal": (500, 250),
    }
    for slug, (est, floor) in estimate_map.items():
        if slug in cats:
            CategoryEstimate.objects.update_or_create(
                user=user,
                category=cats[slug],
                defaults={
                    "estimated_amount": Decimal(str(est)),
                    "min_essential_floor": Decimal(str(floor)),
                },
            )

    SavingsGoal.objects.filter(user=user).delete()
    SavingsGoal.objects.create(
        user=user,
        title="New Laptop",
        target_amount=Decimal("65000"),
        saved_amount=Decimal("22000"),
        priority=1,
    )
    SavingsGoal.objects.create(
        user=user,
        title="Emergency Fund",
        target_amount=Decimal("50000"),
        saved_amount=Decimal("18500"),
        priority=2,
    )

    Transaction.objects.filter(user=user).delete()
    today = timezone.localdate()
    tz = timezone.get_current_timezone()

    # Build 5 full months back through today.
    start_month = (today.replace(day=1) - timedelta(days=125)).replace(day=1)
    txs: list[Transaction] = []
    utr_counter = 630000000001

    def add_tx(day_date, hour, direction, amount, merchant, slug, vpa, source="csv"):
        nonlocal utr_counter
        dt = timezone.make_aware(datetime(day_date.year, day_date.month, day_date.day, hour, rng.randint(5, 55)), tz)
        utr = str(utr_counter)
        utr_counter += 1
        amt = Decimal(str(round(float(amount), 2)))
        txs.append(
            Transaction(
                user=user,
                category=cats.get(slug, cats["other"]),
                direction=direction,
                amount=amt,
                tx_datetime=dt,
                merchant_raw=f"UPI/{utr}/{'CR' if direction == 'credit' else 'DR'}/{merchant.upper()}",
                merchant_clean=merchant,
                vpa_encrypted=encrypt_value(vpa),
                vpa_masked=mask_vpa(vpa),
                utr=utr,
                source=source,
                dedup_hash=build_dedup_hash(direction, amt, dt, merchant, utr),
                ml_confidence=0.92,
                categorized_by="ml",
            )
        )

    cur_month = start_month
    while cur_month <= today.replace(day=1):
        # Monthly income credit
        add_tx(cur_month.replace(day=1), 10, "credit", 32000, "Monthly Stipend Payroll", "income", "payroll@hdfcbank")
        if cur_month.replace(day=3) <= today:
            add_tx(cur_month.replace(day=3), 11, "debit", 8500, "Shri Ram Hostel Rent", "rent", "landlord@okhdfcbank")
        if cur_month.replace(day=8) <= today:
            add_tx(cur_month.replace(day=8), 14, "debit", 699, "Airtel Broadband Fiber", "bills", "airtel@ybl")
        if cur_month.replace(day=10) <= today:
            add_tx(cur_month.replace(day=10), 9, "debit", 2500, "Groww Mutual Fund SIP", "investments", "groww@icici")
        if cur_month.replace(day=15) <= today:
            add_tx(cur_month.replace(day=15), 8, "debit", 199, "Netflix India Autopay", "subscriptions", "netflix@icici")
        if cur_month.replace(day=18) <= today:
            add_tx(cur_month.replace(day=18), 9, "debit", 119, "Spotify Premium Plan", "subscriptions", "spotify@ybl")

        # Day-by-day realistic spends (heavier on weekends + small chai/snack leakage).
        day = cur_month
        while day.month == cur_month.month and day <= today:
            is_we = day.weekday() >= 5
            # Frequent micro UPI spends
            if rng.random() < 0.72:
                add_tx(day, rng.choice([9, 16, 18]), "debit", rng.choice([20, 30, 40, 55, 65, 80]), rng.choice(["Sharma Chai Stall", "Campus Canteen Snacks", "Juice Corner"]), "food", "chai@ybl", source="sms")
            if rng.random() < (0.70 if is_we else 0.34):
                add_tx(day, rng.choice([13, 20, 21]), "debit", rng.randint(180, 460 if is_we else 280), rng.choice(["Zomato Online", "Swiggy Delivery", "Dominos Pizza", "Biryani Blues"]), "food", "zomato@paytm")
            if rng.random() < 0.25:
                add_tx(day, 19, "debit", rng.randint(240, 620), rng.choice(["Blinkit Groceries", "DMart Supermart", "Zepto Now"]), "groceries", "blinkit@ybl")
            if rng.random() < (0.48 if is_we else 0.28):
                add_tx(day, rng.choice([10, 17, 22]), "debit", rng.randint(60, 240), rng.choice(["Rapido Bike Taxi", "Uber India Systems", "Indian Oil Petrol"]), "travel", "uber@okaxis")
            if rng.random() < (0.20 if is_we else 0.06):
                add_tx(day, 15, "debit", rng.randint(450, 1400), rng.choice(["Myntra Designs", "Amazon Seller Services", "Flipkart Internet"]), "shopping", "amazon@apl")
            if is_we and rng.random() < 0.25:
                add_tx(day, 18, "debit", rng.randint(250, 600), rng.choice(["BookMyShow Tickets", "PVR INOX Cinemas"]), "entertainment", "bookmyshow@icici")
            if rng.random() < 0.06:
                add_tx(day, 12, "debit", rng.randint(180, 550), rng.choice(["Apollo Pharmacy", "MedPlus Mart"]), "health", "apollo@hdfcbank")
            day += timedelta(days=1)

        # Advance to next month
        next_m = (cur_month.replace(day=28) + timedelta(days=4)).replace(day=1)
        cur_month = next_m

    # Inject one clear anomaly in the current month so the alert panel demonstrates nicely.
    anomaly_day = max(today - timedelta(days=2), today.replace(day=1))
    add_tx(anomaly_day, 22, "debit", 4899, "Myntra Designs", "shopping", "myntra@okicici", source="sms")

    Transaction.objects.bulk_create(txs)
    flagged = refresh_user_anomalies(user)
    save_monthly_plan(user, today.year, today.month, float(profile.savings_target))

    print(
        f"Seeded demo account '{DEMO_USERNAME}' / '{DEMO_PASSWORD}' with {len(txs)} transactions "
        f"({flagged} anomalies flagged)."
    )


if __name__ == "__main__":
    seed()
