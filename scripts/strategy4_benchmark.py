#!/usr/bin/env python3
import argparse
import csv
import datetime as dt
import os
import re
import sqlite3
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path


PROJECT_DIR = Path("/Users/ibrahim/anon_code/kill_trenches")
DEFAULT_LIST = PROJECT_DIR / "scripts" / "strategy4_replay_cases.csv"
DEFAULT_OUT = PROJECT_DIR / "data" / "strategy4_benchmark_runs"
BINARY = PROJECT_DIR / "target" / "release" / "strategy4_replay"


RUN_ID_RE = re.compile(r"^run_id:\s+(\d+)", re.M)
TRADES_RE = re.compile(r"^trades:\s+(\d+)", re.M)
PORTFOLIO_RE = re.compile(
    r"^portfolio:\s+gross_deployed=\$(?P<deployed>-?[\d.]+)\s+pnl=\$(?P<pnl>[+-]?[\d.]+).*return_on_gross_deployed=(?P<ret>[+-]?[\d.]+)%",
    re.M,
)
PATH_RE = re.compile(
    r"^full_window_path: .*peak_return=(?P<peak>[+-]?[\d.]+)%.*end_return=(?P<end>[+-]?[\d.]+)%",
    re.M,
)
TRADE_RE = re.compile(
    r"^trade: symbol=(?P<symbol>.*?) status=(?P<status>\w+) opened=(?P<opened>.*?) closed=(?P<closed>.*?) "
    r"entry=(?P<entry>\S+) exit=(?P<exit>\S+) entry_mcap=\$(?P<entry_mcap>[^ ]+) "
    r"exit_mcap=(?P<exit_mcap>[^ ]+) gross=(?P<gross>[^ ]+) net=(?P<net>[^ ]+) "
    r"pnl=\$(?P<pnl>[^ ]+) reason=(?P<reason>[^ ]+) mfe=(?P<mfe>[^ ]+) mae=(?P<mae>[^ ]+) "
    r"max_drawdown=(?P<max_drawdown>\S+) end_mark_return=(?P<end_mark_return>\S+)",
    re.M,
)


def parse_args():
    parser = argparse.ArgumentParser(description="Run Strategy 4 benchmark replays.")
    parser.add_argument("--list", default=str(DEFAULT_LIST), help="benchmark CSV")
    parser.add_argument("--jobs", type=int, default=4, help="parallel replay jobs")
    parser.add_argument("--cohort", action="append", help="only run cohort, e.g. good or bad")
    parser.add_argument("--label", action="append", help="only run specific label")
    parser.add_argument(
        "--exclude-label",
        action="append",
        help="skip a specific label; may be repeated",
    )
    parser.add_argument("--out-dir", default=str(DEFAULT_OUT), help="output directory root")
    return parser.parse_args()


def load_cases(path, cohorts, labels, excluded_labels):
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    if cohorts:
        keep = set(cohorts)
        rows = [row for row in rows if row["cohort"] in keep]
    if labels:
        keep = set(labels)
        rows = [row for row in rows if row["label"] in keep]
    if excluded_labels:
        excluded = set(excluded_labels)
        rows = [row for row in rows if row["label"] not in excluded]
    return rows


def build_binary():
    subprocess.run(
        ["cargo", "build", "--release", "--bin", "strategy4_replay"],
        cwd=PROJECT_DIR,
        check=True,
    )


