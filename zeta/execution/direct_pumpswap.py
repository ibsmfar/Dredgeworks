"""Local PumpSwap v2 exact-input construction. No quote/router API.

Pinned IDL from pump-rust-client 0.2.0; integer quote math follows its AMM
helpers. The inherited transport signs only after unsigned simulation checks.
"""

import asyncio, base64, json, math, struct, time
from pathlib import Path
from solders.pubkey import Pubkey
from solders.instruction import Instruction, AccountMeta
from solders.message import MessageV0, to_bytes_versioned
from solders.hash import Hash
from solders.signature import Signature
from solders.transaction import VersionedTransaction
from solders.compute_budget import set_compute_unit_limit, set_compute_unit_price
from solders.system_program import transfer, TransferParams
from .broker import Broker, BuildError, TOKEN, TOKEN22, SYSTEM, ATA
from .order_validation import associated
from .market import PROGRAM, WSOL, PUMP

FEE_PROGRAM = "pfeeUxB6jkeY1Hxd7CsFCAjcbHA9rWtchMGdZ6VojVZ"
IDL = json.loads(Path(__file__).with_name("direct_pumpswap_idl.json").read_text())
TYPES = {x["name"]: x["type"] for x in IDL["types"]}


def key(x):
    return Pubkey.from_string(x)


def pda(seed, *parts, program=PROGRAM):
    return str(
        Pubkey.find_program_address(
            [seed, *[bytes(key(x)) for x in parts]], key(program)
        )[0]
    )


GLOBAL = pda(b"global_config")
FEES = pda(b"fee_config", PROGRAM, program=FEE_PROGRAM)


def raw(account):
    if not account:
        raise ValueError("Required account missing")
    return base64.b64decode(account["data"][0], validate=True)


