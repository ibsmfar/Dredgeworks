import argparse, asyncio, json, sys, time
from pathlib import Path
from .config import (
    HOME,
    ROOT,
    Settings,
    api_key,
    wallet,
    env_file,
    PILOT_LIMITS,
    PILOT_MAX_ENTRY_SECONDS,
)


def doctor():
    from .model import Model

    m = Model()
    key = api_key()
    w = wallet()
    print(
        json.dumps(
            {
                "wallet": str(w.pubkey()),
                "helius_key_present": bool(key),
                "model_rounds": 550,
                "cutoff": m.cutoff,
                "max_transaction_version": 1,
                "live_started": False,
                "torch_loaded": "torch" in sys.modules,
            },
            indent=2,
        )
    )


def validate_launch(args, ready):
    if not args.live:
        return
    if not ready.get("direct_pumpswap", {}).get("unsigned_buy_sell_verified"):
        raise ValueError("Direct PumpSwap unsigned validation incomplete")
    if ready.get("live_enabled"):
        return
    if not args.live_pilot:
        raise ValueError(
            "Use --live-pilot for the user-operated bounded pilot; general live mode remains disabled"
        )
    if (
        not 0
        < args.entry_seconds
        <= (3600 if getattr(args, "parallel_paper", False) else PILOT_MAX_ENTRY_SECONDS)
    ):
        raise ValueError("Pilot entry window exceeds configured bound")
    if not (
        ready.get("unsigned_order_validation_verified")
        and ready.get("current_reservation_policy_production_verified")
        and ready.get("bounded_stop", {}).get("offline_verified")
        and ready.get("shared_creator_holder_fee_fix", {}).get(
            "live_stream_after_patch_verified"
        )
    ):
        raise ValueError("Required bounded-pilot checks are incomplete")


async def run(args):
    import aiohttp
    from .transport import RPC
    from .model import Model
    from .ledger import Ledger
    from .engine import Engine
    from .prepared_pumpswap import PreparedPumpSwapBroker as Broker
    from .runtime import Runtime

    if args.live:
        ready = json.loads((HOME / "execution/readiness.json").read_text())
        validate_launch(args, ready)
    key = api_key()
    w = wallet()
    capital = (
        dict(position_usd=1.0, cap_usd=23.0, max_positions=23)
        if args.capital_plan == "wallet23"
        else {}
    )
    limits = Settings(
        **capital,
        slippage_bps=args.slippage_bps,
        max_fee_lamports=args.max_fee_lamports,
        max_setup_lamports=args.max_setup_lamports,
    )
    limits.require_live_limits()
    async with aiohttp.ClientSession(
        timeout=aiohttp.ClientTimeout(total=10),
        connector=aiohttp.TCPConnector(
            ssl=__import__("ssl").create_default_context(
                cafile=__import__("certifi").where()
            )
        ),
    ) as session:
        rpc = RPC(session, key)
        balance = (
            await rpc.call("getBalance", [str(w.pubkey()), {"commitment": "confirmed"}])
        )["value"]
        path = (
            HOME
            / "execution/runtime"
            / ("live" if args.live else "paper")
            / "ledger.sqlite"
        )
        ledger = Ledger(path)
        engine = Engine(ledger, limits)
        try:
            pin_path = HOME / "execution/runtime/funding.json"
            if args.live:
                if not pin_path.exists():
                    raise ValueError("Run read-only funding preflight first")
                pin = json.loads(pin_path.read_text())
                if pin["wallet"] != str(w.pubkey()):
                    raise ValueError("Funding wallet mismatch")
                initial = pin["initial_balance_lamports"]
                if engine.state is None and balance < initial:
                    raise ValueError(
                        "Wallet balance fell since snapshot; reconcile funding"
                    )
            else:
                initial = balance
            engine.initialize(
                initial, str(w.pubkey()), "live" if args.live else "paper"
            )
            broker = Broker(session, rpc, w, None, limits)
            if (
                engine.state.get("capital_plan") == "wallet23_v1"
                and args.capital_plan != "wallet23"
            ):
                raise ValueError("This ledger requires --capital-plan wallet23")
            if args.capital_plan == "wallet23":
                if (
                    not args.new_session
                    and engine.state.get("capital_plan") != "wallet23_v1"
                ):
                    raise ValueError("First wallet23 allocation requires --new-session")
                engine.apply_wallet23_plan(balance, await broker.fx())
            runtime = Runtime(
                engine, Model(), broker, session, key, paper=not args.live
            )

            async def status():
                while True:
                    print(
                        json.dumps(
                            {
                                "mode": "live" if args.live else "paper",
                                "phase": "draining"
                                if runtime.entry_window_expired()
                                else "entries",
                                "entry_deadline": engine.state.get("entry_deadline"),
                                "account": engine.summary(),
                                "runtime": dict(runtime.counts),
                                "paper_comparison_path": engine.state.get(
                                    "paper_comparison_path"
                                ),
                                "paper_failed": bool(
                                    runtime.shadow and runtime.shadow.failed
                                ),
                            }
                        ),
                        flush=True,
                    )
                    await asyncio.sleep(15)

            reporter = asyncio.create_task(status())
            try:
                await runtime.run(
                    entry_seconds=args.entry_seconds,
                    new_session=args.new_session,
                    parallel_paper=args.parallel_paper,
                )
            finally:
                reporter.cancel()
                await asyncio.gather(reporter, return_exceptions=True)
                print(
                    json.dumps({"stopped": True, "account": engine.summary()}),
                    flush=True,
                )
        finally:
            ledger.close()


