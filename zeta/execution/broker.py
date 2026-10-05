"""Jupiter V2 instruction construction and Helius RPC submission.

No network calls on import. Signed transaction is journaled before sending.
Confirmed post-balances are authoritative, never an RPC submission response.
"""
import asyncio,base64,math,time
from solders.pubkey import Pubkey
from solders.instruction import Instruction,AccountMeta
from solders.message import MessageV0,to_bytes_versioned
from solders.hash import Hash
from solders.transaction import VersionedTransaction
from solders.address_lookup_table_account import AddressLookupTableAccount
from solders.compute_budget import set_compute_unit_limit,set_compute_unit_price
from .market import WSOL
from .versions import normalize

JUPITER='JUP6LkbZbjS1jKKwapdHNy74zcZ3tLUZoi5QNyVTaV4'
SYSTEM='11111111111111111111111111111111'
TOKEN='TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA'
TOKEN22='TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb'
ATA='ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL'

class Broker:
    def __init__(self,session,rpc,keypair,jupiter_key,settings):
        settings.require_live_limits()
        self.session,self.rpc,self.keypair,self.key,self.settings=session,rpc,keypair,jupiter_key,settings
        self.owner=str(keypair.pubkey())
    async def request(self,path,params):
        try:
            async with self.session.get('https://api.jup.ag/'+path,params=params,headers={'x-api-key':self.key}) as r:
                if r.status!=200:raise RuntimeError('Jupiter HTTP '+str(r.status))
                d=await r.json()
        except RuntimeError:raise
        except Exception:raise RuntimeError('Jupiter transport failure') from None
        if d.get('error'):raise RuntimeError('Jupiter rejected request')
        return d
    async def fx(self):
        d=await self.request('price/v3',{'ids':WSOL});p=float(d[WSOL]['usdPrice'])
        if not math.isfinite(p) or p<=0:raise ValueError('Invalid SOL/USD')
        return p
    async def build(self,p,side):
        amount=p['cost_lamports'] if side=='buy' else p['tokens']
        im,om=(WSOL,p['mint']) if side=='buy' else (p['mint'],WSOL)
        q=await self.request('swap/v2/build',{'inputMint':im,'outputMint':om,'amount':str(amount),'taker':self.owner,
                 'slippageBps':str(self.settings.slippage_bps)})
        if (q['inputMint'],q['outputMint'],int(q['inAmount']),q['swapMode'])!=(im,om,amount,'ExactIn'):
            raise ValueError('Quote intent mismatch')
        out=int(q['outAmount']);minimum=int(q['otherAmountThreshold'])
        if out<=0 or minimum<=0 or minimum<out*(10000-self.settings.slippage_bps)//10000:
            raise ValueError('Quote minimum output exceeds tolerance')
        if q.get('tipInstruction') or q.get('otherInstructions'):raise ValueError('Unexpected ancillary instructions')
        if q['swapInstruction']['programId']!=JUPITER:raise ValueError('Unexpected swap program')
        ixs=q.get('setupInstructions',[])+[q['swapInstruction']]+([q['cleanupInstruction']] if q.get('cleanupInstruction') else [])
        compiled=[];native_transfer=0
        for ix in ixs:
            program=ix['programId'];data=base64.b64decode(ix['data'],validate=True);accounts=ix['accounts']
            if any(a['isSigner'] and a['pubkey']!=self.owner for a in accounts):raise ValueError('Unexpected signer')
            if program not in (JUPITER,SYSTEM,TOKEN,TOKEN22,ATA):raise ValueError('Unexpected instruction program')
            if program==SYSTEM:
                if len(data)!=12 or int.from_bytes(data[:4],'little')!=2:raise ValueError('Unsupported system instruction')
                native_transfer+=int.from_bytes(data[4:],'little')
                if accounts[0]['pubkey']!=self.owner:raise ValueError('Unexpected transfer payer')
                # Wrap SOL only to our associated WSOL account.
                expected=Pubkey.find_program_address([bytes(self.keypair.pubkey()),bytes(Pubkey.from_string(TOKEN)),bytes(Pubkey.from_string(WSOL))],Pubkey.from_string(ATA))[0]
                if accounts[1]['pubkey']!=str(expected):raise ValueError('Unexpected native transfer destination')
            if program in (TOKEN,TOKEN22):
                if not data or data[0] not in (9,17):raise ValueError('Unsupported token operation')
                if data[0]==9 and (accounts[1]['pubkey']!=self.owner or accounts[2]['pubkey']!=self.owner):raise ValueError('Unsafe cleanup')
            if program==ATA:
                if data not in (b'',b'\x01') or accounts[0]['pubkey']!=self.owner or accounts[2]['pubkey']!=self.owner:
                    raise ValueError('Unexpected associated-account owner')
                if accounts[3]['pubkey'] not in (WSOL,p['mint']):raise ValueError('Unexpected setup mint')
            compiled.append(Instruction(Pubkey.from_string(program),data,[AccountMeta(Pubkey.from_string(a['pubkey']),a['isSigner'],a['isWritable']) for a in accounts]))
        if native_transfer>(amount if side=='buy' else 0):raise ValueError('Excess native transfers')
        # Outgoing v0 remains supported. Read side separately accepts legacy/v0/v1.
        alts=[AddressLookupTableAccount(Pubkey.from_string(k),[Pubkey.from_string(a) for a in v]) for k,v in (q.get('addressesByLookupTableAddress') or {}).items()]
        block=await self.rpc.call('getLatestBlockhash',[{'commitment':'confirmed'}]);height=block['value']['lastValidBlockHeight']
        limit=1_400_000
        price=max(0,(self.settings.max_fee_lamports-5000)*1_000_000//limit)
        msg=MessageV0.try_compile(self.keypair.pubkey(),[set_compute_unit_limit(limit),set_compute_unit_price(price),*compiled],alts,Hash.from_string(block['value']['blockhash']))
        fee=(await self.rpc.call('getFeeForMessage',[base64.b64encode(to_bytes_versioned(msg)).decode(),{'commitment':'confirmed'}]))['value']
        if fee is None or fee>self.settings.max_fee_lamports:raise ValueError('Fee exceeds ceiling')
        signed=VersionedTransaction(msg,[self.keypair]);wire=base64.b64encode(bytes(signed)).decode()
        before=(await self.rpc.call('getBalance',[self.owner,{'commitment':'processed'}]))['value']
        sim=(await self.rpc.call('simulateTransaction',[wire,{'encoding':'base64','sigVerify':True,'commitment':'processed','accounts':{'encoding':'base64','addresses':[self.owner]}}]))['value']
        if sim.get('err') is not None:raise ValueError('Swap simulation failed')
        after=sim['accounts'][0]['lamports']
        max_debit=(amount if side=='buy' else 0)+fee+self.settings.max_setup_lamports
        if before-after>max_debit:raise ValueError('Simulated wallet debit exceeds reservation')
        if after < p['protected_lamports']:raise ValueError('Protected wallet reserve would be breached')
        return {'signature':str(signed.signatures[0]),'wire':wire,'last_valid_height':height,
                'quote':{'input_mint':im,'output_mint':om,'input_amount':amount,'expected_output':out,'minimum_output':minimum,
                         'fee_lamports':fee,'created_at':time.time(),'route':q.get('routePlan',[])}}
    async def submit(self,wire):
        return await self.rpc.call('sendTransaction',[wire,{'encoding':'base64','skipPreflight':False,'preflightCommitment':'processed','maxRetries':0}])
    async def resolve(self,attempt):
        sig=attempt['signature']
        st=(await self.rpc.call('getSignatureStatuses',[[sig],{'searchTransactionHistory':True}]))['value'][0]
        if st and st.get('confirmationStatus') in ('confirmed','finalized'):
            tx=await self.rpc.transaction(sig)
            if tx is not None:return ('transaction',tx)
        if st is None:
            height=await self.rpc.call('getBlockHeight',[{'commitment':'finalized'}])
            if height>attempt['last_valid_height']:
                # Recheck history after finalized expiry before releasing funds.
                again=(await self.rpc.call('getSignatureStatuses',[[sig],{'searchTransactionHistory':True}]))['value'][0]
                if again is None:return ('expired',None)
        return ('unknown',None)


def actual_fill(tx,owner,mint,side):
    tx=normalize(tx);meta=tx['meta'];keys=[x['pubkey'] if isinstance(x,dict) else x for x in tx['transaction']['message']['accountKeys']]
    idx=keys.index(owner);fee=int(meta['fee'])
    if meta.get('err') is not None:return {'failed':True,'fee':fee}
    def tokens(field):return sum(int(b['uiTokenAmount']['amount']) for b in meta.get(field,[]) if b.get('owner')==owner and b['mint']==mint)
    delta=tokens('postTokenBalances')-tokens('preTokenBalances')
    # Newly created accounts retain rent; subtract from spend, not trading PnL.
    setup=sum(post for i,(pre,post) in enumerate(zip(meta['preBalances'],meta['postBalances'])) if pre==0 and post>0 and i!=idx)
    # A reclaimed account deposit must be recorded explicitly, not treated as swap proceeds.
    refund=sum(pre for i,(pre,post) in enumerate(zip(meta['preBalances'],meta['postBalances'])) if pre>0 and post==0 and i!=idx)
    wallet_delta=meta['postBalances'][idx]-meta['preBalances'][idx]
    if refund:raise ValueError('Account refund requires explicit deposit reconciliation')
    quote=(-wallet_delta-fee-setup) if side=='buy' else (wallet_delta+fee+setup)
    if (side=='buy' and delta<=0) or (side=='sell' and delta>=0) or quote<0:raise ValueError('Unexpected wallet fill deltas')
    return {'failed':False,'tokens':abs(delta),'quote_lamports':quote,'fee':fee,'setup':setup,'at':tx.get('blockTime')}
