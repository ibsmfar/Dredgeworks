"""Compatibility entry point for core.readers.transactions."""

import sys as _sys
from core.readers import transactions as _shared

_sys.modules[__name__] = _shared
