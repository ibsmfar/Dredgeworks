"""Local bookkeeping only. Uses saved finalized chain evidence; never signs/sends."""
import json,sqlite3,copy,hashlib
from pathlib import Path
from collections import defaultdict
from zeta.execution.engine import Engine,OPEN
from zeta.execution.ledger import Ledger
from zeta.execution.config import Settings,PILOT_LIMITS
from zeta.execution.broker import actual_fill
folder=Path('zeta/execution/evidence/manual_reconciliation_20261005')
h=json.loads((folder/'history.json').read_text());path=Path('zeta/execution/runtime/live/ledger.sqlite')
# Acquiring the normal lock refuses changes if an engine is running.
ledger=Ledger(path)
try:
 original=ledger.load();s=copy.deepcopy(original)
 if s.get('manual_reconciliation_event'):raise RuntimeError('Already reconciled')
 assert s['entry_window_closed']
 assert s['initial_balance']+sum(r['wallet_delta'] for r in h['rows'])==h['balance']
 assert all(int(a['account']['data']['parsed']['info']['tokenAmount']['amount'])==0 for a in h['token_accounts'])
 rows={r['signature']:r for r in h['rows']};changes=[]
 for sig,a in s['attempts'].items():
  if a['resolved']:continue
  p=s['positions'][a['position']];r=rows.get(sig)
  if r:
   assert a['side']=='buy' and r['error'] is None
   receipt=json.loads((folder/(sig+'.json')).read_text());f=actual_fill(receipt,s['wallet'],p['mint'],'buy')
   old=p['cost_lamports'];p.update(state='OPEN',tokens=f['tokens'],cost_lamports=f['quote_lamports'],entry_at=f['at'],entry_price=f['quote_lamports']/f['tokens'],entry_usd_per_sol=p['signal_usd_per_sol'],attempt=None)
   a.update(resolved=True,landed_at=f['at'],reconciliation='confirmed_buy_over_reservation')
   changes.append({'kind':'confirmed_buy','position':p['id'],'signature':sig,'old_reserved':old,'actual_cost':f['quote_lamports'],'tokens':f['tokens']})
  else:
   assert h['pending'][sig] is None and h['height']>a['last_valid_height']
   assert a['side']=='sell'
   a.update(resolved=True,reconciliation='finalized_expired_unlanded');p.update(state='EXIT_REQUIRED',attempt=None)
   changes.append({'kind':'expired_unlanded','position':p['id'],'signature':sig,'finalized_height':h['height'],'last_valid_height':a['last_valid_height']})
 for r in sorted((r for r in h['rows'] if not r['known']),key=lambda r:r['at']):
  assert r['error'] is None and len(r['tokens'])==1 and r['created_deposits']==r['closed_balances']==0
  mint,delta=next(iter(r['tokens'].items()));assert delta<0
  lots=sorted((p for p in s['positions'].values() if p['state'] in OPEN and p['mint']==mint and p['tokens']>0),key=lambda p:(p['entry_at'],p['id']))
  total=sum(p['tokens'] for p in lots);assert total==-delta,(mint,total,delta)
  proceeds=r['wallet_delta']+r['fee'];remaining=proceeds
  for n,p in enumerate(lots):
   tokens=p['tokens'];allocated=remaining if n==len(lots)-1 else proceeds*tokens//total;remaining-=allocated
   changes.append({'kind':'manual_close','position':p['id'],'signature':r['signature'],'tokens':tokens,'proceeds':allocated,'cost':p['cost_lamports'],'allocation':'token_quantity_pro_rata_integer_remainder_last'})
   p.update(state='CLOSED',tokens=0,fee_reserve=0,exit_at=r['at'],exit_lamports=allocated,gross_pnl_lamports=allocated-p['cost_lamports'],original_exit_reason=p.get('exit_reason'),exit_reason='manual_sale',manual_sale_signature=r['signature'],attempt=None)
  assert remaining==0
 for p in s['positions'].values():
  if p['state']=='BUY_RESERVED':
   assert p['attempt'] is None
   p.update(state='BUY_FAILED',fee_reserve=0,reconciliation='unsent_at_stop')
   changes.append({'kind':'cancel_unsent','position':p['id']})
 assert not any(p['state'] in OPEN for p in s['positions'].values())
 assert not any(not a['resolved'] for a in s['attempts'].values())
 s['fees_reserved']=0;s['fees_spent']=sum(r['fee'] for r in h['rows']);s['setup_locked']=sum(r['created_deposits']-r['closed_balances'] for r in h['rows'])
 s['fees_available']=s['fee_initial']-s['fees_spent']-s['setup_locked']
 s['gross_pnl_lamports']=sum(p.get('gross_pnl_lamports',0) for p in s['positions'].values() if p['state']=='CLOSED')
 s['cash']=s['trading_initial']+s['gross_pnl_lamports']
 assert s['cash']+s['fees_available']+s['protected_lamports']==h['balance'],(s['cash']+s['fees_available']+s['protected_lamports'],h['balance'])
 engine=Engine(ledger,Settings(**PILOT_LIMITS));engine.state=s;engine.check()
 report={'balance':h['balance'],'cash':s['cash'],'fees_available':s['fees_available'],'protected_lamports':s['protected_lamports'],'fees_spent':s['fees_spent'],'setup_locked':s['setup_locked'],'gross_pnl_lamports':s['gross_pnl_lamports'],'net_pnl_lamports':s['gross_pnl_lamports']-s['fees_spent'],'changes':changes,'accounting_note':'Manual sale proceeds are wallet delta plus network fee; embedded service charges and explicit tips remain deducted from proceeds. Pooled lot allocation is bookkeeping, not separate observed sale prices.'}
 (folder/'proposal.json').write_text(json.dumps(report,indent=2)+'\n')
 print(json.dumps({k:v for k,v in report.items() if k!='changes'},indent=2));print('changes',len(changes))
 import sys
 if '--apply' in sys.argv:
  backup=sqlite3.connect(folder/'ledger_before.sqlite');ledger.db.backup(backup);backup.close()
  digest=hashlib.sha256((folder/'history.json').read_bytes()).hexdigest();s['manual_reconciliation_event']=digest
  ledger.commit(s,'manual_reconciliation',dict(report,evidence_sha256=digest))
  check=Engine(ledger,Settings(**PILOT_LIMITS));check.check();assert check.state==s
  (folder/'applied.json').write_text(json.dumps(dict(report,evidence_sha256=digest),indent=2)+'\n')
  print('Applied and verified local accounting; no chain actions.')
finally:ledger.close()
