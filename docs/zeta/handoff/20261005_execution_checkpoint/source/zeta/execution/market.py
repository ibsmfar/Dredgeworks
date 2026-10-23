"""Post-execution PumpSwap observations and new-graduation discovery."""
import base64,struct,time
from collections import OrderedDict
from .base58 import b58encode,b58decode
from .pump_events import transaction_events,PROGRAM,EVENT_CPI_PREFIX
from .features import Features,Swap
from .versions import normalize

WSOL='So11111111111111111111111111111111111111112'
PUMP='6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P'
MIGRATION='39azUYFWPz3VHgKCf3VChUwbpURdCHRxjWVowf5jUJjg'
DISC=bytes([189,233,93,185,92,148,234,148])

def migrations(tx):
    raws=[];stack=[]
    for group in tx['meta'].get('innerInstructions') or []:
        for ix in group['instructions']:
            if ix.get('programId')==PUMP and ix.get('data'):
                b=b58decode(ix['data'])
                if b.startswith(EVENT_CPI_PREFIX+DISC):raws.append(b[8:])
    if not raws:
        for line in tx['meta'].get('logMessages') or []:
            if line.startswith('Program ') and ' invoke [' in line:stack.append(line.split()[1])
            elif line.startswith('Program ') and (' success' in line or ' failed:' in line):
                if stack:stack.pop()
            elif line.startswith('Program data: ') and stack and stack[-1]==PUMP:
                b=base64.b64decode(line[14:],validate=True)
                if b.startswith(DISC):raws.append(b)
    for b in raws:
        if len(b) not in (192,224):raise ValueError('Unrecognized migration layout')
        # Legacy migration is SOL-only; newer layout appends explicit quote mint.
        yield {'mint':b58encode(b[40:72]),'pool':b58encode(b[160:192]),
               'start':struct.unpack_from('<q',b,152)[0],
               'quote':b58encode(b[192:224]) if len(b)==224 else WSOL}

class Market:
    def __init__(self):
        self.coins={};self.seen=OrderedDict();self.last_slot=-1;self.sequence=0;self.marks={};self.gaps=0
    def disconnected(self):
        self.gaps+=1
        for c in self.coins.values():c['eligible']=False
        # Old coins need a verified backfill before re-entry. New graduations can initialize cleanly.
    def consume(self,tx,slot,usd_per_sol,received_at):
        tx=normalize(tx)
        if tx['meta'].get('err') is not None:return []
        signature=tx['transaction']['signatures'][0]
        if signature in self.seen:return []
        if slot<self.last_slot:
            self.disconnected();raise ValueError('Slot reversal; affected histories disabled')
        self.last_slot=slot;self.sequence+=1;self.seen[signature]=slot
        while self.seen and next(iter(self.seen.values())) < slot-512:self.seen.popitem(last=False)
        for m in migrations(tx):
            if m['quote']!=WSOL or m['pool'] in self.coins:continue
            self.coins[m['pool']]={**m,'eligible':True,'features':Features(m['start'],usd_per_sol),'first':True}
        es=transaction_events(tx);by_pool={}
        for e in es:
            if e.get('event') in ('BuyEvent','SellEvent'):by_pool.setdefault(e['pool'],[]).append(e)
        signals=[]
        for pool,ev in by_pool.items():
            c=self.coins.get(pool)
            if not c:continue
            try:
                ds={b['uiTokenAmount']['decimals'] for k in ('preTokenBalances','postTokenBalances') for b in tx['meta'].get(k,[]) if b['mint']==c['mint']}
                if len(ds)!=1:raise ValueError('Missing/ambiguous mint decimals')
                decimals=ds.pop();swaps=[]
                times={e['timestamp'] for e in ev}
                if len(times)!=1:raise ValueError('Inconsistent transaction event times')
                t=times.pop()
                for e in ev:
                    buy=e['event']=='BuyEvent';q=e['quote_amount_in_with_lp_fee']-e['lp_fee'] if buy else e['quote_amount_out']
                    base=e['base_amount_out'] if buy else e['base_amount_in']
                    reserve=e['pool_quote_token_reserves']+(e['quote_amount_in_with_lp_fee'] if buy else -e['quote_amount_out']+e['lp_fee'])
                    swaps.append(Swap(buy,q/1e9,base/10**decimals,reserve/1e9))
                if c['first']:
                    # Frozen eligibility rejects an opening buy of >=100 SOL.
                    c['first']=False
                    if swaps[0].buy and swaps[0].quote_amount>=100:c['eligible']=False
                last=swaps[-1]
                if last.quote_amount>0 and last.token_amount>0:
                    self.marks[c['mint']]=(last.quote_amount*1e9/(last.token_amount*10**decimals),received_at)
                if not c['eligible'] or t-c['start']>=43200:continue
                row,scorable=c['features'].update(t,(slot,self.sequence),swaps)
                if scorable:signals.append({'signal':signature+':'+c['mint'],'mint':c['mint'],'row':row,
                    'received_at':received_at,'price':self.marks[c['mint']][0],'decimals':decimals})
            except (ValueError,KeyError,OverflowError):
                c['eligible']=False
                raise ValueError('Incomplete coin state; coin disabled') from None
        # Release old history; retain price marks for exits separately.
        self.coins={pool:c for pool,c in self.coins.items() if received_at-c['start']<43200}
        return signals
