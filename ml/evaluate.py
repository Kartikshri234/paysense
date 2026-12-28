"""Benchmark naive keyword baseline vs char+word TF-IDF Logistic Regression."""

from collections import Counter
import json
from pathlib import Path
from sklearn.metrics import accuracy_score, f1_score
from sklearn.model_selection import train_test_split

from ml.categorizer import (
    ARTIFACTS_DIR,
    build_pipeline,
    normalize_for_model,
    predict_baseline,
    train_and_save_model,
)
from ml.data.generate_dataset import build_dataset

METRICS_PATH = ARTIFACTS_DIR / "eval_metrics.json"


def run_evaluation(samples_per_category: int = 100, seed: int = 42) -> dict:
    rows = build_dataset(samples_per_category=samples_per_category, seed=seed)
    train_pool = [r for r in rows if r["split"] == "train_pool"]
    unseen_test = [r for r in rows if r["split"] == "test_unseen"]

    X_pool = [normalize_for_model(r["text"]) for r in train_pool]
    y_pool = [r["category"] for r in train_pool]
    d_pool = [r["direction"] for r in train_pool]

    X_tr, X_val, y_tr, y_val, _, d_val = train_test_split(
        X_pool, y_pool, d_pool, test_size=0.25, random_state=seed, stratify=y_pool
    )

    model = build_pipeline()
    model.fit(X_tr, y_tr)

    # 1. Standard held-out validation split
    val_base_preds = [predict_baseline(x, d) for x, d in zip(X_val, d_val)]
    val_ml_preds = list(model.predict(X_val))

    # 2. Harder unseen-merchant holdout (merchants not seen during training)
    X_unseen = [normalize_for_model(r["text"]) for r in unseen_test]
    y_unseen = [r["category"] for r in unseen_test]
    d_unseen = [r["direction"] for r in unseen_test]

    unseen_base_preds = [predict_baseline(x, d) for x, d in zip(X_unseen, d_unseen)]
    unseen_ml_preds = list(model.predict(X_unseen))

    per_class_f1 = {}
    labels = sorted(set(y_pool))
    raw_f1s = f1_score(y_val, val_ml_preds, labels=labels, average=None, zero_division=0)
    for label, score in zip(labels, raw_f1s):
        per_class_f1[label] = round(float(score), 4)

    # Find top misclassifications on the unseen-merchant split.
    mistakes = Counter(
        (true, pred) for true, pred in zip(y_unseen, unseen_ml_preds) if true != pred
    ).most_common(5)

    metrics = {
        "dataset_size": len(rows),
        "categories": len(labels),
        "validation_split": {
            "samples": len(y_val),
            "baseline_macro_f1": round(float(f1_score(y_val, val_base_preds, average="macro", zero_division=0)), 4),
            "baseline_accuracy": round(float(accuracy_score(y_val, val_base_preds)), 4),
            "ml_macro_f1": round(float(f1_score(y_val, val_ml_preds, average="macro", zero_division=0)), 4),
            "ml_accuracy": round(float(accuracy_score(y_val, val_ml_preds)), 4),
        },
        "unseen_merchant_split": {
            "samples": len(y_unseen),
            "baseline_macro_f1": round(float(f1_score(y_unseen, unseen_base_preds, average="macro", zero_division=0)), 4),
            "ml_macro_f1": round(float(f1_score(y_unseen, unseen_ml_preds, average="macro", zero_division=0)), 4),
            "ml_accuracy": round(float(accuracy_score(y_unseen, unseen_ml_preds)), 4),
        },
        "per_class_f1": per_class_f1,
        "top_unseen_confusions": [
            {"true": t, "predicted": p, "count": c} for (t, p), c in mistakes
        ],
    }

    ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)
    METRICS_PATH.write_text(json.dumps(metrics, indent=2), encoding="utf-8")

    # Retrain on the full synthetic pool so the app ships with the best fitted model.
    train_and_save_model(rows)
    return metrics


if __name__ == "__main__":
    results = run_evaluation()
    print(json.dumps(results, indent=2))
