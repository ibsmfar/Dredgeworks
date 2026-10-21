"""Prepare manifests only. Never trains, signs, submits or opens raw archives."""
import argparse,hashlib,json,time
from pathlib import Path
from .protocol import protocol
ROOT=Path(__file__).resolve().parents[3]

def read(path):return json.loads(path.read_text())
def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('command',choices=['prepare']);p.add_argument('--archive-root',type=Path);a=p.parse_args()
 evidence=ROOT/'zeta/execution/evidence/live_session_80319/final_totals.json';frozen=ROOT/'zeta/research/FROZEN_CURRENT.json'
 x=read(evidence);cal=dict(session_boundary=80319,successful_buys=x['buy_fills'],successful_sells=x['sell_fills'],
  dispatch=x['dispatch_seconds'],observed_confirmed=x['observed_confirmed_fill_seconds'],
  fees=dict(total_lamports=round(x['fees_sol']*1e9),submitted=x['buy_fills']+x['sell_fills']+x['failed_attempts'],failed_attempts=x['failed_attempts']),
  limitations=['Successful fills only for timing distribution; failed attempts have separate outcomes','Observation delay is not exact execution landing delay','Feed delay cannot be obtained by subtracting whole-second blockTime without quantization error'])
 genesis=ROOT/'zeta/generated/zeta_unseen_replay_20261004_v1'
 report=protocol(read(frozen),cal);report['at']=time.time();report['sources']={str(q.relative_to(ROOT)):digest(q) for q in [frozen,evidence,genesis/'protocol.json',genesis/'cohort.json']}
 archive=a.archive_root
 report['archive']={'root':str(archive.resolve()) if archive else None,'directory_exists':archive.is_dir() if archive else False,'raw_data_inspected':False}
 report['local_artifacts']={str(q.relative_to(ROOT)):q.exists() for q in [genesis/'candidates.npz',genesis/'bankroll100/all_coins.npz',ROOT/'zeta/generated/zeta_unseen_20261004_v1/cohort.json']}
 out=ROOT/'zeta/generated/zeta_v2_setup';out.mkdir(exist_ok=True);(out/'protocol.json').write_text(json.dumps(report,indent=2)+'\n')
 for variant in report['variants']:
  folder=out/variant['name'].lower().replace(' ', '_').replace('.', '_');folder.mkdir(exist_ok=True)
  (folder/'protocol.json').write_text(json.dumps({**report,'selected_variant':variant},indent=2)+'\n')
 print(json.dumps({'status':report['status'],'variants':[v['name'] for v in report['variants']],'archive':report['archive'],'manifest':str(out/'protocol.json'),'pending':report['pending']},indent=2))
if __name__=='__main__':main()
