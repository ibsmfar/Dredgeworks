#!/usr/bin/env python3
"""Compatibility entry point for core.readers.day_reader."""
# Keep direct scripts and PYTHONPATH=ml_pipeline imports working.
if __package__ in (None, ""):
    import sys as _sys
    from pathlib import Path as _Path
    _root = str(_Path(__file__).resolve().parents[2])
    if _root not in _sys.path:
        _sys.path.insert(0, _root)

from core.readers import day_reader as _shared

if __name__ == "__main__":
    raise SystemExit(_shared.main())
else:
    _sys = __import__("sys")
    _sys.modules[__name__] = _shared
