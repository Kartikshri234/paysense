from datetime import date
from planner.safe_to_spend import compute_safe_to_spend
from planner.optimizer import CategoryInput, optimize_monthly_budget
from planner.analytics import compute_micro_spend_leakage, compute_reality_check


def test_safe_to_spend_on_track_and_weekend_higher():
    weekday = compute_safe_to_spend(
        today=date(2026, 12, 16),  # Wednesday
        monthly_income=30000,
        fixed_total=9000,
        savings_target=6000,
        spent_before_today=7000,
        spent_today=0,
        weekend_weight=1.4,
    )
    weekend = compute_safe_to_spend(
        today=date(2026, 12, 19),  # Saturday
        monthly_income=30000,
        fixed_total=9000,
        savings_target=6000,
        spent_before_today=8500,
        spent_today=0,
        weekend_weight=1.4,
    )
    assert weekday.discretionary_pool == 15000
    assert weekend.today_allowance > weekday.today_allowance


def test_safe_to_spend_smooth_recovery_after_overspend():
    res = compute_safe_to_spend(
        today=date(2026, 12, 16),
        monthly_income=30000,
        fixed_total=9000,
        savings_target=6000,
        spent_before_today=10500,  # ahead of pace
        spent_today=0,
        recovery_days=4,
    )
    # Still leaves positive room instead of dropping to zero on day 16.
    assert res.remaining_today >= 0
    assert res.today_allowance < res.flat_daily_average


def test_optimizer_protects_essentials_over_shopping():
    cats = [
        CategoryInput("groceries", "Groceries", True, 4000),
        CategoryInput("health", "Health", True, 1000),
        CategoryInput("shopping", "Shopping", False, 4000),
        CategoryInput("entertainment", "Entertainment", False, 2000),
    ]
    res = optimize_monthly_budget(
        monthly_income=25000,
        fixed_total=9000,
        savings_target=7000,  # pool = 9000 vs reference sum 11000 -> must cut 2000
        categories=cats,
    )
    assert res.feasible is True
    by_slug = {a.slug: a for a in res.allocations}
    assert abs(sum(a.planned_amount for a in res.allocations) - 9000) < 1.0
    # Shopping / entertainment should take a bigger % cut than essential groceries/health.
    assert by_slug["shopping"].change_pct < by_slug["groceries"].change_pct


def test_reality_check_and_leakage():
    rc = compute_reality_check(
        {"food": ("Food & Dining", 2000), "travel": ("Travel", 1500)},
        {"food": 4200, "travel": 1450},
    )
    assert rc[0]["slug"] == "food"
    assert rc[0]["status"] == "underestimated"

    leak = compute_micro_spend_leakage(
        [
            {"merchant_clean": "Chai Stall", "amount": 40},
            {"merchant_clean": "Chai Stall", "amount": 50},
            {"merchant_clean": "Zomato", "amount": 450},
        ],
        threshold=100.0,
    )
    assert leak["count"] == 2
    assert leak["total"] == 90.0
