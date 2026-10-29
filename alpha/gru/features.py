"""Compatibility interface for shared tracked input preparation."""
import sys as _sys
from core.ml import tracked_features as _shared
_sys.modules[__name__] = _shared
