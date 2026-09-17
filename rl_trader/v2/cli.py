from __future__ import annotations

import argparse
import json
from pathlib import Path

from .data import prepare_split, sync_retired_campaigns
from .training import evaluate_checkpoint, train


def _sync(args: argparse.Namespace) -> None:
    print(json.dumps(sync_retired_campaigns(
        Path(args.collector_db), Path(args.trajectory_store)
    ), indent=2, sort_keys=True))


def _prepare(args: argparse.Namespace) -> None:
    print(json.dumps(prepare_split(
        Path(args.trajectory_store), Path(args.output),
        train_fraction=args.train_fraction,
        validation_fraction=args.validation_fraction,
        replace=args.replace,
    ), indent=2, sort_keys=True))


def _train(args: argparse.Namespace) -> None:
    print(json.dumps(train(
        Path(args.trajectory_store), Path(args.split), Path(args.scaler),
        Path(args.output), iterations=args.iterations,
        evaluate_every=args.evaluate_every, device_name=args.device,
        representation_checkpoint=(
            Path(args.representation_checkpoint)
            if args.representation_checkpoint else None
        ),
    ), indent=2, sort_keys=True))


def _evaluate(args: argparse.Namespace) -> None:
    if args.partition == "test" and not args.unlock_test:
        raise SystemExit(
            "refusing to inspect the held-out test set without --unlock-test"
        )
    result = evaluate_checkpoint(
        Path(args.trajectory_store), Path(args.split), Path(args.scaler),
        Path(args.checkpoint), args.partition, args.device,
    )
    if args.output:
        Path(args.output).write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(json.dumps(result, indent=2, sort_keys=True))


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description="RL coin agent v2 replay trainer")
    commands = result.add_subparsers(dest="command", required=True)
    sync = commands.add_parser("sync", help="materialize newly retired collector campaigns")
    sync.add_argument("--collector-db", required=True)
    sync.add_argument("--trajectory-store", required=True)
    sync.set_defaults(function=_sync)
    prepare = commands.add_parser("prepare", help="freeze split and fit train-only scaler")
    prepare.add_argument("--trajectory-store", required=True)
    prepare.add_argument("--output", required=True)
    prepare.add_argument("--train-fraction", type=float, default=0.70)
    prepare.add_argument("--validation-fraction", type=float, default=0.15)
    prepare.add_argument("--replace", action="store_true")
    prepare.set_defaults(function=_prepare)
    training = commands.add_parser("train", help="train recurrent PPO on replay campaigns")
    training.add_argument("--trajectory-store", required=True)
    training.add_argument("--split", required=True)
    training.add_argument("--scaler", required=True)
    training.add_argument("--output", required=True)
    training.add_argument("--iterations", type=int, default=100)
    training.add_argument("--evaluate-every", type=int, default=10)
    training.add_argument("--device", default="auto")
    training.add_argument("--representation-checkpoint")
    training.set_defaults(function=_train)
    evaluation = commands.add_parser("evaluate", help="evaluate a frozen checkpoint")
    evaluation.add_argument("--trajectory-store", required=True)
    evaluation.add_argument("--split", required=True)
    evaluation.add_argument("--scaler", required=True)
    evaluation.add_argument("--checkpoint", required=True)
    evaluation.add_argument(
        "--partition", choices=("train", "validation", "test"), required=True
    )
    evaluation.add_argument("--device", default="auto")
    evaluation.add_argument("--output")
    evaluation.add_argument(
        "--unlock-test", action="store_true",
        help="explicitly permit the one-time held-out test evaluation",
    )
    evaluation.set_defaults(function=_evaluate)
    return result


def main() -> None:
    args = parser().parse_args()
    args.function(args)


if __name__ == "__main__":
    main()
