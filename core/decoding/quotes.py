"""Canonical SOL quote identities, with the historical discovery sentinel."""

WSOL_MINT = "So11111111111111111111111111111111111111112"
NATIVE_SOL_SENTINEL = "11111111111111111111111111111111"


def normalize_quote_mint(quote_mint: str) -> str:
    """Map the discovery-layer native-SOL sentinel to its token-balance mint."""
    return WSOL_MINT if quote_mint == NATIVE_SOL_SENTINEL else quote_mint
