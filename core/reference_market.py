"""Compatibility alias for core.prices.reference_market."""

import sys as _sys
from importlib import import_module as _import_module

_sys.modules[__name__] = _import_module("core.prices.reference_market")
