"""Compatibility entry point for core.readers.retained."""

import sys as _sys
from core.readers import retained as _shared

_sys.modules[__name__] = _shared
