"""Retrain the hybrid UPI categorizer with user overrides and a regression guard."""

from datetime import datetime
import json
import joblib
from sklearn.metrics import accuracy_score, f1_score
from sklearn.model_selection import train_test_split

from ledger.models import MerchantOverride
from ml.categorizer import (
    ARTIFACTS_DIR,
    MODEL_PATH,
    build_pipeline,
    load_model,
    normalize_for_model,
    predict_baseline,
)
from ml.data.generate_dataset import build_dataset
from ml.evaluate import METRICS_PATH
from .models import ModelRun


def _score_hybrid(model, X_norm, X_raw, dirs, threshold: float = 0.42) -> list[str]:
    probs = model.predict_proba(X_norm)
    preds: list[str] = []
    for row_p, raw_t, d in zip(probs, X_raw, dirs):
        idx = int(row_p.argmax())
        label = str(model.classes_[idx])
        conf = float(row_p[idx])
        if conf >= threshold and not (d == "debit" and label == "income"):
            preds.append(label)
        else:
            preds.append(predict_baseline(raw_t, d))
    return preds


def run_retrain_with_guard(
    *,
    samples_per_category: int = 100,
    seed: int = 42,
    max_regression: float = 0.01,
    override_repeat: int = 3,
    metrics_path=None,
    model_path=None,
) -> ModelRun:
    target_metrics = metrics_path or METRICS_PATH
    target_model = model_path or MODEL_PATH
    rows = build_dataset(samples_per_category=samples_per_category, seed=seed)
    train_pool = [r for r in rows if r["split"] == "train_pool"]
    unseen_test = [r for r in rows if r["split"] == "test_unseen"]

    X_pool = [normalize_for_model(r["text"]) for r in train_pool]
    y_pool = [r["category"] for r in train_pool]
    d_pool = [r["direction"] for r in train_pool]
    raw_pool = [r["text"] for r in train_pool]

    X_tr, X_val, y_tr, y_val, _, d_val, _, raw_val = train_test_split(
        X_pool, y_pool, d_pool, raw_pool, test_size=0.25, random_state=seed, stratify=y_pool
    )

    # Fold user overrides ONLY into the training fold so validation & unseen splits stay honest.
    overrides = list(MerchantOverride.objects.select_related("category").all())
    override_rows: list[tuple[str, str]] = []
    for ov in overrides:
        norm = normalize_for_model(ov.normalized_merchant)
        if not norm:
            continue
        for _ in range(max(override_repeat, 1)):
            override_rows.append((norm, ov.category.slug))

    X_fit = X_tr + [x for x, _ in override_rows]
    y_fit = y_tr + [y for _, y in override_rows]

    candidate = build_pipeline()
    candidate.fit(X_fit, y_fit)

    val_base = [predict_baseline(r, d) for r, d in zip(raw_val, d_val)]
    val_ml = list(candidate.predict(X_val))
    val_hyb = _score_hybrid(candidate, X_val, raw_val, d_val)

    raw_unseen = [r["text"] for r in unseen_test]
    X_unseen = [normalize_for_model(r["text"]) for r in unseen_test]
    y_unseen = [r["category"] for r in unseen_test]
    d_unseen = [r["direction"] for r in unseen_test]

    unseen_base = [predict_baseline(r, d) for r, d in zip(raw_unseen, d_unseen)]
    unseen_ml = list(candidate.predict(X_unseen))
    unseen_hyb = _score_hybrid(candidate, X_unseen, raw_unseen, d_unseen)

    new_val_f1 = round(float(f1_score(y_val, val_hyb, average="macro", zero_division=0)), 4)
    new_unseen_f1 = round(float(f1_score(y_unseen, unseen_hyb, average="macro", zero_division=0)), 4)

    prev_metrics = None
    if target_metrics.exists():
        try:
            prev_metrics = json.loads(target_metrics.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            prev_metrics = None

    promoted = True
    notes = "Promoted as active model."
    if prev_metrics:
        prev_val = float(prev_metrics.get("validation_split", {}).get("hybrid_macro_f1", 0.0))
        prev_unseen = float(prev_metrics.get("unseen_merchant_split", {}).get("hybrid_macro_f1", 0.0))
        if new_val_f1 < prev_val - max_regression or new_unseen_f1 < prev_unseen - max_regression:
            promoted = False
            notes = (
                f"Blocked by regression guard (val {new_val_f1:.3f} vs {prev_val:.3f}, "
                f"unseen {new_unseen_f1:.3f} vs {prev_unseen:.3f})."
            )
        else:
            notes = f"Promoted ({len(overrides)} overrides; Δval {new_val_f1 - prev_val:+.3f}, Δunseen {new_unseen_f1 - prev_unseen:+.3f})."

    if promoted:
        labels = sorted(set(y_pool))
        raw_f1s = f1_score(y_val, val_hyb, labels=labels, average=None, zero_division=0)
        from collections import Counter

        mistakes = Counter(
            (t, p) for t, p in zip(y_unseen, unseen_hyb) if t != p
        ).most_common(5)
        updated_metrics = {
            "dataset_size": len(rows) + len(override_rows),
            "categories": len(labels),
            "validation_split": {
                "samples": len(y_val),
                "baseline_macro_f1": round(float(f1_score(y_val, val_base, average="macro", zero_division=0)), 4),
                "baseline_accuracy": round(float(accuracy_score(y_val, val_base)), 4),
                "ml_macro_f1": round(float(f1_score(y_val, val_ml, average="macro", zero_division=0)), 4),
                "ml_accuracy": round(float(accuracy_score(y_val, val_ml)), 4),
                "hybrid_macro_f1": new_val_f1,
                "hybrid_accuracy": round(float(accuracy_score(y_val, val_hyb)), 4),
            },
            "unseen_merchant_split": {
                "samples": len(y_unseen),
                "baseline_macro_f1": round(float(f1_score(y_unseen, unseen_base, average="macro", zero_division=0)), 4),
                "ml_macro_f1": round(float(f1_score(y_unseen, unseen_ml, average="macro", zero_division=0)), 4),
                "ml_accuracy": round(float(accuracy_score(y_unseen, unseen_ml)), 4),
                "hybrid_macro_f1": new_unseen_f1,
                "hybrid_accuracy": round(float(accuracy_score(y_unseen, unseen_hyb)), 4),
            },
            "per_class_f1": {lbl: round(float(sc), 4) for lbl, sc in zip(labels, raw_f1s)},
            "top_unseen_confusions": [
                {"true": t, "predicted": p, "count": c} for (t, p), c in mistakes
            ],
        }
        target_metrics.parent.mkdir(parents=True, exist_ok=True)
        target_metrics.write_text(json.dumps(updated_metrics, indent=2), encoding="utf-8")

        # Refit final production artifact on full rows + overrides.
        full_X = [normalize_for_model(r["text"]) for r in rows] + [x for x, _ in override_rows]
        full_y = [r["category"] for r in rows] + [y for _, y in override_rows]
        prod_model = build_pipeline()
        prod_model.fit(full_X, full_y)
        joblib.dump(prod_model, target_model)
        if target_model == MODEL_PATH:
            load_model.cache_clear()

    version = f"v{ModelRun.objects.count() + 1}-{datetime.now():%Y%m%d-%H%M}"
    return ModelRun.objects.create(
        version=version,
        dataset_size=len(rows) + len(override_rows),
        override_count=len(overrides),
        val_hybrid_f1=new_val_f1,
        unseen_hybrid_f1=new_unseen_f1,
        promoted=promoted,
        notes=notes,
    )