def run_case(case, raw_dir):
    safe_label = re.sub(r"[^A-Za-z0-9_.-]+", "_", case["label"])
    raw_path = raw_dir / f"{safe_label}.txt"
    database_path = raw_dir / f"{safe_label}.sqlite"
    cmd = [
        str(BINARY),
        case["mint"],
        case["start_edt"],
        case["end_edt"],
        "--database",
        str(database_path),
    ]
    for attempt in range(3):
        proc = subprocess.run(
            cmd,
            cwd=PROJECT_DIR,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        if proc.returncode == 0 or "429 Too Many Requests" not in proc.stdout:
            break
        time.sleep(2 ** attempt)
    raw_path.write_text(proc.stdout)
    parsed = parse_output(case, proc.returncode, proc.stdout, raw_path, database_path)
    return parsed


def parse_output(case, returncode, text, raw_path, database_path):
    row = {
        "label": case["label"],
        "cohort": case["cohort"],
        "regime": case.get("regime", "unspecified"),
        "mint": case["mint"],
        "start_edt": case["start_edt"],
        "end_edt": case["end_edt"],
        "expected_funding": case.get("expected_funding", "optional"),
        "min_pnl_usd": case.get("min_pnl_usd", ""),
        "returncode": returncode,
        "run_id": "",
        "trades": "",
        "funded_trades": "",
        "deployed": "0",
        "pnl": "0",
        "return_pct": "0",
        "peak_return_pct": "",
        "end_return_pct": "",
        "raw_path": str(raw_path),
    }
    if m := RUN_ID_RE.search(text):
        row["run_id"] = m.group(1)
    if m := TRADES_RE.search(text):
        row["trades"] = m.group(1)
    if m := PORTFOLIO_RE.search(text):
        row["deployed"] = m.group("deployed")
        row["pnl"] = m.group("pnl")
        row["return_pct"] = m.group("ret")
    if m := PATH_RE.search(text):
        row["peak_return_pct"] = m.group("peak")
        row["end_return_pct"] = m.group("end")
    row["status"] = "ok" if returncode == 0 else "error"
    if row["run_id"]:
        try:
            with sqlite3.connect(database_path) as conn:
                funded = conn.execute(
                    "SELECT COUNT(*) FROM paper_trades WHERE run_id=? AND notional_usd > 0",
                    (int(row["run_id"]),),
                ).fetchone()[0]
            row["funded_trades"] = str(funded)
        except Exception:
            row["funded_trades"] = ""
    row["verdict"], row["verdict_reason"] = evaluate_case(row)
    return row


def evaluate_case(row):
    if row["status"] != "ok":
        return "FAIL", "replay_error"
    funded = int(row["funded_trades"] or 0) > 0
    expected = row["expected_funding"] or "optional"
    if expected == "required" and not funded:
        return "FAIL", "runner_not_funded"
    if expected == "avoid" and funded:
        return "FAIL", "churn_funded"
    minimum = row["min_pnl_usd"]
    if minimum not in (None, "") and float(row["pnl"] or 0) < float(minimum):
        return "FAIL", "loss_budget_exceeded"
    return "PASS", ""


def parse_trades(summary_row):
    text = Path(summary_row["raw_path"]).read_text()
    out = []
    for index, match in enumerate(TRADE_RE.finditer(text), start=1):
        trade = {"label": summary_row["label"], "run_id": summary_row["run_id"], "trade_index": index}
        trade.update(match.groupdict())
        trade["hold_seconds"] = hold_seconds(trade["opened"], trade["closed"])
        out.append(trade)
    return out


def hold_seconds(opened, closed):
    if closed == "open":
        return ""
    try:
        return str(round((dt.datetime.fromisoformat(closed) - dt.datetime.fromisoformat(opened)).total_seconds(), 3))
    except (TypeError, ValueError):
        return ""


def write_cohort_summary(path, summaries, trades):
    grouped = {}
    trades_by_label = {}
    for trade in trades:
        trades_by_label.setdefault(trade["label"], []).append(trade)
    for row in summaries:
        key = (row["cohort"], row["regime"])
        bucket = grouped.setdefault(
            key,
            {
                "cohort": row["cohort"],
                "regime": row["regime"],
                "cases": 0,
                "successful_cases": 0,
                "errors": 0,
                "passed_cases": 0,
                "failed_cases": 0,
                "funded_cases": 0,
                "profitable_cases": 0,
                "total_deployed": 0.0,
                "total_pnl": 0.0,
                "worst_case_pnl": 0.0,
                "funded_hold_seconds": [],
                "trade_returns": [],
            },
        )
        bucket["cases"] += 1
        if row["status"] != "ok":
            bucket["errors"] += 1
            continue
        bucket["successful_cases"] += 1
        bucket["passed_cases"] += int(row["verdict"] == "PASS")
        bucket["failed_cases"] += int(row["verdict"] == "FAIL")
        funded = int(row["funded_trades"] or 0) > 0
        pnl_value = float(row["pnl"] or 0)
        deployed_value = float(row["deployed"] or 0)
        bucket["funded_cases"] += int(funded)
        bucket["profitable_cases"] += int(pnl_value > 0)
        bucket["total_deployed"] += deployed_value
        bucket["total_pnl"] += pnl_value
        bucket["worst_case_pnl"] = min(bucket["worst_case_pnl"], pnl_value)
        for trade in trades_by_label.get(row["label"], []):
            if trade["hold_seconds"]:
                bucket["funded_hold_seconds"].append(float(trade["hold_seconds"]))
            try:
                bucket["trade_returns"].append(float(trade["net"].rstrip("%")))
            except (TypeError, ValueError):
                pass

    rows = []
    for bucket in grouped.values():
        successful_cases = bucket["successful_cases"]
        funded_holds = bucket.pop("funded_hold_seconds")
        trade_returns = bucket.pop("trade_returns")
        bucket["funded_rate_pct"] = (
            100.0 * bucket["funded_cases"] / successful_cases if successful_cases else 0.0
        )
        bucket["total_return_on_deployed_pct"] = (
            100.0 * bucket["total_pnl"] / bucket["total_deployed"] if bucket["total_deployed"] else 0.0
        )
        bucket["avg_funded_hold_seconds"] = sum(funded_holds) / len(funded_holds) if funded_holds else 0.0
        bucket["worst_trade_return_pct"] = min(trade_returns) if trade_returns else 0.0
        rows.append(bucket)
    fields = [
        "cohort", "regime", "cases", "successful_cases", "errors", "passed_cases", "failed_cases",
        "funded_cases", "funded_rate_pct", "profitable_cases",
        "total_deployed", "total_pnl", "total_return_on_deployed_pct", "worst_case_pnl",
        "worst_trade_return_pct", "avg_funded_hold_seconds",
    ]
    write_csv(path, rows, fields)


def write_csv(path, rows, fieldnames):
    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def money(value):
    try:
        return f"${float(value):,.2f}"
    except Exception:
        return value


def pct(value):
    try:
        return f"{float(value):+.2f}%"
    except Exception:
        return value


def print_table(rows):
    headers = ["label", "cohort", "regime", "verdict", "trades", "funded", "deployed", "pnl", "return", "peak"]
    data = []
    for row in rows:
        data.append(
            [
                row["label"],
                row["cohort"],
                row["regime"],
                row["verdict"],
                row["trades"],
                row["funded_trades"],
                money(row["deployed"]),
                money(row["pnl"]),
                pct(row["return_pct"]),
                pct(row["peak_return_pct"]),
            ]
        )
    widths = [len(h) for h in headers]
    for record in data:
        widths = [max(width, len(cell)) for width, cell in zip(widths, record)]
    print("  ".join(h.ljust(width) for h, width in zip(headers, widths)))
    print("  ".join("-" * width for width in widths))
    for record in data:
        print("  ".join(cell.ljust(width) for cell, width in zip(record, widths)))


def main():
    args = parse_args()
    cases = load_cases(args.list, args.cohort, args.label, args.exclude_label)
    if not cases:
        print("no benchmark cases selected", file=sys.stderr)
        return 2
    build_binary()
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    run_dir = Path(args.out_dir) / stamp
    raw_dir = run_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)

    results = []
    jobs = max(1, args.jobs)
    with ThreadPoolExecutor(max_workers=jobs) as executor:
        futures = [executor.submit(run_case, case, raw_dir) for case in cases]
        for future in as_completed(futures):
            results.append(future.result())
    results.sort(key=lambda row: [case["label"] for case in cases].index(row["label"]))

    summary_fields = [
        "label",
        "cohort",
        "regime",
        "mint",
        "start_edt",
        "end_edt",
        "expected_funding",
        "min_pnl_usd",
        "verdict",
        "verdict_reason",
        "status",
        "returncode",
        "run_id",
        "trades",
        "funded_trades",
        "deployed",
        "pnl",
        "return_pct",
        "peak_return_pct",
        "end_return_pct",
        "raw_path",
    ]
    write_csv(run_dir / "summary.csv", results, summary_fields)

    trade_rows = []
    for row in results:
        trade_rows.extend(parse_trades(row))
    trade_fields = [
        "label",
        "run_id",
        "trade_index",
        "symbol",
        "status",
        "opened",
        "closed",
        "entry",
        "exit",
        "entry_mcap",
        "exit_mcap",
        "gross",
        "net",
        "pnl",
        "reason",
        "mfe",
        "mae",
        "max_drawdown",
        "end_mark_return",
        "hold_seconds",
    ]
    write_csv(run_dir / "trades.csv", trade_rows, trade_fields)
    write_cohort_summary(run_dir / "cohort_summary.csv", results, trade_rows)

    print(f"benchmark_dir: {run_dir}")
    print_table(results)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
