import asyncio,ssl,json,time,sqlite3,collections,certifi,aiohttp
from pathlib import Path
from zeta.execution.config import ROOT,env_file
from zeta.execution.broker import Broker
from zeta.execution.market import WSOL
async def main():
 p=Path('zeta/execution/runtime/live/ledger.sqlite');c=sqlite3.connect('file:'+str(p.resolve())+'?mode=ro',uri=True);s=json.loads(c.execute('select data from snapshot where id=1').fetchone()[0]);c.close();lots=[p for p in s['positions'].values() if p['state'] in ('OPEN','EXIT_REQUIRED','SELL_SUBMITTED','SELL_UNKNOWN')];groups={}
 for p in lots:
  g=groups.setdefault(p['mint'],{'tokens':0,'cost':0});g['tokens']+=p['tokens'];g['cost']+=p['cost_lamports']
 async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=ssl.create_default_context(cafile=certifi.where())),timeout=aiohttp.ClientTimeout(total=10)) as session:
  b=object.__new__(Broker);b.session=session;b.key=env_file(ROOT/'.env')['JUPITER_API_KEY'];fx=await b.fx();rows=[]
  for mint,g in groups.items():
   row={'mint':mint,'tokens':g['tokens'],'entry_cost_lamports':g['cost']}
   try:
    q=await b.request('swap/v2/build',{'inputMint':mint,'outputMint':WSOL,'amount':str(g['tokens']),'taker':s['wallet'],'slippageBps':'100','onlyDirectRoutes':'true'})
    row.update(quoted_output_lamports=int(q['outAmount']),quoted_minimum_lamports=int(q['otherAmountThreshold']),unrealized_quote_pnl_usd=(int(q['outAmount'])-g['cost'])/1e9*fx)
   except Exception as e:row['error']=type(e).__name__
   rows.append(row)
 result={'at':time.time(),'scope':'read-only aggregate exit quote marks, not executed or simulated; wallet inventory may change concurrently','sol_usd':fx,'positions_valued':len(lots),'rows':rows}
 with Path('zeta/execution/evidence/live_observation_20261005/open_quote_marks.jsonl').open('a') as f:f.write(json.dumps(result)+'\n')
 print(json.dumps(result,indent=2))
asyncio.run(main())