def main():
    p = argparse.ArgumentParser(
        description="Zeta isolated execution runtime; no trading on import."
    )
    p.add_argument("command", choices=["doctor", "run", "report", "probe"])
    p.add_argument(
        "--capital-plan",
        choices=["legacy", "wallet23"],
        default="legacy",
        help="Explicit wallet23 plan: $1 entries, $23 cap, remaining spendable SOL for fees; reallocated once on a flat ledger",
    )
    p.add_argument(
        "--entry-seconds",
        type=float,
        default=300,
        help="Stop entries after this window, then manage exits until reconciled (max 1200; 3600 with --parallel-paper)",
    )
    p.add_argument(
        "--parallel-paper",
        action="store_true",
        help="Separate simulated caps $5/$10/$20/$30/$50/$80/$100, shared signals, no simulated signing",
    )
    p.add_argument(
        "--new-session",
        action="store_true",
        help="Explicit new window on a flat, reconciled ledger; retains all funding and history",
    )
    p.add_argument(
        "--live-pilot",
        action="store_true",
        help="User-operated bounded real-money pilot with automatic signing; real fills remain unverified",
    )
    p.add_argument(
        "--live",
        action="store_true",
        help="Explicit live signing/submission; default is paper",
    )
    p.add_argument("--slippage-bps", type=int, default=PILOT_LIMITS["slippage_bps"])
    p.add_argument(
        "--max-fee-lamports", type=int, default=PILOT_LIMITS["max_fee_lamports"]
    )
    p.add_argument(
        "--max-setup-lamports", type=int, default=PILOT_LIMITS["max_setup_lamports"]
    )
    a = p.parse_args()
    a.live = a.live or a.live_pilot
    if a.parallel_paper and a.command != "run":
        p.error("--parallel-paper is only valid with run")
    if a.new_session and a.command != "run":
        p.error("--new-session is only valid with run")
    if a.live_pilot and a.command != "run":
        p.error("--live-pilot is only valid with run")
    try:
        if a.command == "doctor":
            doctor()
        elif a.command == "probe":
            if a.live:
                raise ValueError("Probe is paper-only")
            from .paper_probe import probe

            asyncio.run(probe())
        elif a.command == "report":
            from .report import report

            print(
                json.dumps(
                    report(
                        HOME
                        / "execution/runtime"
                        / ("live" if a.live else "paper")
                        / "ledger.sqlite"
                    ),
                    indent=2,
                )
            )
        else:
            asyncio.run(run(a))
    except KeyboardInterrupt:
        print("Stopped. Reconcile journaled orders before resuming.")
    except Exception as e:
        # Never dump exception payloads from networking/signing libraries.
        print("Zeta stopped:", type(e).__name__, file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
