"""Strict direct-token donation recognition, separate from swap events."""


def direct_base_donation(tx, coin):
    """Prove a single external SPL-token transfer into the base vault, not a swap.

    No CPI, other state-changing instruction, or pool authority use is accepted. Exact integer
    pre/post balance deltas must reconcile the parsed transfer amount.
    """
    message = tx.get("transaction", {}).get("message", {})
    instructions = message.get("instructions", [])
    # Account-free compute-budget settings cannot mutate token/pool state.
    instructions = [
        ix
        for ix in instructions
        if not (
            ix.get("programId") == "ComputeBudget111111111111111111111111111111"
            and ix.get("accounts") == []
        )
    ]
    if len(instructions) != 1 or tx["meta"].get("innerInstructions"):
        return None
    ix = instructions[0]
    if ix.get("programId") not in (
        "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA",
        "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb",
    ):
        return None
    parsed = ix.get("parsed", {})
    if parsed.get("type") not in ("transfer", "transferChecked"):
        return None
    info = parsed.get("info", {})
    checked = parsed.get("type") == "transferChecked"
    try:
        amount = int(info["tokenAmount"]["amount"] if checked else info["amount"])
    except (KeyError, ValueError, TypeError):
        return None
    if amount <= 0:
        return None
    keys = [
        k["pubkey"] if isinstance(k, dict) else k
        for k in message.get("accountKeys", [])
    ]
    pre = {b["accountIndex"]: b for b in tx["meta"].get("preTokenBalances", [])}
    post = {b["accountIndex"]: b for b in tx["meta"].get("postTokenBalances", [])}
    if pre.keys() != post.keys():
        return None
    changed = {}
    for i, b in pre.items():
        a = post[i]
        if (
            b["mint"] != a["mint"]
            or b.get("owner") != a.get("owner")
            or b["uiTokenAmount"]["decimals"] != a["uiTokenAmount"]["decimals"]
        ):
            return None
        delta = int(a["uiTokenAmount"]["amount"]) - int(b["uiTokenAmount"]["amount"])
        if delta:
            changed[keys[i]] = (b, delta)
    if set(changed) != {info.get("source"), info.get("destination")}:
        return None
    src, ds = changed[info["source"]]
    dest, dd = changed[info["destination"]]
    if checked and (
        info.get("mint") != coin["mint"]
        or info.get("tokenAmount", {}).get("decimals")
        != dest["uiTokenAmount"]["decimals"]
    ):
        return None
    if (
        src["mint"] != coin["mint"]
        or dest["mint"] != coin["mint"]
        or src.get("owner") == coin["pool"]
        or dest.get("owner") != coin["pool"]
    ):
        return None
    if (
        ds != -amount
        or dd != amount
        or info.get("authority") == coin["pool"]
        or info.get("multisigAuthority") == coin["pool"]
        or coin["pool"] in info.get("signers", [])
    ):
        return None
    return dict(
        signature=tx["transaction"]["signatures"][0],
        raw_base_amount=amount,
        decimals=dest["uiTokenAmount"]["decimals"],
        reason="verified_direct_base_donation_without_swap",
    )
