"""Independent integer-accounting checks of recorded simulated trades.

Does not call replay quote or policy functions. This checks implementation
consistency, not whether historical tapes recover every on-chain account field.
"""

from fractions import Fraction


def audit_records(result, scenario):
    checked = []
    for r in result["records"]:
        p = r["entry_pool_before"]
        rates = [p[k] for k in ("lp", "protocol", "creator", "cashback")]
        ceil = lambda n, b: -(-n * b // 10000)
        net = r["budget"] * 10000 // (10000 + sum(rates))
        net -= max(0, net + sum(ceil(net, b) for b in rates) - r["budget"])
        tokens = p["base"] * (net - 1) // (p["quote"] + p["virtual"] + net - 1)
        minimum = r["quoted"] * 9900 // 10000
        if r["status"] == "failed_buy":
            assert tokens < minimum, "Failed buy unexpectedly satisfies minimum"
            assert r["net_lamports"] == -scenario.fee
            checked.append(dict(lot=r["lot"], status=r["status"]))
            continue
        assert tokens == r["tokens"] and tokens >= minimum
        assert net + sum(ceil(net, b) for b in rates) == r["spent"]
        after = r["entry_pool_after"]
        assert after["base"] == p["base"] - tokens
        assert after["quote"] == p["quote"] + net + ceil(net, p["lp"])
        assert abs(r["entry_at"] - r["submitted_at"] - scenario.buy_delay) < 1e-6
        assert abs(r["exit_at"] - r["trigger_at"] - scenario.sell_delay) < 1e-6
        q = r["exit_pool_before"]
        gross = (q["quote"] + q["virtual"]) * tokens // (q["base"] + tokens)
        proceeds = gross - sum(
            ceil(gross, q[k]) for k in ("lp", "protocol", "creator", "cashback")
        )
        assert proceeds == r["proceeds"]
        assert (
            proceeds - r["spent"] - 2 * scenario.fee - r["failed_exit_fees"]
            == r["net_lamports"]
        )
        trigger = r["trigger_pool"]
        ret = (
            Fraction(
                (trigger["quote"] + trigger["virtual"]) * after["base"],
                trigger["base"] * (after["quote"] + after["virtual"]),
            )
            - 1
        )
        if r["reason"] == "upper":
            assert ret >= Fraction(1, 5)
        elif r["reason"] == "lower":
            assert ret <= Fraction(-1, 10)
        else:
            assert r["reason"] == "timeout"
            assert abs(r["trigger_at"] - r["entry_at"] - 300) < 1e-6
        checked.append(
            dict(
                lot=r["lot"],
                status=r["status"],
                reason=r["reason"],
                trigger_price_return=float(ret),
                net_lamports=r["net_lamports"],
            )
        )
    if result["complete"]:
        assert (
            sum(r["net_lamports"] for r in result["records"])
            == result["realized_lamports"]
        )
    return dict(
        passed=True,
        records_checked=len(checked),
        examples=checked[:10],
        scope="Independent arithmetic and trigger-condition checks; not independent chain validation",
    )
