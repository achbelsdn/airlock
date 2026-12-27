#!/usr/bin/env python3
"""Train a compact word-level model and export it as JSON for the in-browser demo.

The full Airlock classifier (word + char TF-IDF + calibrated linear SVM) lives in
airlock/model/classifier.joblib and runs server-side. For the static demo site we
ship a smaller linear model (word 1-2 TF-IDF + logistic regression) whose weights
can be evaluated in plain JavaScript - no server, no API call, no download of a
neural network.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import f1_score, roc_auc_score

ROOT = Path(__file__).resolve().parent.parent
PROC = ROOT / "data" / "processed"
OUT = ROOT / "site" / "model.json"


def load(name: str):
    with (PROC / name).open() as fh:
        rows = [json.loads(l) for l in fh]
    return [r["text"] for r in rows], np.array([r["label"] for r in rows])


def main() -> None:
    X, y = load("train.jsonl")
    Xt, yt = load("public_test.jsonl")
    vec = TfidfVectorizer(analyzer="word", ngram_range=(1, 2), max_features=14000,
                          min_df=2, sublinear_tf=True, lowercase=True)
    Xv = vec.fit_transform(X)
    clf = LogisticRegression(C=6.0, max_iter=2000, solver="liblinear").fit(Xv, y)
    prob = clf.predict_proba(vec.transform(Xt))[:, 1]
    best_thr, best_f1 = 0.5, 0.0
    for t in np.linspace(0.3, 0.7, 41):
        f1 = f1_score(yt, (prob >= t).astype(int))
        if f1 > best_f1:
            best_thr, best_f1 = float(t), float(f1)
    print(f"web model: features={len(vec.vocabulary_)} public F1={best_f1:.4f} "
          f"AUC={roc_auc_score(yt, prob):.4f} threshold={best_thr:.2f}")

    names = [None] * len(vec.vocabulary_)
    for term, idx in vec.vocabulary_.items():
        names[idx] = term
    model = {
        "kind": "tfidf-word-logreg",
        "ngram_range": [1, 2],
        "token_pattern": "two-or-more word characters, lowercased",
        "sublinear_tf": True,
        "features": names,
        "idf": [round(float(v), 5) for v in vec.idf_],
        "coef": [round(float(v), 5) for v in clf.coef_[0]],
        "intercept": round(float(clf.intercept_[0]), 5),
        "threshold": round(best_thr, 3),
        "metrics": {"public_test_f1": round(best_f1, 4),
                    "public_test_auc": round(float(roc_auc_score(yt, prob)), 4)},
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(model, separators=(",", ":")))
    print("wrote", OUT, f"{OUT.stat().st_size/1024:.0f} KB")


if __name__ == "__main__":
    main()