class Reader:
    def __init__(self, data):
        self.data = data
        self.at = 0

    def take(self, n):
        result = self.data[self.at : self.at + n]
        self.at += n
        if len(result) != n:
            raise ValueError("Truncated account")
        return result

    def read(self, t):
        if t == "pubkey":
            return str(Pubkey.from_bytes(self.take(32)))
        if t == "bool":
            v = self.take(1)[0]
            if v > 1:
                raise ValueError("Invalid bool")
            return bool(v)
        if isinstance(t, str) and t in ("u8", "u16", "u32", "u64", "u128", "i128"):
            return int.from_bytes(
                self.take(int(t[1:]) // 8), "little", signed=t[0] == "i"
            )
        if isinstance(t, dict):
            if "defined" in t:
                return self.record(t["defined"]["name"])
            if "array" in t:
                return [self.read(t["array"][0]) for _ in range(t["array"][1])]
            if "vec" in t:
                n = self.read("u32")
                if n > 256:
                    raise ValueError("Oversized account vector")
                return [self.read(t["vec"]) for _ in range(n)]
        raise ValueError("Unsupported IDL type")

    def record(self, name):
        return {f["name"]: self.read(f["type"]) for f in TYPES[name]["fields"]}


def decode(account, name, owner):
    if not account or account["owner"] != owner:
        raise ValueError("Account program mismatch")
    r = Reader(raw(account))
    disc = next(x["discriminator"] for x in IDL["accounts"] if x["name"] == name)
    if r.take(8) != bytes(disc):
        raise ValueError("Account discriminator mismatch")
    return r.record(name)


def token(account, mint, owner, program):
    b = raw(account)
    if (
        account["owner"] != program
        or len(b) < 165
        or str(Pubkey.from_bytes(b[:32])) != mint
        or str(Pubkey.from_bytes(b[32:64])) != owner
        or b[108] != 1
    ):
        raise ValueError("Token account identity/state mismatch")
    return int.from_bytes(b[64:72], "little")


def mint_supply(account):
    b = raw(account)
    if account["owner"] not in (TOKEN, TOKEN22) or len(b) < 82 or b[45] != 1:
        raise ValueError("Unsupported mint")
    if account["owner"] == TOKEN22 and len(b) > 82:
        if len(b) < 166 or b[165] != 1:
            raise ValueError("Invalid mint extensions")
        offset = 166
        while offset + 4 <= len(b):
            kind, size = struct.unpack_from("<HH", b, offset)
            offset += 4
            if kind == 0 and size == 0:
                break
            if kind not in (18, 19, 20, 21, 22, 23) or offset + size > len(b):
                raise ValueError("Unsupported mint extension")
            offset += size
    return int.from_bytes(b[36:44], "little")


def effective_rates(pool, global_config, fees, base, physical_quote, supply):
    """Shared fee selection for the builder and corrected policy adapter."""
    reserve = physical_quote + pool["virtual_quote_reserves"]
    if base <= 0 or not 0 < reserve < 2**64:
        raise ValueError("Invalid pool reserves")
    canonical = (
        pda(b"pool-authority", pool["base_mint"], program=PUMP) == pool["creator"]
    )
    rates = fees["flat_fees"]
    if canonical:
        tiers = fees["fee_tiers"]
        if not tiers:
            raise ValueError("Missing fee tiers")
        cap = reserve * (10**15 if pool["is_mayhem_mode"] else supply) // base
        rates = tiers[0]["fees"]
        for tier in tiers:
            if cap >= tier["market_cap_lamports_threshold"]:
                rates = tier["fees"]
    lp, protocol, creator = (
        rates[k] for k in ("lp_fee_bps", "protocol_fee_bps", "creator_fee_bps")
    )
    if global_config["creator_fee_configurable"] and pool["creator_fee_bps"]:
        creator = pool["creator_fee_bps"]
    if pool["coin_creator"] == SYSTEM:
        creator = 0
    rates = (lp, protocol, creator)
    if any(x < 0 or x > 10000 for x in rates):
        raise ValueError("Invalid fee rate")
    return rates


def quote(pool, global_config, fees, base, physical_quote, supply, amount, side):
    if side not in ("buy", "sell") or not 0 < amount < 2**64:
        raise ValueError("Invalid order input")
    if global_config["disable_flags"] & (1 << (3 if side == "buy" else 4)):
        raise ValueError("Pool trading disabled")
    rates = effective_rates(pool, global_config, fees, base, physical_quote, supply)
    lp, protocol, creator = rates
    reserve = physical_quote + pool["virtual_quote_reserves"]
    fee = lambda n, bps: (n * bps + 9999) // 10000
    if side == "buy":
        net = amount * 10000 // (10000 + sum(rates))
        net -= max(0, net + sum(fee(net, b) for b in rates) - amount)
        if net <= 1:
            raise ValueError("Dust trade")
        result = base * (net - 1) // (reserve + net - 1)
    else:
        output = reserve * amount // (base + amount)
        if physical_quote - pool["protocol_fees"] - pool["creator_fees"] < output - fee(
            output, lp
        ):
            raise ValueError("Insufficient real reserves")
        result = output - sum(fee(output, b) for b in rates)
    if not (0 <= result < 2**64) or (side == "buy" and result == 0):
        raise ValueError("Invalid quote output")
    return result


def ata_instruction(user, mint, program):
    ata = associated(user, mint, program)
    return Instruction(
        key(ATA),
        b"\x01",
        [
            AccountMeta(key(x), sign, writable)
            for x, sign, writable in [
                (user, True, True),
                (ata, False, True),
                (user, False, False),
                (mint, False, False),
                (SYSTEM, False, False),
                (program, False, False),
            ]
        ],
    )


def swap_instruction(
    pool_address, pool, user, base_program, recipient, side, amount, minimum
):
    name = "buy_exact_quote_in_v2" if side == "buy" else "sell_v2"
    spec = next(x for x in IDL["instructions"] if x["name"] == name)
    values = dict(
        pool=pool_address,
        user=user,
        global_config=GLOBAL,
        base_mint=pool["base_mint"],
        quote_mint=WSOL,
        user_base_token_account=associated(user, pool["base_mint"], base_program),
        user_quote_token_account=associated(user, WSOL, TOKEN),
        pool_base_token_account=pool["pool_base_token_account"],
        pool_quote_token_account=pool["pool_quote_token_account"],
        base_token_program=base_program,
        quote_token_program=TOKEN,
        system_program=SYSTEM,
        user_volume_accumulator=pda(b"user_volume_accumulator", user),
        fee_config=FEES,
        buyback_fee_recipient=associated(recipient, WSOL, TOKEN),
        event_authority=pda(b"__event_authority"),
        program=PROGRAM,
    )
    return Instruction(
        key(PROGRAM),
        bytes(spec["discriminator"]) + struct.pack("<QQ", amount, minimum),
        [
            AccountMeta(
                key(values[a["name"]]), a.get("signer", False), a.get("writable", False)
            )
            for a in spec["accounts"]
        ],
    )


class DirectPumpSwapBroker(Broker):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.pool_identities = {}

    async def pool_identity(self, address):
        # Cache discovery only. Every order re-reads the pool and checks its
        # identity alongside fresh reserves/configuration before construction.
        if address not in self.pool_identities:
            account = (await self.accounts([address]))["value"][0]
            self.pool_identities[address] = decode(account, "Pool", PROGRAM)
        return self.pool_identities[address]

    async def fx(self):
        try:
            async with self.session.get(
                "https://api.coinbase.com/v2/prices/SOL-USD/spot"
            ) as response:
                if response.status != 200:
                    raise ValueError("Price unavailable")
                d = (await response.json())["data"]
                if d["base"] != "SOL" or d["currency"] != "USD":
                    raise ValueError("Price currency mismatch")
                price = float(d["amount"])
                if not math.isfinite(price) or price <= 0:
                    raise ValueError("Invalid price")
                return price
        except Exception:
            raise RuntimeError("SOL/USD price unavailable") from None

    async def accounts(self, addresses):
        return await self.rpc.call(
            "getMultipleAccounts",
            [addresses, {"encoding": "base64", "commitment": "processed"}],
        )

    async def build_unsigned(self, p, side):
        stage = "pool_accounts"
        block_task = asyncio.create_task(
            self.rpc.call("getLatestBlockhash", [{"commitment": "confirmed"}])
        )
        try:
            pool = await self.pool_identity(p["pool"])
            if pool["base_mint"] != p["mint"] or pool["quote_mint"] != WSOL:
                raise ValueError("Pool mint mismatch")
            if pool["is_cashback_coin"]:
                raise ValueError("Cashback pool requires legacy instruction")
            # Second batch reads reserves and mutable pricing fields in one bank snapshot.
            names = [
                p["pool"],
                GLOBAL,
                FEES,
                p["mint"],
                pool["pool_base_token_account"],
                pool["pool_quote_token_account"],
                self.owner,
            ]
            batch = await self.accounts(names)
            accounts = batch["value"]
            pool2 = decode(accounts[0], "Pool", PROGRAM)
            for field in (
                "base_mint",
                "quote_mint",
                "pool_base_token_account",
                "pool_quote_token_account",
            ):
                if pool[field] != pool2[field]:
                    raise ValueError("Pool identity changed")
            if pool2["is_cashback_coin"]:
                raise ValueError("Cashback pool requires legacy instruction")
            pool = pool2
            g = decode(accounts[1], "GlobalConfig", PROGRAM)
            f = decode(accounts[2], "FeeConfig", FEE_PROGRAM)
            mint = accounts[3]
            supply = mint_supply(mint)
            base_program = mint["owner"]
            base = token(accounts[4], p["mint"], p["pool"], base_program)
            physical = token(accounts[5], WSOL, p["pool"], TOKEN)
            amount = p["cost_lamports"] if side == "buy" else p["tokens"]
            expected = quote(pool, g, f, base, physical, supply, amount, side)
            # User decision: exits accept any proceeds, including zero. Entry protection stays finite.
            minimum = (
                0
                if side == "sell"
                else expected * (10000 - self.settings.slippage_bps) // 10000
            )
            if side == "buy" and minimum <= 0:
                raise ValueError("Dust minimum")
            recipient = next(
                (a for a in g["buyback_fee_recipients"] if a != SYSTEM), None
            )
            if recipient is None:
                raise ValueError("Missing buyback recipient")
            destination = associated(self.owner, p["mint"], base_program)
            wrapped = associated(self.owner, WSOL, TOKEN)
            volume = pda(b"user_volume_accumulator", self.owner)
            prepared = await asyncio.gather(
                self.accounts(
                    [
                        self.owner,
                        destination,
                        wrapped,
                        associated(recipient, WSOL, TOKEN),
                        volume,
                    ]
                ),
                block_task,
                return_exceptions=True,
            )
            for result in prepared:
                if isinstance(result, BaseException):
                    raise result
            aux = prepared[0]["value"]
            block = prepared[1]["value"]
            if aux[2] is not None:
                raise ValueError(
                    "Existing wrapped SOL account needs reconciliation before trading"
                )
            token(aux[3], WSOL, recipient, TOKEN)
            if aux[1] is not None:
                token(aux[1], p["mint"], self.owner, base_program)
            if side == "sell" and (
                aux[1] is None
                or token(aux[1], p["mint"], self.owner, base_program) < amount
            ):
                raise ValueError("Insufficient inventory")
            before = aux[0]["lamports"]
            stage = "construction"
            ixs = [ata_instruction(self.owner, WSOL, TOKEN)]
            if side == "buy":
                ixs.append(ata_instruction(self.owner, p["mint"], base_program))
                ixs.append(
                    transfer(
                        TransferParams(
                            from_pubkey=key(self.owner),
                            to_pubkey=key(wrapped),
                            lamports=amount,
                        )
                    )
                )
                ixs.append(
                    Instruction(
                        key(TOKEN), b"\x11", [AccountMeta(key(wrapped), False, True)]
                    )
                )
            ixs.append(
                swap_instruction(
                    p["pool"],
                    pool,
                    self.owner,
                    base_program,
                    recipient,
                    side,
                    amount,
                    minimum,
                )
            )
            ixs.append(
                Instruction(
                    key(TOKEN),
                    b"\x09",
                    [
                        AccountMeta(key(wrapped), False, True),
                        AccountMeta(key(self.owner), False, True),
                        AccountMeta(key(self.owner), True, False),
                    ],
                )
            )
            # Distinct lots with equal amounts must never share a transaction signature.
            if p.get("id"):
                ixs.append(
                    Instruction(
                        key("MemoSq4gqABAXKb96qnH8TysNcWxMyWCqXgDLGmfcHr"),
                        (p["id"] + ":" + side + ":" + str(time.time_ns())).encode(),
                        [],
                    )
                )
            limit = 1_400_000
            price = max(0, (self.settings.max_fee_lamports - 5000) * 1_000_000 // limit)
            msg = MessageV0.try_compile(
                key(self.owner),
                [set_compute_unit_limit(limit), set_compute_unit_price(price), *ixs],
                [],
                Hash.from_string(block["blockhash"]),
            )
            tx = VersionedTransaction.populate(msg, [Signature.default()])
            wire = base64.b64encode(bytes(tx)).decode()
            if len(bytes(tx)) > 1232:
                raise ValueError("Transaction exceeds packet size")
            # These operate on the same completed message, independently.
            # Await both outcomes so failures cannot leave orphan RPC tasks.
            checked = await asyncio.gather(
                self.rpc.call(
                    "getFeeForMessage",
                    [
                        base64.b64encode(to_bytes_versioned(msg)).decode(),
                        {"commitment": "confirmed"},
                    ],
                ),
                self.rpc.call(
                    "simulateTransaction",
                    [
                        wire,
                        {
                            "encoding": "base64",
                            "sigVerify": False,
                            "commitment": "processed",
                            "accounts": {
                                "encoding": "base64",
                                "addresses": [self.owner, destination, wrapped, volume],
                            },
                        },
                    ],
                ),
                return_exceptions=True,
            )
            if isinstance(checked[0], BaseException):
                raise checked[0]
            fee = checked[0]["value"]
            if fee is None or fee > self.settings.max_fee_lamports:
                raise ValueError("Fee exceeds ceiling")
            stage = "simulation"
            if isinstance(checked[1], BaseException):
                raise checked[1]
            sim = checked[1]["value"]
            if sim.get("err") is not None:
                err = ValueError("Swap simulation failed")
                detail = (
                    sim["err"].get("InstructionError")
                    if isinstance(sim["err"], dict)
                    else None
                )
                if (
                    isinstance(detail, list)
                    and len(detail) == 2
                    and isinstance(detail[1], dict)
                    and isinstance(detail[1].get("Custom"), int)
                ):
                    err.instruction_error = {
                        "index": detail[0],
                        "custom_code": detail[1]["Custom"],
                    }
                raise err
            stage = "simulation_checks"
            after = sim["accounts"][0]["lamports"]
            if sim["accounts"][2] is not None and (
                sim["accounts"][2]["lamports"] != 0
                or sim["accounts"][2]["owner"] != SYSTEM
            ):
                raise ValueError("Wrapped SOL cleanup failed")
            before_tokens = (
                token(aux[1], p["mint"], self.owner, base_program) if aux[1] else 0
            )
            after_tokens = token(
                sim["accounts"][1], p["mint"], self.owner, base_program
            )
            received = (
                after_tokens - before_tokens
                if side == "buy"
                else before_tokens - after_tokens
            )
            if side == "buy" and received < minimum:
                raise ValueError("Simulated token receipt below quote minimum")
            # Concurrent confirmed-lot sells/buys may land between aux and simulation.
            # Their shared-account deltas are not this transaction's deltas. The
            # local exact-input sell instruction binds amount, and successful
            # simulation enforces inventory and the configured zero minimum.
            if side == "sell":
                received = amount
            # Wallet balances can change between RPC calls when another mint trades.
            # Measure retained account funding, not the unrelated wallet delta.
            setup = sum(
                max(
                    0,
                    (post["lamports"] if post else 0) - (pre["lamports"] if pre else 0),
                )
                for pre, post in (
                    (aux[1], sim["accounts"][1]),
                    (aux[4], sim["accounts"][3]),
                )
            )
            if setup > self.settings.max_setup_lamports:
                raise ValueError("Setup exceeds ceiling")
            if (
                side == "buy"
                and before - after > amount + fee + self.settings.max_setup_lamports
            ):
                raise ValueError("Simulated wallet debit exceeds reservation")
            if after < p["protected_lamports"]:
                raise ValueError("Protected wallet reserve would be breached")
            return {
                "message": msg,
                "wire": wire,
                "last_valid_height": block["lastValidBlockHeight"],
                "simulation": {
                    "fee_lamports": fee,
                    "setup_lamports": setup,
                    "wallet_debit_lamports": before - after,
                    "received_tokens": received,
                    "units_consumed": sim.get("unitsConsumed"),
                },
                "quote": {
                    "input_mint": WSOL if side == "buy" else p["mint"],
                    "output_mint": p["mint"] if side == "buy" else WSOL,
                    "input_amount": amount,
                    "expected_output": expected,
                    "minimum_output": minimum,
                    "fee_lamports": fee,
                    "created_at": time.time(),
                    "source": "direct_pumpswap",
                    "context_slot": batch["context"]["slot"],
                    "route": [{"pool": p["pool"]}],
                },
            }
        except Exception as error:
            raise BuildError(stage, error) from None
        finally:
            if not block_task.done():
                block_task.cancel()
            await asyncio.gather(block_task, return_exceptions=True)
