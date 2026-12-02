"""Jupiter V2 instruction construction and Helius RPC submission.

No network calls on import. Signed transaction is journaled before sending.
Confirmed post-balances are authoritative, never an RPC submission response.
"""

import asyncio, base64, math, time
from solders.pubkey import Pubkey
from solders.instruction import Instruction, AccountMeta
from solders.message import MessageV0, to_bytes_versioned
from solders.hash import Hash
from solders.transaction import VersionedTransaction
from solders.signature import Signature
from .order_validation import validate_order, associated
from solders.address_lookup_table_account import AddressLookupTableAccount
from solders.compute_budget import set_compute_unit_limit, set_compute_unit_price
from .market import WSOL
from .versions import normalize

JUPITER = "JUP6LkbZbjS1jKKwapdHNy74zcZ3tLUZoi5QNyVTaV4"
SYSTEM = "11111111111111111111111111111111"
TOKEN = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
TOKEN22 = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
ATA = "ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL"


class BuildError(ValueError):
    """Only static stages/types cross the diagnostic boundary, never provider text."""

    def __init__(self, stage, error):
        self.stage = stage
        self.error_type = type(error).__name__
        allowed = {
            "Cashback pool requires legacy instruction",
            "Insufficient inventory",
            "Pool mint mismatch",
            "Unsupported mint extension",
            "Pool identity changed",
            "Token account identity/state mismatch",
            "Setup exceeds ceiling",
            "Wrapped SOL cleanup failed",
            "Account program mismatch",
            "Account discriminator mismatch",
            "Required account missing",
            "Truncated account",
            "Pool trading disabled",
            "Invalid pool reserves",
            "Missing fee tiers",
            "Insufficient real reserves",
            "Invalid quote output",
            "Missing buyback recipient",
            "Dust minimum",
            "Transaction exceeds packet size",
            "Lookup table mapping mismatch",
            "Existing wrapped SOL account needs reconciliation before trading",
            "Swap simulation failed",
            "Fee exceeds ceiling",
            "Jupiter rejected request",
            "Jupiter transport failure",
            "Simulated token receipt below quote minimum",
            "Simulated SOL receipt below quote minimum",
            "Protected wallet reserve would be breached",
            "Simulated wallet debit exceeds reservation",
            "Pool preparation unavailable",
            "Prepared blockhash stale",
            "Rent preparation unavailable",
            "Prepared buy state stale",
            "Invalid order side",
            "Invalid order input",
        }
        message = str(error)
        self.reason = message if message in allowed else "unclassified"
        self.http_status = (
            int(message.rsplit(" ", 1)[-1])
            if message.startswith("Jupiter HTTP ")
            and message.rsplit(" ", 1)[-1].isdigit()
            else None
        )
        self.instruction_error = getattr(error, "instruction_error", None)
        super().__init__("Order build failed at " + stage + ": " + self.reason)


