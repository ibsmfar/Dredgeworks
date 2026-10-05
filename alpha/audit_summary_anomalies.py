"""Read-only raw-source diagnosis; retain small evidence summaries only."""
import json
from collections import Counter
import summarize_first10 as s

day, coins, windows = s.select(10, 30)
locations = s.locate(day, windows)
summary = json.loads((s.HERE/'generated/coins_11_40/summary.json').read_text())
targets = {c['mint']: c.get('tails',{}).get('return_since_start',{}).get('signature') for c in summary['coins']}
output = []
for coin in coins:
    audit = dict(mint=coin['mint'],pool=coin['pool'],quote_mint=coin['quote_mint'],
                 graduation=coin['migrated_epoch'],first=[],tail=[],reserve_failures=[],usdc=[])
    groups = Counter()
    event_count = 0
    for w in [w for w in windows if w['mint']==coin['mint']]:
        pages = sorted(locations[w['id']])
        with pages[0][1].open('rb') as f:
            for _,_,offset in pages:
                h,raw,_=s.decode_record(f,offset)
                txs=json.loads(s.zstandard.ZstdDecompressor().decompress(raw))['transactions']
                for tx in txs:
                    es=[e for e in s.transaction_events(tx) if e.get('pool')==coin['pool']]
                    sig=s.transaction_signature(tx)
                    relevant=[b for b in tx['meta'].get('postTokenBalances',[]) if b.get('owner')==coin['pool']]
                    if coin['quote_mint'] != s.WSOL_MINT and len(audit['usdc'])<3:
                        audit['usdc'].append(dict(signature=sig,slot=tx['slot'],events=es,balances=relevant))
                    for i,e in enumerate(es):
                        if e['event'] not in ('BuyEvent','SellEvent'): continue
                        buy=e['event']=='BuyEvent'
                        projected=e['pool_quote_token_reserves']+(e['quote_amount_in_with_lp_fee'] if buy else -e['quote_amount_out']+e['lp_fee'])
                        next_e=es[i+1] if i+1<len(es) else None
                        final=[int(b['uiTokenAmount']['amount']) for b in relevant if b['mint']==coin['quote_mint']]
                        actual=next_e.get('pool_quote_token_reserves') if next_e else (final[0] if len(final)==1 else None)
                        record=dict(signature=sig,slot=tx['slot'],transaction_index=tx.get('transactionIndex'),
                                    block_time=tx['blockTime'],event_index=i,event=e,projected=projected,actual=actual,
                                    next_event=next_e,final_pool_balances=relevant)
                        if event_count<3: audit['first'].append(record)
                        if sig==targets[coin['mint']]: audit['tail'].append(record)
                        event_count+=1
                        if projected!=actual:
                            delta=None if actual is None else actual-projected
                            groups[str((e['event'],e.get('ix_name'),delta,
                                        e.get('lp_fee'),e.get('coin_creator_fee'),
                                        next_e.get('event') if next_e else None,
                                        next_e.get('real_quote_reserves_after') == projected if next_e else None,
                                        final[0] == projected if len(final)==1 else None))]+=1
                            if len(audit['reserve_failures'])<3: audit['reserve_failures'].append(record)
    audit['failure_groups']=dict(groups)
    audit['swap_events']=event_count
    output.append(audit)
    print(coin['mint'],event_count,sum(groups.values()),flush=True)
(s.HERE/'generated/coins_11_40/anomaly_audit.json').write_text(json.dumps(output,indent=2)+'\n')
