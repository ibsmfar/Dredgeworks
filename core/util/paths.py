"""Repository root; construction performs no dataset or archive access."""

from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
