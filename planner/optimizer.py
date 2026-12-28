"""Constraint-based monthly budget and savings optimizer using scipy.optimize."""

from dataclasses import dataclass
import numpy as np
from scipy.optimize import minimize

# Higher weight = harder to cut (essentials stay protected during optimization).
ELASTICITY_WEIGHTS: dict[str, float] = {
    "groceries": 4.2,
    "health": 5.0,
    "bills": 4.5,
    "education": 4.0,
    "travel": 2.8,
    "personal": 2.0,
    "food": 1.6,
    "subscriptions": 1.3,
    "shopping": 1.0,
    "entertainment": 0.9,
    "other": 1.1,
}

DEFAULT_ESSENTIAL_FLOOR_RATIO = 0.72
DEFAULT_FLEX_FLOOR_RATIO = 0.35


@dataclass
class CategoryInput:
    slug: str
    name: str
    is_essential: bool
    reference_amount: float  # historical monthly avg or user onboarding estimate
    min_floor: float = 0.0


@dataclass
class OptimizedAllocation:
    slug: str
    name: str
    is_essential: bool
    reference_amount: float
    planned_amount: float
    baseline_amount: float
    change_amount: float
    change_pct: float
    min_floor: float
    rationale: str


@dataclass
class OptimizationPlanResult:
    monthly_income: float
    fixed_total: float
    requested_savings: float
    effective_savings: float
    discretionary_pool: float
    achievable_max_savings: float
    baseline_50_30_20_savings: float
    feasible: bool
    allocations: list[OptimizedAllocation]
    summary: str


def _compute_50_30_20_baseline(
    monthly_income: float, fixed_total: float, categories: list[CategoryInput]
) -> tuple[float, dict[str, float]]:
    """Allocate classic 50/30/20 rule scaled across active variable categories."""
    wants_target = max(monthly_income * 0.30, 0.0)
    needs_room = max(monthly_income * 0.50 - fixed_total, 0.0)
    baseline_savings = max(monthly_income * 0.20, 0.0)
    pool = max(monthly_income - fixed_total - baseline_savings, 0.0)

    essentials = [c for c in categories if c.is_essential]
    flex = [c for c in categories if not c.is_essential]
    ess_ref = sum(max(c.reference_amount, 1.0) for c in essentials) or 1.0
    flex_ref = sum(max(c.reference_amount, 1.0) for c in flex) or 1.0

    # Keep total baseline equal to available pool.
    raw_needs = min(needs_room, pool)
    raw_wants = min(wants_target, max(pool - raw_needs, 0.0))
    leftover = max(pool - raw_needs - raw_wants, 0.0)
    raw_wants += leftover

    allocs: dict[str, float] = {}
    for c in essentials:
        allocs[c.slug] = round(raw_needs * (max(c.reference_amount, 1.0) / ess_ref), 2)
    for c in flex:
        allocs[c.slug] = round(raw_wants * (max(c.reference_amount, 1.0) / flex_ref), 2)
    return round(baseline_savings, 2), allocs


