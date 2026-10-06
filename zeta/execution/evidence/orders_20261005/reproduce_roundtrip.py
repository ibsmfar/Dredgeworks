import asyncio,ssl,json,certifi,aiohttp,base64,time
from pathlib import Path
from solders.pubkey import Pubkey
from solders.instruction import Instruction,AccountMeta
from solders.message import MessageV0
from solders.hash import Hash
from solders.transaction import VersionedTransaction
from solders.signature import Signature
from solders.address_lookup_table_account import AddressLookupTableAccount
from solders.compute_budget import set_compute_unit_limit,set_compute_unit_price
from zeta.execution.config import api_key,env_file,ROOT
from zeta.execution.transport import RPC
from zeta.execution.broker import Broker
from zeta.execution.order_validation import validate_order,WSOL
async def main():
 out=Path('zeta/execution/evidence/orders_20261005');pin=json.loads(Path('zeta/execution/runtime/funding.json').read_text());owner=pin['wallet'];mint='B2hMdbYBG5nNfR5iQweqYoSnwfXEi5HRc1q9hHTvpump';pool='DREbuv4GwHUDfsVf9vh2pumZgkjwUm7pqacQ4Ypfkd6y'
 async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=ssl.create_default_context(cafile=certifi.where())),timeout=aiohttp.ClientTimeout(total=20)) as s:
  rpc=RPC(s,api_key());b=object.__new__(Broker);b.session=s;b.key=env_file(ROOT/'.env')['JUPITER_API_KEY'];amount=int(.5/await b.fx()*1e9);quotes=[]
  for side in ('buy','sell'):
   im,om=(WSOL,mint) if side=='buy' else (mint,WSOL)
   q=await b.request('swap/v2/build',{'inputMint':im,'outputMint':om,'amount':str(amount),'taker':owner,'slippageBps':'100','onlyDirectRoutes':'true'})
   validate_order(q,owner,mint,pool,side,amount,100);quotes.append(q);amount=int(q['otherAmountThreshold'])
   (out/('roundtrip_'+side+'_build.json')).write_text(json.dumps(q,indent=2)+'\n')
  alts=[];mapping={}
  for q in quotes:mapping.update(q.get('addressesByLookupTableAddress') or {})
  for address,supplied in mapping.items():
   a=(await rpc.call('getAccountInfo',[address,{'encoding':'base64','commitment':'confirmed'}]))['value'];assert a['owner']=='AddressLookupTab1e1111111111111111111111111'
   raw=base64.b64decode(a['data'][0]);actual=[str(Pubkey.from_bytes(raw[i:i+32])) for i in range(56,len(raw),32)];assert supplied==actual[:len(supplied)]
   alts.append(AddressLookupTableAccount(Pubkey.from_string(address),[Pubkey.from_string(x) for x in supplied]))
  # Simulated buy supplies inventory to the sell in the SAME atomic simulation.
  # Omit intermediate WSOL close/recreate; retain final cleanup only.
  ixs=quotes[0]['setupInstructions']+[quotes[0]['swapInstruction'],quotes[1]['swapInstruction'],quotes[1]['cleanupInstruction']]
  compiled=[Instruction(Pubkey.from_string(ix['programId']),base64.b64decode(ix['data']),[AccountMeta(Pubkey.from_string(a['pubkey']),a['isSigner'],a['isWritable']) for a in ix['accounts']]) for ix in ixs]
  block=(await rpc.call('getLatestBlockhash',[{'commitment':'confirmed'}]))['value'];msg=MessageV0.try_compile(Pubkey.from_string(owner),[set_compute_unit_limit(1400000),set_compute_unit_price(3571),*compiled],alts,Hash.from_string(block['blockhash']))
  tx=VersionedTransaction.populate(msg,[Signature.default()]);wire=base64.b64encode(bytes(tx)).decode();assert len(bytes(tx))<=1232
  sim=(await rpc.call('simulateTransaction',[wire,{'encoding':'base64','sigVerify':False,'commitment':'processed','accounts':{'encoding':'base64','addresses':[owner]}}]))['value']
  result={'observed_at':time.time(),'atomic_buy_then_sell_simulation':True,'error':sim.get('err'),'units_consumed':sim.get('unitsConsumed'),'transaction_bytes':len(bytes(tx)),'buy_input':quotes[0]['inAmount'],'sell_input':quotes[1]['inAmount'],'wallet_after_lamports':sim['accounts'][0]['lamports'] if sim.get('accounts') and sim['accounts'][0] else None,'signed':False,'submitted':False,'logs':sim.get('logs')}
  (out/'unsigned_roundtrip_simulation.json').write_text(json.dumps(result,indent=2)+'\n');result.pop('logs');print(json.dumps(result))
asyncio.run(main())
