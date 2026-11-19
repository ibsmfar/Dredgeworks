#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import joblib
import numpy as np


def finite_clip(x: np.ndarray) -> np.ndarray:
    x = np.asarray(x, dtype=float).copy()
    x[np.isposinf(x)] = math.nan
    x[np.isneginf(x)] = math.nan
    return x


def parse_number(value: object) -> float:
    if value is None:
        return math.nan
    try:
        number = float(value)
    except (TypeError, ValueError):
        return math.nan
    return number if math.isfinite(number) else math.nan


def main() -> None:
    parser = argparse.ArgumentParser(description="Score one candidate JSON with a trained model.")
    parser.add_argument("--model", required=True)
    args = parser.parse_args()

    payload = json.load(sys.stdin)
    artifact = joblib.load(Path(args.model))
    features = payload.get("features", payload)
    feature_columns = artifact["feature_columns"]
    row = np.array([[parse_number(features.get(column)) for column in feature_columns]], dtype=float)
    score = float(artifact["model"].predict_proba(row)[0, 1])
    print(json.dumps({"score": score}))


if __name__ == "__main__":
    main()
