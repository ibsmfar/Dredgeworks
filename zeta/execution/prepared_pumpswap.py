"""Prepared PumpSwap orders: background reads, local construction, one send.

The reference builder remains available for unsigned validation. No simulation,
account reads or blockhash fetch occurs in build_unsigned on this path.
"""

import asyncio, base64, struct, time
from collections import Counter
from solders.hash import Hash
from solders.instruction import Instruction, AccountMeta
from solders.message import MessageV0
from solders.signature import Signature
from solders.transaction import VersionedTransaction
from solders.compute_budget import set_compute_unit_limit, set_compute_unit_price
from solders.system_program import transfer, TransferParams
from .direct_pumpswap import (
    DirectPumpSwapBroker,
    decode,
    token,
    mint_supply,
    quote,
    key,
    pda,
    raw,
    ata_instruction,
    swap_instruction,
    GLOBAL,
    FEES,
    FEE_PROGRAM,
    effective_rates,
)
from .broker import BuildError, TOKEN, TOKEN22, SYSTEM
from .market import PROGRAM, WSOL
from .order_validation import associated
from .pump_events import transaction_events
from .versions import normalize


class PreparedPumpSwapBroker(DirectPumpSwapBroker):
    independent_dispatch = True

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.prepared_pools = {}
        self.block = None
        self.rent = {}
        self.metrics = Counter()
        self.known_accounts = set()
        self.refresh_requested = set()
        self.last_pool_attempt = {}

    async def refresh_block(self):
        started = time.monotonic()
        value = (
            await self.rpc.call("getLatestBlockhash", [{"commitment": "confirmed"}])
        )["value"]
        Hash.from_string(value["blockhash"])
        if type(value["lastValidBlockHeight"]) is not int:
            raise ValueError("Invalid blockhash validity")
        self.block = (value, started)

    async def refresh_rent(self):
        # SPL account 165, Token-2022 ATA includes ImmutableOwner (170).
        # Current deployed volume allocation is 137 bytes, larger than the
        # published serialized fields. See unsigned_mainnet_validation.json.
        sizes = (165, 170, 137)
        values = await asyncio.gather(
            *(
                self.rpc.call(
                    "getMinimumBalanceForRentExemption",
                    [n, {"commitment": "confirmed"}],
                )
                for n in sizes
            )
        )
        if any(type(x) is not int or x <= 0 for x in values):
            raise ValueError("Invalid rent")
        self.rent = dict(zip(sizes, values))

    async def account_batches(self, groups):
        """Never split one pool's pricing snapshot across RPC banks."""
        out = {}
        batches = []
        pending = []
        unique = set()
        for group in groups:
            if len(set(group)) > 100:
                raise ValueError("Account group exceeds RPC limit")
            if len(unique | set(group)) > 100:
                batches.append(pending)
                pending = []
                unique = set()
            pending.append(group)
            unique.update(group)
        if pending:
            batches.append(pending)
        for batch in batches:
            addresses = list(dict.fromkeys(a for group in batch for a in group))
            if len(addresses) > 100:
                raise ValueError("Account batch exceeds RPC limit")
            started = time.monotonic()
            result = await self.accounts(addresses)
            values = dict(zip(addresses, result["value"]))
            for group in batch:
                out[group[0]] = {
                    a: (values[a], result["context"]["slot"], started) for a in group
                }
        return out

    async def refresh_pools(self, watched):
        if not watched:
            return
        self.last_pool_attempt.update({a: time.monotonic() for a in watched})
        # Discovery is batched and outside order dispatch.
        missing = [a for a in watched if a not in self.pool_identities]
        for start in range(0, len(missing), 100):
            addresses = missing[start : start + 100]
            result = await self.accounts(addresses)
            for address, account in zip(addresses, result["value"]):
                try:
                    self.pool_identities[address] = decode(account, "Pool", PROGRAM)
                except ValueError:
                    self.metrics["unsupported_pool"] += 1
        groups = []
        wanted = []
        for address, c in watched.items():
            pool = self.pool_identities.get(address)
            if pool is None:
                continue
            groups.append(
                [
                    address,
                    GLOBAL,
                    FEES,
                    c["mint"],
                    pool["pool_base_token_account"],
                    pool["pool_quote_token_account"],
                ]
            )
            wanted.append(address)
        batches = await self.account_batches(groups)
        contexts = {}
        aux_groups = []
        for address in wanted:
            try:
                primary = batches[address]
                old = self.pool_identities[address]
                pool = decode(primary[address][0], "Pool", PROGRAM)
                if any(
                    old[k] != pool[k]
                    for k in (
                        "base_mint",
                        "quote_mint",
                        "pool_base_token_account",
                        "pool_quote_token_account",
                    )
                ):
                    self.pool_identities.pop(address, None)
                    raise ValueError("Pool identity changed")
                if (
                    pool["base_mint"] != watched[address]["mint"]
                    or pool["quote_mint"] != WSOL
                ):
                    raise ValueError("Pool mint mismatch")
                if pool["is_cashback_coin"]:
                    raise ValueError("Cashback pool requires legacy instruction")
                g = decode(primary[GLOBAL][0], "GlobalConfig", PROGRAM)
                f = decode(primary[FEES][0], "FeeConfig", FEE_PROGRAM)
                mint = primary[pool["base_mint"]][0]
                supply = mint_supply(mint)
                program = mint["owner"]
                base = token(
                    primary[pool["pool_base_token_account"]][0],
                    pool["base_mint"],
                    address,
                    program,
                )
                physical = token(
                    primary[pool["pool_quote_token_account"]][0], WSOL, address, TOKEN
                )
                recipient = next(
                    (a for a in g["buyback_fee_recipients"] if a != SYSTEM), None
                )
                if recipient is None:
                    raise ValueError("Missing buyback recipient")
                destination = associated(self.owner, pool["base_mint"], program)
                volume = pda(b"user_volume_accumulator", self.owner)
                aux_groups.append(
                    [
                        destination,
                        associated(self.owner, WSOL, TOKEN),
                        associated(recipient, WSOL, TOKEN),
                        volume,
                    ]
                )
                contexts[address] = dict(
                    pool=pool,
                    g=g,
                    f=f,
                    program=program,
                    supply=supply,
                    base=base,
                    physical=physical,
                    recipient=recipient,
                    destination=destination,
                    volume=volume,
                    slot=primary[address][1],
                    market_at=primary[address][2],
                    metadata_at=primary[address][2],
                    order=(primary[address][1], -1),
                )
            except (ValueError, KeyError, TypeError):
                self.prepared_pools.pop(address, None)
                self.metrics["preparation_rejected"] += 1
        aux = await self.account_batches(aux_groups)
        for address, c in contexts.items():
            try:
                accounts = aux[c["destination"]]
                if accounts[associated(self.owner, WSOL, TOKEN)][0] is not None:
                    raise ValueError(
                        "Existing wrapped SOL account needs reconciliation before trading"
                    )
                token(
                    accounts[associated(c["recipient"], WSOL, TOKEN)][0],
                    WSOL,
                    c["recipient"],
                    TOKEN,
                )
                destination = accounts[c["destination"]][0]
                volume = accounts[c["volume"]][0]
                if destination is not None:
                    token(destination, c["pool"]["base_mint"], self.owner, c["program"])
                if volume is not None:
                    data = raw(volume)
                    if (
                        volume["owner"] != PROGRAM
                        or data[:8] != bytes([86, 255, 112, 14, 102, 53, 154, 250])
                        or data[8:40] != bytes(key(self.owner))
                    ):
                        raise ValueError("Account program mismatch")
                c["destination_exists"] = destination is not None
                c["volume_exists"] = volume is not None
                if destination is not None:
                    self.known_accounts.add(c["destination"])
                if volume is not None:
                    self.known_accounts.add(c["volume"])
                # Do not overwrite a newer transaction-derived market state.
                prior = self.prepared_pools.get(address)
                if prior and prior["order"] > c["order"]:
                    for name in ("base", "physical", "market_at", "order"):
                        c[name] = prior[name]
                self.prepared_pools[address] = c
                self.metrics["pool_refreshes"] += 1
            except (ValueError, KeyError, TypeError):
                self.prepared_pools.pop(address, None)
                self.metrics["preparation_rejected"] += 1

    def observe_transaction(self, event):
        """Use successful ordered transaction vault balances for fresh buy quotes."""
        tx = normalize(event["transaction"])
        if tx["meta"].get("err") is not None:
            return
        slot = event["slot"]
        index = event.get("transactionIndex", tx.get("transactionIndex"))
        if type(index) is not int:
            return
        events = transaction_events(tx)
        touched = {
            e["pool"] for e in events if e.get("event") in ("BuyEvent", "SellEvent")
        }
        keys = [
            a["pubkey"] if isinstance(a, dict) else a
            for a in tx["transaction"]["message"]["accountKeys"]
        ]
        balances = {
            keys[b["accountIndex"]]: int(b["uiTokenAmount"]["amount"])
            for b in tx["meta"].get("postTokenBalances", [])
            if "accountIndex" in b
        }
        for address in touched:
            c = self.prepared_pools.get(address)
            if not c or (slot, index) <= c["order"]:
                continue
            pool = c["pool"]
            base = balances.get(pool["pool_base_token_account"])
            physical = balances.get(pool["pool_quote_token_account"])
            if base is None or physical is None:
                continue
            # Feed events may expose changed mutable pool fields. Refresh these
            # from accounts rather than mixing old config with new pricing.
            latest = [e for e in events if e.get("pool") == address][-1]
            if (
                latest.get("virtual_quote_reserves", pool["virtual_quote_reserves"])
                != pool["virtual_quote_reserves"]
            ):
                c["market_at"] = 0
                self.refresh_requested.add(address)
                continue
            received = event.get("_zeta_received_at", time.time())
            if not 0 <= time.time() - received < 1:
                continue
            chain = tx.get("blockTime", latest.get("timestamp"))
            if (
                not isinstance(chain, (int, float))
                or not -2 <= time.time() - chain <= 2
            ):
                continue
            c.update(
                base=base,
                physical=physical,
                market_at=time.monotonic(),
                order=(slot, index),
            )
            self.metrics["stream_reserve_updates"] += 1

    def observe_fill(self, p, side):
        c = self.prepared_pools.get(p["pool"])
        if c:
            self.known_accounts.add(c["destination"])
            self.known_accounts.add(c["volume"])
            self.refresh_requested.add(p["pool"])

    async def prepare_loop(self, watched, running, on_error):
        """One managed background worker; no per-order preparation tasks."""
        next_pools = 0
        while running():
            now = time.monotonic()
            coins = watched()
            expired = set(self.prepared_pools) - set(coins)
            for address in expired:
                self.prepared_pools.pop(address, None)
                self.pool_identities.pop(address, None)
                self.last_pool_attempt.pop(address, None)
            try:
                if not self.rent:
                    await self.refresh_rent()
                selected = {
                    a: c
                    for a, c in coins.items()
                    if now - self.last_pool_attempt.get(a, -10) >= 1
                    and (
                        a not in self.prepared_pools
                        or a in self.refresh_requested
                        or now - self.prepared_pools[a]["metadata_at"] >= 1
                    )
                }
                if selected and now >= next_pools:
                    self.refresh_requested.difference_update(selected)
                    await self.refresh_pools(selected)
                    next_pools = time.monotonic() + 0.1
            except Exception as error:
                self.metrics["refresh_errors"] += 1
                on_error(error)
                await asyncio.sleep(0.25)
            await asyncio.sleep(0.05)

    async def block_loop(self, running, on_error):
        # Pool acquisition cannot delay blockhash refresh for held exits.
        while running():
            try:
                await self.refresh_block()
            except Exception as error:
                self.metrics["block_refresh_errors"] += 1
                on_error(error)
            await asyncio.sleep(0.5)

    def exit_ready(self, p):
        c = self.prepared_pools.get(p.get("pool"))
        return bool(
            c
            and self.rent
            and self.block
            and time.monotonic() - self.block[1] <= 2
            and c["pool"]["base_mint"] == p["mint"]
            and not c["g"]["disable_flags"] & (1 << 4)
        )

    def policy_pool(self, address):
        """Fresh cached snapshot only; never RPC on the policy/dispatch path."""
        from .causal_policy import Pool

        c = self.prepared_pools.get(address)
        now = time.monotonic()
        if c is None or now - c["market_at"] > 1 or now - c["metadata_at"] > 2:
            raise ValueError("Corrected policy pool unavailable or stale")
        p = c["pool"]
        if p["is_cashback_coin"] or c["g"]["disable_flags"] & ((1 << 3) | (1 << 4)):
            raise ValueError("Corrected policy pool unsupported or disabled")
        rates = effective_rates(
            p, c["g"], c["f"], c["base"], c["physical"], c["supply"]
        )
        return Pool(
            c["base"],
            c["physical"],
            p["virtual_quote_reserves"],
            *rates,
            0,
            locked_quote=p["protocol_fees"] + p["creator_fees"],
        )

    async def build_unsigned(self, p, side):
        try:
            if side not in ("buy", "sell"):
                raise ValueError("Invalid order side")
            c = self.prepared_pools.get(p["pool"])
            now = time.monotonic()
            if c is None:
                raise ValueError("Pool preparation unavailable")
            if c["pool"]["base_mint"] != p["mint"]:
                raise ValueError("Pool mint mismatch")
            if self.block is None or now - self.block[1] > 2:
                raise ValueError("Prepared blockhash stale")
            if not self.rent:
                raise ValueError("Rent preparation unavailable")
            if side == "buy" and (
                now - c["market_at"] > 1 or now - c["metadata_at"] > 2
            ):
                raise ValueError("Prepared buy state stale")
            if c["g"]["disable_flags"] & (1 << (3 if side == "buy" else 4)):
                raise ValueError("Pool trading disabled")
            amount = p["cost_lamports"] if side == "buy" else p["tokens"]
            if type(amount) is not int or not 0 < amount < 2**64:
                raise ValueError("Invalid order input")
            expected = (
                quote(
                    c["pool"],
                    c["g"],
                    c["f"],
                    c["base"],
                    c["physical"],
                    c["supply"],
                    amount,
                    side,
                )
                if side == "buy"
                else None
            )
            minimum = (
                expected * (10000 - self.settings.slippage_bps) // 10000
                if side == "buy"
                else 0
            )
            if side == "buy" and minimum <= 0:
                raise ValueError("Dust minimum")
            setup = 0
            if side == "buy" and c["destination"] not in self.known_accounts:
                setup += self.rent[170 if c["program"] == TOKEN22 else 165]
            if c["volume"] not in self.known_accounts:
                setup += self.rent[137]
            if setup > self.settings.max_setup_lamports:
                raise ValueError("Setup exceeds ceiling")
            ixs = [ata_instruction(self.owner, WSOL, TOKEN)]
            if side == "buy":
                ixs.extend(
                    [
                        ata_instruction(self.owner, p["mint"], c["program"]),
                        transfer(
                            TransferParams(
                                from_pubkey=key(self.owner),
                                to_pubkey=key(associated(self.owner, WSOL, TOKEN)),
                                lamports=amount,
                            )
                        ),
                        Instruction(
                            key(TOKEN),
                            b"\x11",
                            [
                                AccountMeta(
                                    key(associated(self.owner, WSOL, TOKEN)),
                                    False,
                                    True,
                                )
                            ],
                        ),
                    ]
                )
            ixs.append(
                swap_instruction(
                    p["pool"],
                    c["pool"],
                    self.owner,
                    c["program"],
                    c["recipient"],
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
                        AccountMeta(
                            key(associated(self.owner, WSOL, TOKEN)), False, True
                        ),
                        AccountMeta(key(self.owner), False, True),
                        AccountMeta(key(self.owner), True, False),
                    ],
                )
            )
            ixs.append(
                Instruction(
                    key("MemoSq4gqABAXKb96qnH8TysNcWxMyWCqXgDLGmfcHr"),
                    (p["id"] + ":" + side + ":" + str(time.time_ns())).encode(),
                    [],
                )
            )
            limit = 1_400_000
            price = max(0, (self.settings.max_fee_lamports - 5000) * 1_000_000 // limit)
            fee = 5000 + (price * limit + 999999) // 1000000
            if fee > self.settings.max_fee_lamports:
                raise ValueError("Fee exceeds ceiling")
            block = self.block[0]
            msg = MessageV0.try_compile(
                key(self.owner),
                [set_compute_unit_limit(limit), set_compute_unit_price(price), *ixs],
                [],
                Hash.from_string(block["blockhash"]),
            )
            wire = base64.b64encode(
                bytes(VersionedTransaction.populate(msg, [Signature.default()]))
            ).decode()
            if len(base64.b64decode(wire)) > 1232:
                raise ValueError("Transaction exceeds packet size")
            self.metrics["local_" + side + "_builds"] += 1
            return dict(
                message=msg,
                wire=wire,
                last_valid_height=block["lastValidBlockHeight"],
                costs={
                    "setup_lamports": setup,
                    "fee_lamports": fee,
                    "source": "local_estimate",
                },
                quote={
                    "input_mint": WSOL if side == "buy" else p["mint"],
                    "output_mint": p["mint"] if side == "buy" else WSOL,
                    "input_amount": amount,
                    "expected_output": expected,
                    "minimum_output": minimum,
                    "fee_lamports": fee,
                    "created_at": time.time(),
                    "source": "prepared_pumpswap",
                    "context_slot": c["order"][0],
                    "state_age_seconds": now - c["market_at"],
                    "route": [{"pool": p["pool"]}],
                },
            )
        except Exception as error:
            raise BuildError("local_construction", error) from None
