"""Preserved five-minute return-bucket target contract; no network model."""

HORIZON_SECONDS = 300
BUCKET_BOUNDARIES = (-0.20, -0.05, 0.05, 0.20)


def return_bucket(value: float) -> int:
    import math

    if not math.isfinite(value) or value < -1:
        raise ValueError("Invalid simple return")
    return sum(value >= boundary for boundary in BUCKET_BOUNDARIES)
