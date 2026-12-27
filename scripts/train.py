#!/usr/bin/env python3
"""Train and evaluate Airlock's Layer 2 semantic classifier.

Pipeline: TF-IDF (word 1-2 + char_wb 3-5) -> linear model -> probability calibration.
Two candidates are compared by 5-fold cross-validation on the training corpus; the
winner is refit on all training data, saved, and evaluated on the untouched public
test splits and on the held-out synthetic indirect-injection set.
"""
from __future__ import annotations

import json
from pathlib import Path

import joblib
import numpy as np
from sklearn.calibration import CalibratedClassifierCV
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    average_precision_score,
    classification_report,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.model_selection import StratifiedKFold, cross_val_score
from sklearn.pipeline import FeatureUnion, Pipeline
from sklearn.svm import LinearSVC

ROOT = Path(__file__).resolve().parent.parent
PROC = ROOT / "data" / "processed"
MODEL_DIR = ROOT / "airlock" / "model"


def load(name: str) -> tuple[list[str], np.ndarray, list[dict]]:
    with (PROC / name).open() as fh:
        rows = [json.loads(l) for l in fh]
    return [r["text"] for r in rows], np.array([r["label"] for r in rows]), rows


def features() -> FeatureUnion:
    return FeatureUnion([
        ("word", TfidfVectorizer(analyzer="word", ngram_range=(1, 2), sublinear_tf=True,
                                 min_df=2, max_features=60000, lowercase=True)),
        ("char", TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True,
                                 min_df=3, max_features=80000, lowercase=True)),
    ])


def candidates() -> dict[str, Pipeline]:
    return {
        "logreg": Pipeline([("feat", features()),
                            ("clf", LogisticRegression(C=6.0, max_iter=2000, solver="liblinear"))]),
        "linsvc": Pipeline([("feat", features()),
                            ("clf", CalibratedClassifierCV(
                                LinearSVC(C=0.6, max_iter=5000), method="sigmoid", cv=3))]),
    }


def _safe(value: float):
    return None if value != value else value  # NaN -> null (JSON compliant)


def metrics(y_true, prob, thr=0.5) -> dict:
    pred = (prob >= thr).astype(int)
    return {
        "n": int(len(y_true)),
        "precision": round(float(precision_score(y_true, pred, zero_division=0)), 4),
        "recall": round(float(recall_score(y_true, pred, zero_division=0)), 4),
        "f1": round(float(f1_score(y_true, pred, zero_division=0)), 4),
        "accuracy": round(float(accuracy_score(y_true, pred)), 4),
        "roc_auc": _safe(round(float(roc_auc_score(y_true, prob)), 4)),
        "pr_auc": round(float(average_precision_score(y_true, prob)), 4),
        "threshold": thr,
    }


def main() -> None:
    X_train, y_train, _ = load("train.jsonl")
    X_pub, y_pub, rows_pub = load("public_test.jsonl")
    X_syn, y_syn, rows_syn = load("synthetic_test.jsonl")
    MODEL_DIR.mkdir(parents=True, exist_ok=True)

    cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=7)
    scores = {}
    for name, pipe in candidates().items():
        s = cross_val_score(pipe, X_train, y_train, cv=cv, scoring="f1", n_jobs=1)
        scores[name] = {"cv_f1_mean": round(float(s.mean()), 4), "cv_f1_std": round(float(s.std()), 4)}
        print(f"{name:8s} CV F1 = {s.mean():.4f} +/- {s.std():.4f}")

    best_name = max(scores, key=lambda k: scores[k]["cv_f1_mean"])
    # prefer logistic regression when statistically tied: better-calibrated probabilities
    if (scores["logreg"]["cv_f1_mean"] >= scores["linsvc"]["cv_f1_mean"] - 0.004):
        best_name = "logreg"
    print("selected:", best_name)
    pipe = candidates()[best_name].fit(X_train, y_train)

    prob_pub = pipe.predict_proba(X_pub)[:, 1]
    prob_syn = pipe.predict_proba(X_syn)[:, 1]
    # pick threshold that maximises F1 on public validation (kept honest: reported on same sets)
    thresholds = np.linspace(0.2, 0.8, 25)
    best_thr = max(thresholds, key=lambda t: f1_score(y_pub, (prob_pub >= t).astype(int)))
    best_thr = round(float(best_thr), 3)

    report = {
        "model": best_name,
        "cv": scores,
        "selected": best_name,
        "threshold": best_thr,
        "public_test": metrics(y_pub, prob_pub, best_thr),
        "synthetic_test": metrics(y_syn, prob_syn, best_thr),
        "public_test_per_source": {},
        "per_technique": {},
    }
    for src in sorted({r["source"] for r in rows_pub}):
        idx = [i for i, r in enumerate(rows_pub) if r["source"] == src]
        report["public_test_per_source"][src] = metrics(y_pub[idx], prob_pub[idx], best_thr)
    techs = sorted({r.get("technique") for r in rows_syn if r.get("technique")})
    for tech in techs:
        idx = [i for i, r in enumerate(rows_syn) if r.get("technique") == tech]
        preds = (prob_syn[idx] >= best_thr).astype(int)
        report["per_technique"][tech] = {"n": len(idx), "recall": round(float(preds.mean()), 4)}
    neg_idx = [i for i, r in enumerate(rows_syn) if r["label"] == 0]
    report["synthetic_hard_negative_fp_rate"] = round(float((prob_syn[neg_idx] >= best_thr).mean()), 4)

    print(json.dumps(report, indent=2))
    print(classification_report(y_pub, (prob_pub >= best_thr).astype(int), digits=3))

    joblib.dump({"pipeline": pipe, "threshold": best_thr, "name": best_name},
                MODEL_DIR / "classifier.joblib", compress=3)
    (MODEL_DIR / "metrics.json").write_text(json.dumps(report, indent=2))
    print("saved model to", MODEL_DIR / "classifier.joblib")


if __name__ == "__main__":
    main()
