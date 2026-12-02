"""Shared corpus helpers; no experiment imports or acquisition on import.

HERE retains the historical Alpha artifact root for existing indexes/caches.
ARCHIVE is a path reference only. Calls that read it still require authorization.
"""

from collections import defaultdict
from datetime import datetime
import json
from pathlib import Path
import sys
import zstandard
from core.util.paths import REPOSITORY_ROOT
from core.decoding.quotes import WSOL_MINT, normalize_quote_mint
from core.decoding.pumpswap import transaction_events
from core.decoding.swaps import events
from .retained import transaction_signature
from .hsp3 import PREFIX, MAGIC, DIGEST_BYTES, decode_record
from .manifests import validate_existing

ROOT = REPOSITORY_ROOT
HERE = ROOT / "alpha"
ARCHIVE = Path("/Volumes/Seagate Backup Plus Drive/ML")


def helpers():
    return sys.modules[__name__]


def locate(day, windows, *, archive=None):
    archive = ARCHIVE if archive is None else archive
    selected_ids = {w["id"] for w in windows}
    locations = defaultdict(list)
    for policy in sorted({w["policy_version"] for w in windows}):
        manifest = validate_existing(
            archive, policy, datetime.fromisoformat(day).date(), deep=False
        )
        path = archive / "raw_day_shards" / policy / day / manifest["shard"]["file"]
        with path.open("rb") as f:
            offset = 0
            while offset < path.stat().st_size:
                f.seek(offset)
                magic, hs, ps = PREFIX.unpack(f.read(PREFIX.size))
                if magic != MAGIC or hs > 1_000_000 or ps > 512 * 1024**2:
                    raise ValueError("invalid HSP3 header")
                h = json.loads(f.read(hs))
                if h["window_id"] in selected_ids:
                    locations[h["window_id"]].append((h["page_ordinal"], path, offset))
                offset += PREFIX.size + hs + ps + DIGEST_BYTES
            if offset != path.stat().st_size:
                raise ValueError("shard size mismatch")
    return locations
