"""Explicit configuration; never source shell files or display credentials."""

from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
import json, os, stat

ROOT = Path(__file__).resolve().parents[2]
HOME = ROOT / "zeta"

# Bounded pilot defaults for the CLI; readiness still gates real signing.
PILOT_LIMITS = dict(
    slippage_bps=100, max_fee_lamports=10_000, max_setup_lamports=5_000_000
)
PILOT_MAX_ENTRY_SECONDS = 1200  # User-selected twenty-minute live entry window.


@dataclass(frozen=True)
class Settings:
    position_usd: float = 0.50
    cap_usd: float = 5.0
    max_positions: int = 10
    timeout_seconds: float = 300
    take_profit: float = 0.20
    stop_loss: float = -0.10
    max_signal_age_seconds: float = 1
    # Required explicitly for a live broker; no unlimited default.
    slippage_bps: int | None = None
    max_fee_lamports: int | None = None
    max_setup_lamports: int | None = None

    def __post_init__(self):
        if (self.position_usd, self.cap_usd, self.max_positions) not in (
            (0.5, 5.0, 10),
            (1.0, 23.0, 23),
        ):
            raise ValueError("Pilot capital contract changed")
        if self.slippage_bps is not None and not 0 < self.slippage_bps <= 1000:
            raise ValueError("Slippage must be finite and between 1 and 1000 bps")

    def require_live_limits(self):
        if any(
            type(v) is not int or v <= 0
            for v in (self.slippage_bps, self.max_fee_lamports, self.max_setup_lamports)
        ):
            raise ValueError(
                "Live execution needs explicit slippage, fee and setup limits"
            )


def env_file(path):
    """Parse assignments only. No interpolation, shell execution or logging values."""
    result = {}
    if not path.exists():
        return result
    for line in path.read_text().splitlines():
        line = line.strip()
        if line.startswith("export "):
            line = line[7:].strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        result[k.strip()] = v.strip().strip("\"'")
    return result


def api_key():
    values = {**env_file(ROOT / ".env"), **os.environ}
    for key in ("ZETA_HELIUS_API_KEY", "HELIUS_API_KEY"):
        if values.get(key):
            return values[key]
    for name in ("HELIUS_RPC_URL", "SOLANA_RPC_URL", "SOLANA_WSS_URL"):
        u = urlsplit(values.get(name, ""))
        if u.hostname and (
            u.hostname == "helius-rpc.com" or u.hostname.endswith(".helius-rpc.com")
        ):
            key = parse_qs(u.query).get("api-key", [""])[0]
            if key:
                return key
    raise ValueError(
        "Helius credential absent from explicit environment or repository .env"
    )


def wallet(path=None):
    from solders.keypair import Keypair

    p = Path(path or "~/.config/zeta/pilot-wallet.key").expanduser()
    if p.is_symlink() or p.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise ValueError("Wallet file must be private (chmod 600), not a symlink")
    text = p.read_text().strip()
    try:
        return (
            Keypair.from_bytes(bytes(json.loads(text)))
            if text.startswith("[")
            else Keypair.from_base58_string(text)
        )
    except Exception:
        raise ValueError(
            "Wallet key format invalid; expected base58 export or 64-byte JSON array"
        ) from None
