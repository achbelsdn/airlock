"""Airlock Layer 2 - calibrated semantic classifier (trained ML)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

MODEL_PATH = Path(__file__).resolve().parent / "model" / "classifier.joblib"
METRICS_PATH = Path(__file__).resolve().parent / "model" / "metrics.json"


class Classifier:
    """Probability that a piece of text contains an instruction aimed at the model.

    The model is a TF-IDF (word 1-2 + char_wb 3-5) linear SVM with sigmoid
    calibration, trained on 10k labelled examples from three public datasets plus
    an Airlock synthetic indirect-injection corpus (see docs/MODEL_CARD.md).
    """

    def __init__(self, path: Path | str | None = None, threshold: float | None = None):
        import joblib

        bundle = joblib.load(path or MODEL_PATH)
        self.pipeline = bundle["pipeline"]
        self.threshold = float(bundle["threshold"] if threshold is None else threshold)
        self.name = bundle.get("name", "linear")

    @staticmethod
    def metrics() -> dict[str, Any]:
        if METRICS_PATH.exists():
            return json.loads(METRICS_PATH.read_text())
        return {}

    def predict(self, text: str) -> float:
        if not text or not text.strip():
            return 0.0
        return float(self.pipeline.predict_proba([text[:20000]])[0][1])

    def predict_many(self, texts: list[str]) -> list[float]:
        texts = [t[:20000] for t in texts if t and t.strip()]
        if not texts:
            return []
        return [float(p) for p in self.pipeline.predict_proba(texts)[:, 1]]
