"""Three-minute read-only ledger observer. Does not import the trading runtime."""
import json,time,subprocess,sys,sqlite3,collections
from pathlib import Path
root=Path(__file__).resolve().parents[4]
folder=Path(__file__).parent/str(int(time.time()));folder.mkdir()
paper=root/'zeta/execution/runtime/paper_comparison/1791242367019'
started=time.monotonic();samples=[]
for index in range(13):
 if index:time.sleep(max(0,started+index*15-time.monotonic()))
 output=subprocess.check_output([sys.executable,str(root/'zeta/execution/evidence/live_session_5250/read_only_observer.py')],cwd=root,text=True)
 live=json.loads(output)
 if live['boundary']!=14417:raise RuntimeError('Session changed')
 comparison=json.loads((paper/'comparison.json').read_text())
 c=sqlite3.connect('file:'+str(root/'zeta/execution/runtime/live/ledger.sqlite')+'?mode=ro',uri=True)
 state=json.loads(c.execute('select data from snapshot where id=1').fetchone()[0]);c.close()
 baseline=json.loads((paper/'live_baseline.json').read_text())['account']
 live['net_sol']=(state['gross_pnl_lamports']-baseline['gross_pnl_lamports']-(state['fees_spent']-baseline['fees_spent_lamports']))/1e9
 live['fee_budget_remaining_sol']=state['fees_available']/1e9
 live['new_deposits_sol']=(state['setup_locked']-baseline['setup_locked_lamports'])/1e9
 sample={'at':time.time(),'probe_elapsed':time.monotonic()-started,'live':live,'paper':comparison,'paper_age_seconds':time.time()-comparison['at']}
 samples.append(sample)
 with (folder/'observations.jsonl').open('a') as f:f.write(json.dumps(sample)+'\n')
 (folder/'latest.json').write_text(json.dumps(sample,indent=2))
 print(json.dumps({'probe_elapsed':round(sample['probe_elapsed']),'live_buys':live['buy_fills'],'live_sells':live['sell_fills'],'live_net_sol':live['net_sol'],'live_net_usd':live['net_realized_less_all_fees_usd'],'live_errors':live['error_counts'],'paper_age':round(sample['paper_age_seconds'],2),'paper':[{k:r[k] for k in ('cap','open','closed','valid','attempted_entries','net_realized_sol','skips')} for r in comparison['caps']]}),flush=True)
summary={'seconds':time.monotonic()-started,'samples':len(samples),'start':samples[0],'end':samples[-1],'probe_live_buy_fills':samples[-1]['live']['buy_fills']-samples[0]['live']['buy_fills'],'probe_live_sell_fills':samples[-1]['live']['sell_fills']-samples[0]['live']['sell_fills'],'probe_live_change_net_sol':samples[-1]['live']['net_sol']-samples[0]['live']['net_sol']}
(folder/'summary.json').write_text(json.dumps(summary,indent=2));print('SAVED '+str(folder),flush=True)
