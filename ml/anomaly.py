"""Anomaly detection combining per-category robust z-scores with Isolation Forest."""

from collections import defaultdict
from dataclasses import dataclass
from statistics import median
import numpy as np
from sklearn.ensemble import IsolationForest


@dataclass
class AnomalyFlag:
    tx_id: int
    score: float
    reason: str


def _mad(values: list[float], med: float) -> float:
    return median([abs(v - med) for v in values])


def detect_anomalies(
    tx_rows: list[dict],
    contamination: float = 0.03,
    min_flag_amount: float = 600.0,
    min_abs_delta: float = 450.0,
) -> list[AnomalyFlag]:
    """
    Detect unusual debit transactions.
    Each row expects: id, amount (float), category_slug, tx_datetime (datetime).
    """
    if len(tx_rows) < 12:
        return []

    by_cat: dict[str, list[float]] = defaultdict(list)
    for row in tx_rows:
        by_cat[row["category_slug"]].append(float(row["amount"]))

    cat_stats: dict[str, tuple[float, float]] = {}
    for slug, vals in by_cat.items():
        if len(vals) >= 4:
            med = median(vals)
            mad = _mad(vals, med)
            cat_stats[slug] = (med, mad)

    flags_by_id: dict[int, AnomalyFlag] = {}

    # 1. Per-category robust z-score (catches obvious category spikes with clear human explanation).
    for row in tx_rows:
        slug = row["category_slug"]
        if slug in {"rent", "investments", "transfers", "income"}:
            continue
        if slug not in cat_stats:
            continue
        med, mad = cat_stats[slug]
        amt = float(row["amount"])
        # Skip routine small spends (e.g. a normal dinner looking huge vs ₹40 chai median).
        if med <= 0 or amt < min_flag_amount or (amt - med) < min_abs_delta or amt <= med * 2.2:
            continue
        if mad > 0:
            robust_z = 0.6745 * (amt - med) / mad
        else:
            robust_z = (amt - med) / max(med * 0.25, 1.0)
        if robust_z >= 3.5:
            multiple = amt / med
            flags_by_id[row["id"]] = AnomalyFlag(
                tx_id=row["id"],
                score=round(min(float(robust_z / 10.0), 1.0), 3),
                reason=f"₹{amt:,.0f} is {multiple:.1f}x your typical {slug} spend (median ₹{med:,.0f})",
            )

    # 2. Isolation Forest across amount, day-of-week, hour, and relative category ratio.
    features = []
    eligible = []
    for row in tx_rows:
        slug = row["category_slug"]
        if slug in {"rent", "investments", "transfers", "income"}:
            continue
        amt = float(row["amount"])
        med = cat_stats[slug][0] if slug in cat_stats and cat_stats[slug][0] > 0 else amt
        dt = row["tx_datetime"]
        features.append(
            [
                np.log1p(amt),
                amt / max(med, 1.0),
                1.0 if dt.weekday() >= 5 else 0.0,
                dt.hour / 23.0,
            ]
        )
        eligible.append(row)

    if len(eligible) >= 20:
        X = np.array(features, dtype=float)
        model = IsolationForest(
            n_estimators=100, contamination=min(max(contamination, 0.02), 0.15), random_state=42
        )
        preds = model.fit_predict(X)
        scores = -model.score_samples(X)  # higher = more anomalous
        for row, pred, score in zip(eligible, preds, scores):
            if pred == -1 and row["id"] not in flags_by_id:
                amt = float(row["amount"])
                slug = row["category_slug"]
                med = cat_stats[slug][0] if slug in cat_stats else amt
                if amt >= min_flag_amount and (amt - med) >= min_abs_delta and amt >= med * 2.0:
                    flags_by_id[row["id"]] = AnomalyFlag(
                        tx_id=row["id"],
                        score=round(float(min(max(score, 0.0), 1.0)), 3),
                        reason=f"Unusual {slug} spending pattern (₹{amt:,.0f} vs typical ₹{med:,.0f})",
                    )

    return sorted(flags_by_id.values(), key=lambda f: f.score, reverse=True)
