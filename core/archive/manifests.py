"""Compatibility entry point for core.readers.manifests."""

import sys as _sys
from core.readers import manifests as _shared

_sys.modules[__name__] = _shared
