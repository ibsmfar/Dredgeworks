"""Compatibility entry point for core.readers.source."""

import sys as _sys
from core.readers import source as _shared

if __name__ == "__main__":
    raise SystemExit(_shared.main())
else:
    _sys.modules[__name__] = _shared