class Broker:
    def __init__(self, session, rpc, keypair, jupiter_key, settings):
        settings.require_live_limits()
        self.session, self.rpc, self.keypair, self.key, self.settings = (
            session,
            rpc,
            keypair,
            jupiter_key,
            settings,
        )
        self.owner = str(keypair.pubkey())

    async def request(self, path, params):
        try:
            async with self.session.get(
                "https://api.jup.ag/" + path,
                params=params,
                headers={"x-api-key": self.key},
            ) as r:
                if r.status != 200:
                    raise RuntimeError("Jupiter HTTP " + str(r.status))
                d = await r.json()
        except RuntimeError:
            raise
        except Exception:
            raise RuntimeError("Jupiter transport failure") from None
        if d.get("error"):
            raise RuntimeError("Jupiter rejected request")
        return d

    async def fx(self):
        d = await self.request("price/v3", {"ids": WSOL})
        p = float(d[WSOL]["usdPrice"])
        if not math.isfinite(p) or p <= 0:
            raise ValueError("Invalid SOL/USD")
        return p

    async def build_unsigned(self, p, side):
        stage = "construction"
        try:
            amount = p["cost_lamports"] if side == "buy" else p["tokens"]
            im, om = (WSOL, p["mint"]) if side == "buy" else (p["mint"], WSOL)
            stage = "quote"
            q = await self.request(
                "swap/v2/build",
                {
                    "inputMint": im,
                    "outputMint": om,
                    "amount": str(amount),
                    "taker": self.owner,
                    "slippageBps": str(self.settings.slippage_bps),
                    "onlyDirectRoutes": "true",
                },
            )
            stage = "validation"
            validate_order(
                q,
                self.owner,
                p["mint"],
                p["pool"],
                side,
                amount,
                self.settings.slippage_bps,
            )
            out = int(q["outAmount"])
            minimum = int(q["otherAmountThreshold"])
            ixs = (
                q.get("setupInstructions", [])
                + [q["swapInstruction"]]
                + [q["cleanupInstruction"]]
            )
            compiled = [
                Instruction(
                    Pubkey.from_string(ix["programId"]),
                    base64.b64decode(ix["data"], validate=True),
                    [
                        AccountMeta(
                            Pubkey.from_string(a["pubkey"]),
                            a["isSigner"],
                            a["isWritable"],
                        )
                        for a in ix["accounts"]
                    ],
                )
                for ix in ixs
            ]
            # Outgoing v0 remains supported. Read side separately accepts legacy/v0/v1.
            stage = "lookup_tables"
            alts = []
            for address, supplied in (
                q.get("addressesByLookupTableAddress") or {}
            ).items():
                account = (
                    await self.rpc.call(
                        "getAccountInfo",
                        [address, {"encoding": "base64", "commitment": "confirmed"}],
                    )
                )["value"]
                if (
                    not account
                    or account["owner"] != "AddressLookupTab1e1111111111111111111111111"
                ):
                    raise ValueError("Invalid lookup table")
                data = base64.b64decode(account["data"][0])
                if len(data) < 56 or (len(data) - 56) % 32:
                    raise ValueError("Malformed lookup table")
                actual = [
                    str(Pubkey.from_bytes(data[i : i + 32]))
                    for i in range(56, len(data), 32)
                ]
                if supplied != actual[: len(supplied)]:
                    raise ValueError("Lookup table mapping mismatch")
                alts.append(
                    AddressLookupTableAccount(
                        Pubkey.from_string(address),
                        [Pubkey.from_string(a) for a in supplied],
                    )
                )
            stage = "blockhash"
            block = await self.rpc.call(
                "getLatestBlockhash", [{"commitment": "confirmed"}]
            )
            height = block["value"]["lastValidBlockHeight"]
            limit = 1_400_000
            price = max(0, (self.settings.max_fee_lamports - 5000) * 1_000_000 // limit)
            msg = MessageV0.try_compile(
                self.keypair.pubkey(),
                [
                    set_compute_unit_limit(limit),
                    set_compute_unit_price(price),
                    *compiled,
                ],
                alts,
                Hash.from_string(block["value"]["blockhash"]),
            )
            stage = "fee"
            fee = (
                await self.rpc.call(
                    "getFeeForMessage",
                    [
                        base64.b64encode(to_bytes_versioned(msg)).decode(),
                        {"commitment": "confirmed"},
                    ],
                )
            )["value"]
            if fee is None or fee > self.settings.max_fee_lamports:
                raise ValueError("Fee exceeds ceiling")
            unsigned = VersionedTransaction.populate(msg, [Signature.default()])
            wire = base64.b64encode(bytes(unsigned)).decode()
            if len(bytes(unsigned)) > 1232:
                raise ValueError("Transaction exceeds packet size")
            destination = q["swapInstruction"]["accounts"][2]["pubkey"]
            wrapped = associated(self.owner, WSOL, TOKEN)
            stage = "accounts"
            before_accounts = (
                await self.rpc.call(
                    "getMultipleAccounts",
                    [
                        [self.owner, destination, wrapped],
                        {"encoding": "base64", "commitment": "processed"},
                    ],
                )
            )["value"]
            if before_accounts[2] is not None:
                raise ValueError(
                    "Existing wrapped SOL account needs reconciliation before trading"
                )
            before = before_accounts[0]["lamports"]
            stage = "simulation"
            sim = (
                await self.rpc.call(
                    "simulateTransaction",
                    [
                        wire,
                        {
                            "encoding": "base64",
                            "sigVerify": False,
                            "commitment": "processed",
                            "accounts": {
                                "encoding": "base64",
                                "addresses": [self.owner, destination],
                            },
                        },
                    ],
                )
            )["value"]
            if sim.get("err") is not None:
                error = ValueError("Swap simulation failed")
                details = (
                    sim["err"].get("InstructionError")
                    if isinstance(sim["err"], dict)
                    else None
                )
                if (
                    isinstance(details, list)
                    and len(details) == 2
                    and isinstance(details[0], int)
                    and isinstance(details[1], dict)
                    and isinstance(details[1].get("Custom"), int)
                ):
                    error.instruction_error = {
                        "index": details[0],
                        "custom_code": details[1]["Custom"],
                    }
                raise error
            stage = "simulation_checks"
            after = sim["accounts"][0]["lamports"]
            received = None
            if side == "buy":

                def token_amount(account):
                    if account is None:
                        return 0
                    data = base64.b64decode(account["data"][0])
                    if (
                        len(data) < 72
                        or str(Pubkey.from_bytes(data[:32])) != om
                        or str(Pubkey.from_bytes(data[32:64])) != self.owner
                    ):
                        raise ValueError("Simulated destination account mismatch")
                    return int.from_bytes(data[64:72], "little")

                received = token_amount(sim["accounts"][1]) - token_amount(
                    before_accounts[1]
                )
                if received < minimum:
                    raise ValueError("Simulated token receipt below quote minimum")
            setup = max(0, before - after - amount - fee) if side == "buy" else 0
            if side == "sell" and after - before + fee < minimum:
                raise ValueError("Simulated SOL receipt below quote minimum")
            max_debit = (
                (amount if side == "buy" else 0)
                + fee
                + self.settings.max_setup_lamports
            )
            if before - after > max_debit:
                raise ValueError("Simulated wallet debit exceeds reservation")
            if after < p["protected_lamports"]:
                raise ValueError("Protected wallet reserve would be breached")
            return {
                "message": msg,
                "wire": wire,
                "last_valid_height": height,
                "simulation": {
                    "fee_lamports": fee,
                    "wallet_debit_lamports": before - after,
                    "units_consumed": sim.get("unitsConsumed"),
                    "received_tokens": received,
                    "setup_lamports": setup,
                },
                "quote": {
                    "input_mint": im,
                    "output_mint": om,
                    "input_amount": amount,
                    "expected_output": out,
                    "minimum_output": minimum,
                    "fee_lamports": fee,
                    "created_at": time.time(),
                    "route": q.get("routePlan", []),
                },
            }
        except Exception as error:
            raise BuildError(stage, error) from None

    async def build(self, p, side):
        built = await self.build_unsigned(p, side)
        signed = VersionedTransaction(built.pop("message"), [self.keypair])
        built["signature"] = str(signed.signatures[0])
        built["wire"] = base64.b64encode(bytes(signed)).decode()
        return built

    async def submit(self, wire):
        # Builders validate and explicitly simulate before signing. Do not run
        # that simulation again at submission (including exact-byte retries).
        # Receipts, not RPC acceptance, remain authoritative for fills.
        return await self.rpc.call(
            "sendTransaction",
            [wire, {"encoding": "base64", "skipPreflight": True, "maxRetries": 0}],
        )

    async def rebroadcast(self, attempt):
        # The exact journaled bytes/signature only; never rebuild here.
        status = (
            await self.rpc.call(
                "getSignatureStatuses",
                [[attempt["signature"]], {"searchTransactionHistory": True}],
            )
        )["value"][0]
        if status is not None:
            return "seen"
        height = await self.rpc.call("getBlockHeight", [{"commitment": "processed"}])
        if height > attempt["last_valid_height"]:
            return "past_valid_height"
        returned = await self.submit(attempt["wire"])
        if returned != attempt["signature"]:
            raise ValueError("Signature mismatch")
        return "sent"

    async def resolve(self, attempt):
        sig = attempt["signature"]
        st = (
            await self.rpc.call(
                "getSignatureStatuses", [[sig], {"searchTransactionHistory": True}]
            )
        )["value"][0]
        if st and st.get("confirmationStatus") in ("confirmed", "finalized"):
            tx = await self.rpc.transaction(sig)
            if tx is not None:
                return ("transaction", tx)
        if st is None:
            height = await self.rpc.call(
                "getBlockHeight", [{"commitment": "finalized"}]
            )
            if height > attempt["last_valid_height"]:
                # Recheck history after finalized expiry before releasing funds.
                again = (
                    await self.rpc.call(
                        "getSignatureStatuses",
                        [[sig], {"searchTransactionHistory": True}],
                    )
                )["value"][0]
                if again is None:
                    return ("expired", None)
        return ("unknown", None)


def actual_fill(tx, owner, mint, side):
    tx = normalize(tx)
    meta = tx["meta"]
    keys = [
        x["pubkey"] if isinstance(x, dict) else x
        for x in tx["transaction"]["message"]["accountKeys"]
    ]
    idx = keys.index(owner)
    fee = int(meta["fee"])
    if meta.get("err") is not None:
        return {"failed": True, "fee": fee}

    def tokens(field):
        return sum(
            int(b["uiTokenAmount"]["amount"])
            for b in meta.get(field, [])
            if b.get("owner") == owner and b["mint"] == mint
        )

    delta = tokens("postTokenBalances") - tokens("preTokenBalances")
    # Newly created accounts retain rent; subtract from spend, not trading PnL.
    setup = sum(
        post
        for i, (pre, post) in enumerate(zip(meta["preBalances"], meta["postBalances"]))
        if pre == 0 and post > 0 and i != idx
    )
    # A reclaimed account deposit must be recorded explicitly, not treated as swap proceeds.
    refund = sum(
        pre
        for i, (pre, post) in enumerate(zip(meta["preBalances"], meta["postBalances"]))
        if pre > 0 and post == 0 and i != idx
    )
    wallet_delta = meta["postBalances"][idx] - meta["preBalances"][idx]
    if refund:
        raise ValueError("Account refund requires explicit deposit reconciliation")
    quote = (
        (-wallet_delta - fee - setup) if side == "buy" else (wallet_delta + fee + setup)
    )
    if (side == "buy" and delta <= 0) or (side == "sell" and delta >= 0) or quote < 0:
        raise ValueError("Unexpected wallet fill deltas")
    return {
        "failed": False,
        "tokens": abs(delta),
        "quote_lamports": quote,
        "fee": fee,
        "setup": setup,
        "at": tx.get("blockTime"),
    }
