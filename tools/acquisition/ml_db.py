"""Compatibility imports for acquisition commands that run from ml_pipeline."""
import sys
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from core.ingestion.schema import SCHEMA, connect

__all__ = ["SCHEMA", "connect"]
