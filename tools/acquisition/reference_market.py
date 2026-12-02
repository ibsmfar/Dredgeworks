"""Compatibility imports for causal completed-candle reference prices."""
# Preserve standalone script and PYTHONPATH=ml_pipeline entry points.
if __package__ in (None, ""):
    from pathlib import Path as _Path
    import sys as _sys
    _root = str(_Path(__file__).resolve().parents[2])
    if _root not in _sys.path:
        _sys.path.insert(0, _root)

from core.prices.reference_market import (
    CausalReferenceSeries, CompletedCandle, load_reference_series,
)
