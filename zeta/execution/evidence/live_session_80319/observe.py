"""Session-pinned read-only observer. Never signs, sends or controls runtime."""
import collections,json,math,os,sqlite3,statistics,sys,time
from pathlib import Path
from zeta.execution.ledger import load_state

ROOT=Path(__file__).resolve().parents[4]
FOLDER=Path(__file__).parent
BOUNDARY=80319
PID=33060
FX=120.625  # Read-only prelaunch Coinbase spot; fixed conversion, not current mark.
def distribution(values):
 values=sorted(values)
 return {'n':len(values),'mean':statistics.mean(values),'median':statistics.median(values),
   'p95':values[math.ceil(.95*len(values))-1],'max':max(values)} if values else {'n':0}
def observe():
 now=time.time();db=sqlite3.connect('file:'+str(ROOT/'zeta/execution/runtime/live/ledger.sqlite')+'?mode=ro',uri=True)
 db.execute('begin');s=load_state(db)
 newest=db.execute("select max(id) from events where kind='new_session_requested'").fetchone()[0]
 if newest!=BOUNDARY:db.close();raise RuntimeError('Session changed; observer refuses to follow')
 rows=[(i,at,k,json.loads(d)) for i,at,k,d in db.execute('select id,at,kind,data from events where id>=? order by id',(BOUNDARY,))];db.close()
 fills=[d for _,_,k,d in rows if k=='fill'];buys={d['position']:d for d in fills if d['side']=='buy'};sells=[d for d in fills if d['side']=='sell']
 fees=sum(d['fee_lamports'] for d in fills)+sum(d.get('fee_lamports',0) for _,_,k,d in rows if k=='failed')
 gross=sum(d['quote_lamports']-buys[d['position']]['quote_lamports'] for d in sells if d['position'] in buys)
 active=[p for p in s['positions'].values() if p['state'] not in ('CLOSED','BUY_FAILED')]
 unresolved=[{'position':a['position'],'side':a['side'],'age_seconds':now-(a.get('submitted_at') or a['prepared_at'])} for a in s['attempts'].values() if not a['resolved']]
 health=[(at,d) for _,at,k,d in rows if k=='runtime_health']
 dispatch=[d for _,_,k,d in rows if k=='dispatch_latency']
 count=lambda kind,key:dict(collections.Counter(d.get(key,'unknown') for _,_,k,d in rows if k==kind))
 try:os.kill(PID,0);alive=True
 except ProcessLookupError:alive=False
 errors=[{'id':i,'at':at,'kind':k,**{name:d[name] for name in ('phase','side','stage','reason','error_type','instruction_error') if name in d}} for i,at,k,d in rows if k in ('order_error','worker_error','feed_error','exit_feed_error','prepared_refresh_error','alert')]
 sample={'at':now,'session_boundary':BOUNDARY,'pid':PID,'process_alive':alive,'entry_deadline':s.get('entry_deadline'),
  'entry_seconds_remaining':max(0,s.get('entry_deadline',now)-now),'entry_window_closed':s.get('entry_window_closed'),
  'last_event_id':rows[-1][0],'last_event_age_seconds':now-rows[-1][1],
  'buy_fills':len(buys),'sell_fills':len(sells),'active_states':dict(collections.Counter(p['state'] for p in active)),
  'open_positions':[{'position':p['id'],'mint':p['mint'],'state':p['state'],'cost_sol':p['cost_lamports']/1e9,
    'holding_seconds':now-p['entry_at'] if p.get('entry_at') is not None else None,
    'exit_reason':p.get('exit_reason'),'exit_wait_seconds':now-p['exit_triggered_at'] if p.get('exit_triggered_at') is not None else None} for p in active],
  'unresolved_attempts':unresolved,'gross_realized_sol':gross/1e9,'fees_sol':fees/1e9,'net_realized_less_all_session_fees_sol':(gross-fees)/1e9,
  'net_realized_less_all_session_fees_usd':(gross-fees)/1e9*FX,'usd_conversion':{'sol_usd':FX,'basis':'fixed prelaunch Coinbase SOL/USD; excludes open-position mark and FX revaluation'},
  'new_deposits_sol':sum(d.get('setup_lamports',0) for d in fills)/1e9,
  'available_fee_funds_sol':max(0,s['fees_available']-s.get('fee_deficit_lamports',0))/1e9,'fee_deficit_lamports':s.get('fee_deficit_lamports',0),
  'failed_attempts':sum(k=='failed' for _,_,k,_ in rows),'skipped_signals':count('skipped','reason'),'unsent_cancellations':count('unsent_cancelled','reason'),
  'dispatch_seconds':{side:{metric:distribution([d[metric] for d in dispatch if d['side']==side and metric in d]) for metric in ('trigger_to_send_seconds','trigger_to_rpc_acceptance_seconds','submit_rpc_seconds','local_build_sign_seconds')} for side in ('buy','sell')},
  'observed_confirmed_fill_seconds':{side:distribution([d['measurements']['trigger_to_observed_seconds'] for d in fills if d['side']==side and d.get('measurements',{}).get('trigger_to_observed_seconds') is not None]) for side in ('buy','sell')},
  'worker_queue_seconds':{side:distribution([d['queue_seconds'] for _,_,k,d in rows if k=='worker_started' and d['side']==side]) for side in ('buy','sell')},
  'latest_health':health[-1][1] if health else None,'health_age_seconds':now-health[-1][0] if health else None,'safe_errors':errors,
  'drain_complete':any(k=='drain_complete' for _,_,k,_ in rows)}
 previous=json.loads((FOLDER/'latest.json').read_text()) if (FOLDER/'latest.json').exists() else None
 if previous:sample['delta']={k:sample[k]-previous[k] for k in ('buy_fills','sell_fills','failed_attempts','net_realized_less_all_session_fees_sol','fee_deficit_lamports')}
 (FOLDER/'latest.json').write_text(json.dumps(sample,indent=2)+'\n')
 with (FOLDER/'observations.jsonl').open('a') as output:output.write(json.dumps(sample)+'\n')
 if not alive and not active and not unresolved and sample['drain_complete']:
  (FOLDER/'final_totals.json').write_text(json.dumps(sample,indent=2)+'\n')
 return sample
if __name__=='__main__':
 seconds=float(sys.argv[1]) if len(sys.argv)>1 else 0
 start=time.monotonic();index=0
 while True:
  sample=observe()
  if index%6==0 or sample['drain_complete']:
   print(json.dumps({k:sample[k] for k in ('at','process_alive','entry_seconds_remaining','buy_fills','sell_fills','active_states','failed_attempts','unsent_cancellations','net_realized_less_all_session_fees_usd','drain_complete')}),flush=True)
  if time.monotonic()-start>=seconds or sample['drain_complete']:break
  index+=1;time.sleep(min(5,max(0,seconds-(time.monotonic()-start))))
