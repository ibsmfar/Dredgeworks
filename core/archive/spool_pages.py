"""Compatibility entry point for core.readers.spool_pages."""

import sys as _sys
from core.readers import spool_pages as _shared

_sys.modules[__name__] = _shared
