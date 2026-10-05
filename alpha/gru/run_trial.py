"""CLI: config validation by default; explicit switch required for real training."""
import argparse
from dataclasses import asdict
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
from zoneinfo import ZoneInfo
import torch
from .trial import TrialConfig,inspect,train_and_replay
from .model import AlphaGRU,ModelConfig,save_checkpoint
from .features import Standardizer
from .contract import SCHEMA_VERSION,FEATURES


def write(path,data):
    path.write_text(json.dumps(data,indent=2,allow_nan=False)+'\n')


def daily_rate(path,day):
    data=json.loads(path.read_text())
    start=int(datetime.fromisoformat(day).replace(tzinfo=ZoneInfo('America/Toronto')).timestamp())
    if data['day']!=day or data['quote_asset']!='SOL' or not data['source']:
        raise ValueError('FX day/asset/source mismatch')
    if not start-86400 <= data['available_at_epoch'] <= start:
        raise ValueError('Use a documented rate available by graduation-day start, within preceding 24h')
    rate=float(data['usd_per_quote'])
    if not 0<rate<float('inf'):
        raise ValueError('Invalid daily rate')
    return rate,data


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config',type=Path,required=True)
    parser.add_argument('--fx-json',type=Path)
    parser.add_argument('--run-name')
    parser.add_argument('--any-first-day-coin',action='store_true',help='Choose by storage convenience within earliest day, not earliest graduation')
    parser.add_argument('--execute-training',action='store_true',help='Explicitly run ONE real-coin epoch and frozen replay')
    args=parser.parse_args(argv)
    config=TrialConfig(**json.loads(args.config.read_text()))
    if not args.execute_training:
        print(json.dumps(dict(status='configuration_validated_only',config=asdict(config),
                              training_started=False),indent=2))
        return
    if args.fx_json is None or args.run_name is None or not re.fullmatch(r'[A-Za-z0-9_-]+',args.run_name):
        parser.error('Training requires --fx-json and an alphanumeric --run-name')
    # Lazily import corpus plumbing: help/config validation never reads archives.
    from .archive import earliest_candidates,convenient_first_day_candidates,select_one
    out=Path(__file__).resolve().parents[1]/'generated/gru_trials'/args.run_name
    out.mkdir(parents=True,exist_ok=False)  # never overwrite another weight set
    manifest=dict(status='selecting',schema=SCHEMA_VERSION,features=list(FEATURES),
                  selection='smallest first-day shard' if args.any_first_day_coin else 'earliest graduation',
                  config=asdict(config),model_config=asdict(ModelConfig()),torch_version=str(torch.__version__),
                  passes='price/validation pass, training+frozen-baseline pass, frozen replay pass',
                  training_epochs=1,scaling='fixed transforms only; no fitted standardizer',
                  source_hashes={str(p.name):hashlib.sha256(p.read_bytes()).hexdigest()
                                 for p in Path(__file__).parent.glob('*.py')})
    write(out/'manifest.json',manifest)
    try:
        print('Selecting first eligible coin from earliest cohort',flush=True)
        source,skipped=select_one(convenient_first_day_candidates() if args.any_first_day_coin else earliest_candidates())
        fx,fx_info=daily_rate(args.fx_json,source.day)
        manifest.update(day=source.day,coin=source.coin,skipped=skipped,fx=fx_info,
                        coverage_end_exclusive=source.coverage_end,windows=source.windows,
                        archive_files=[dict(path=str(p),size=p.stat().st_size,mtime_ns=p.stat().st_mtime_ns)
                                       for p in sorted({p for values in source.locations.values() for _,p,_ in values})],
                        decoder_sha256=hashlib.sha256((Path(__file__).parents[1]/'summarize_first10.py').read_bytes()).hexdigest(),
                        status='inspecting')
        write(out/'manifest.json',manifest)
        tape,inspection=inspect(source.transactions,source.graduation,fx,source.coverage_end,config)
        manifest.update(inspection=inspection,status='training')
        write(out/'manifest.json',manifest)
        print(f"Validated {inspection['swaps']} swaps and {inspection['labels']} labels; starting one epoch",flush=True)
        torch.manual_seed(config.seed)
        torch.set_num_threads(1)
        model=AlphaGRU()
        report=train_and_replay(model,source.transactions,source.graduation,fx,tape,inspection,config)
        save_checkpoint(out/'trial.pt',model,Standardizer())
        write(out/'report.json',report)
        manifest['status']='complete'
        write(out/'manifest.json',manifest)
        print(json.dumps(dict(output=str(out),report=report),indent=2))
    except Exception as exc:
        manifest.update(status='failed',error=f'{type(exc).__name__}: {exc}')
        write(out/'manifest.json',manifest)
        raise


if __name__=='__main__':
    main()