def optimize_monthly_budget(
    *,
    monthly_income: float,
    fixed_total: float,
    savings_target: float,
    categories: list[CategoryInput],
) -> OptimizationPlanResult:
    active = [c for c in categories if c.reference_amount > 0]
    baseline_savings, baseline_map = _compute_50_30_20_baseline(monthly_income, fixed_total, active)

    if monthly_income <= 0 or not active:
        return OptimizationPlanResult(
            monthly_income=round(monthly_income, 2),
            fixed_total=round(fixed_total, 2),
            requested_savings=round(savings_target, 2),
            effective_savings=0.0,
            discretionary_pool=0.0,
            achievable_max_savings=max(round(monthly_income - fixed_total, 2), 0.0),
            baseline_50_30_20_savings=baseline_savings,
            feasible=False,
            allocations=[],
            summary="Add your monthly income and category estimates (or import transactions) to generate an optimized plan.",
        )

    floors = np.array(
        [
            max(
                c.min_floor,
                c.reference_amount
                * (DEFAULT_ESSENTIAL_FLOOR_RATIO if c.is_essential else DEFAULT_FLEX_FLOOR_RATIO),
            )
            if c.min_floor == 0
            else min(c.min_floor, c.reference_amount * 1.1)
            for c in active
        ],
        dtype=float,
    )
    refs = np.array([max(c.reference_amount, 1.0) for c in active], dtype=float)
    weights = np.array(
        [
            ELASTICITY_WEIGHTS.get(c.slug, 3.0 if c.is_essential else 1.2)
            for c in active
        ],
        dtype=float,
    )

    total_available_after_fixed = max(monthly_income - fixed_total, 0.0)
    floor_sum = float(np.sum(floors))
    achievable_max_savings = round(max(total_available_after_fixed - floor_sum, 0.0), 2)

    pool = total_available_after_fixed - max(savings_target, 0.0)
    feasible = pool >= floor_sum
    effective_savings = savings_target

    if pool < 0:
        pool = 0.0
        effective_savings = total_available_after_fixed
        feasible = False
    elif not feasible:
        # Cap allocation at minimum floors only when user asks to save more than floors permit.
        if pool < floor_sum:
            feasible = False
            effective_savings = max(total_available_after_fixed - floor_sum, 0.0)
            pool = min(floor_sum, total_available_after_fixed)

    # Upper bounds allow modest headroom if user has surplus income beyond current spend.
    ref_sum = float(np.sum(refs))
    if pool > ref_sum:
        upper_factor = max(1.15, (pool / ref_sum) * 1.2)
    else:
        upper_factor = 1.05
    uppers = np.maximum(floors, refs * upper_factor)

    # Solve min sum_i w_i * ((x_i - ref_i) / ref_i)^2 subject to sum(x) == pool, floor <= x <= upper.
    def objective(x: np.ndarray) -> float:
        rel_diff = (x - refs) / refs
        return float(np.sum(weights * (rel_diff ** 2)))

    def jacobian(x: np.ndarray) -> np.ndarray:
        return 2.0 * weights * (x - refs) / (refs ** 2)

    if pool <= 0:
        solved = np.zeros_like(refs)
    elif floor_sum >= pool:
        scale = pool / floor_sum if floor_sum > 0 else 0.0
        solved = floors * scale
    else:
        x0 = np.clip(refs * (pool / ref_sum), floors, uppers)
        res = minimize(
            objective,
            x0,
            jac=jacobian,
            method="SLSQP",
            bounds=list(zip(floors, uppers)),
            constraints=[{"type": "eq", "fun": lambda x: float(np.sum(x) - pool)}],
            options={"ftol": 1e-8, "maxiter": 200},
        )
        solved = res.x if res.success else x0
        # Re-normalize tiny floating residual onto the most flexible category.
        diff = pool - float(np.sum(solved))
        if abs(diff) > 0.01:
            flex_idx = int(np.argmin(weights))
            solved[flex_idx] = max(solved[flex_idx] + diff, 0.0)

    allocations: list[OptimizedAllocation] = []
    for c, planned_val, floor_val in zip(active, solved, floors):
        planned = round(float(planned_val), 2)
        ref = round(float(c.reference_amount), 2)
        change = round(planned - ref, 2)
        change_pct = round((change / ref) * 100, 1) if ref > 0 else 0.0
        if change < -50:
            tag = "protected essential" if c.is_essential else "lower-friction cut"
            rationale = f"Trim by ₹{abs(change):,.0f} ({change_pct:+.0f}%) — {tag}"
        elif change > 50:
            rationale = f"Headroom of +₹{change:,.0f} above current pace"
        else:
            rationale = "Keep close to current spend"

        allocations.append(
            OptimizedAllocation(
                slug=c.slug,
                name=c.name,
                is_essential=c.is_essential,
                reference_amount=ref,
                planned_amount=planned,
                baseline_amount=baseline_map.get(c.slug, planned),
                change_amount=change,
                change_pct=change_pct,
                min_floor=round(float(floor_val), 2),
                rationale=rationale,
            )
        )

    allocations.sort(key=lambda a: a.planned_amount, reverse=True)

    biggest_cuts = sorted([a for a in allocations if a.change_amount < -100], key=lambda a: a.change_amount)[:2]
    if not feasible:
        summary = (
            f"Saving ₹{savings_target:,.0f}/mo pushes below minimum category floors. "
            f"Realistic max without touching essentials is ₹{achievable_max_savings:,.0f}/mo."
        )
    elif biggest_cuts:
        cut_str = " and ".join(f"{a.name} ({a.change_pct:.0f}%)" for a in biggest_cuts)
        summary = (
            f"To save ₹{effective_savings:,.0f}/mo after ₹{fixed_total:,.0f} fixed bills, "
            f"trim {cut_str} while protecting essential categories."
        )
    else:
        summary = (
            f"Your current pace already supports saving ₹{effective_savings:,.0f}/mo "
            f"with ₹{pool:,.0f} available for flexible spending."
        )

    return OptimizationPlanResult(
        monthly_income=round(monthly_income, 2),
        fixed_total=round(fixed_total, 2),
        requested_savings=round(savings_target, 2),
        effective_savings=round(effective_savings, 2),
        discretionary_pool=round(pool, 2),
        achievable_max_savings=achievable_max_savings,
        baseline_50_30_20_savings=baseline_savings,
        feasible=feasible,
        allocations=allocations,
        summary=summary,
    )
