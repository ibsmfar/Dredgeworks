"""Compatibility entry point for core.readers.hsp3."""

import sys as _sys
from core.readers import hsp3 as _shared

_sys.modules[__name__] = _shared
