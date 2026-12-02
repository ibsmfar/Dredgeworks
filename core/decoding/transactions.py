"""Solana JSON v1 support. Unknown versions are errors, never empty activity."""

from typing import Any

MAX_TRANSACTION_VERSION = 1


def transaction_config(tx):
    message = tx["transaction"]["message"]
    version = tx.get("version", "legacy")
    config = message.get("transactionConfig")
    if config is not None:
        if version not in (1, "legacy"):
            raise ValueError("Inconsistent transaction version")
        if not isinstance(config, dict):
            raise ValueError("Invalid v1 config")
        for name in ("computeUnitLimit", "loadedAccountsDataSizeLimit"):
            if not isinstance(config.get(name), int) or config[name] <= 0:
                raise ValueError("Invalid v1 resource limit")
        # v1 priorityFee is TOTAL lamports, never micro-lamports per CU.
        fee = config.get("priorityFee")
        if fee is not None and (not isinstance(fee, int) or fee < 0):
            raise ValueError("Invalid v1 priority fee")
        return 1, config
    if version not in ("legacy", 0):
        raise ValueError("Unsupported or incomplete transaction version")
    return version, None


def normalize(tx):
    transaction_config(tx)
    message = tx["transaction"]["message"]
    keys = message["accountKeys"]
    accounts = [k["pubkey"] if isinstance(k, dict) else k for k in keys]
    # jsonParsed already expands lookup addresses; plain json does not.
    if not any(isinstance(k, dict) for k in keys):
        loaded = tx.get("meta", {}).get("loadedAddresses") or {}
        accounts += loaded.get("writable", []) + loaded.get("readonly", [])
    for group in [message.get("instructions", [])] + [
        g["instructions"] for g in (tx.get("meta", {}).get("innerInstructions") or [])
    ]:
        for ix in group:
            if "programId" not in ix:
                ix["programId"] = accounts[ix["programIdIndex"]]
    return tx


def transaction_signature(transaction: dict[str, Any]) -> str | None:
    signatures = transaction.get("transaction", {}).get("signatures") or []
    return str(signatures[0]) if signatures else transaction.get("signature")
