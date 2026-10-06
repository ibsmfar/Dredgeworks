import json
from pathlib import Path
from zeta.execution.direct_pumpswap import quote
base=Path('zeta/execution/runtime/exit_diagnostic/1791260126');lots=[x for x in json.loads((base/'lots.json').read_text()) if 'baseline' in x['policies']];by={}
for i,p in enumerate(lots):by.setdefault(p['pool'],[]).append((i,p))
found={}
for line in (base/'replay_inputs.jsonl').open():
 r=json.loads(line)
 if r['kind']!='snapshots':continue
 for pool,s in r['data'].items():
  for i,p in by.get(pool,[]):
   if s['observed_at']<=p['entry_at'] and (i not in found or s['observed_at']>found[i]['observed_at']):found[i]=s
out=[]
for i,s in found.items():
 p=lots[i]
 if p['entry_at']-s['observed_at']>2:continue
 pr=s['pricing'];tokens=quote(*pr,p['cost'],'buy')
 if tokens!=p['tokens']:continue
 immediate=quote(*pr,tokens,'sell')
 adjusted=list(pr);adjusted[3]-=tokens;adjusted[4]+=p['cost'];with_impact=quote(*adjusted,tokens,'sell')
 out.append({'mint':p['mint'],'signal':p['signal'],'instant_unchanged_pool_return':immediate/p['cost']-1,'approx_buy_updated_pool_return':with_impact/p['cost']-1,'tokens_fraction_of_base':tokens/pr[3],'actual_model_return':p['policies']['baseline']['return'],'cost':p['cost'],'entry_pricing':pr})
folder=Path(__file__).parent;(folder/'instant_roundtrips.json').write_text(json.dumps(out,indent=2))
print('reproduced_entries',len(out),'belowminus10',sum(x['instant_unchanged_pool_return']<-.1 for x in out))
for x in sorted(out,key=lambda x:x['instant_unchanged_pool_return'])[:10]:print(x['mint'][:8],*[round(x[k],4) for k in ['instant_unchanged_pool_return','approx_buy_updated_pool_return','tokens_fraction_of_base','actual_model_return']])
