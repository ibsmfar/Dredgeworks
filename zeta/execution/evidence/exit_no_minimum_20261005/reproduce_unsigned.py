import asyncio,json,sqlite3,ssl,certifi,aiohttp,time,base64
from pathlib import Path
from types import SimpleNamespace
from solders.pubkey import Pubkey
from solders.message import MessageV0
from solders.instruction import Instruction,AccountMeta
from solders.transaction import VersionedTransaction
from solders.signature import Signature
from zeta.execution.config import api_key,Settings,PILOT_LIMITS
from zeta.execution.transport import RPC
from zeta.execution.direct_pumpswap import *
async def main():
 folder=Path('zeta/execution/evidence/exit_no_minimum_20261005');folder.mkdir(exist_ok=True)
 c=sqlite3.connect('file:zeta/execution/runtime/live/ledger.sqlite?mode=ro',uri=True);s=json.loads(c.execute('select data from snapshot where id=1').fetchone()[0]);c.close()
 p=next(dict(x) for x in s['positions'].values() if x['mint']=='CVRJCPkfDs6nAhvVGm94e89AMk8U9N16hyq8uBcKpump')
 async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=ssl.create_default_context(cafile=certifi.where()))) as session:
  rpc=RPC(session,api_key());b=DirectPumpSwapBroker(session,rpc,SimpleNamespace(pubkey=lambda:key(s['wallet'])),None,Settings(**PILOT_LIMITS))
  built=await b.build_unsigned(p,'buy');pool=decode((await b.accounts([p['pool']]))['value'][0],'Pool',PROGRAM)
  addresses=[s['wallet'],associated(s['wallet'],p['mint'],TOKEN22),p['pool'],pool['pool_base_token_account'],pool['pool_quote_token_account']]
  first=(await rpc.call('simulateTransaction',[built['wire'],{'encoding':'base64','sigVerify':False,'commitment':'processed','accounts':{'encoding':'base64','addresses':addresses}}]))['value']
  if first['err']:raise RuntimeError('First simulation failed')
  accounts=first['accounts'];postpool=decode(accounts[2],'Pool',PROGRAM)
  other=(await b.accounts([GLOBAL,FEES,p['mint']]))['value'];g=decode(other[0],'GlobalConfig',PROGRAM);f=decode(other[1],'FeeConfig',FEE_PROGRAM)
  amount=token(accounts[1],p['mint'],s['wallet'],TOKEN22)
  expected=quote(postpool,g,f,token(accounts[3],p['mint'],p['pool'],TOKEN22),token(accounts[4],WSOL,p['pool'],TOKEN),mint_supply(other[2]),amount,'sell')
  recipient=next(x for x in g['buyback_fee_recipients'] if x!=SYSTEM)
  sell=swap_instruction(p['pool'],postpool,s['wallet'],TOKEN22,recipient,'sell',amount,0)
  msg=built['message'];n=len(msg.account_keys);h=msg.header
  def writable(i):return i<h.num_required_signatures-h.num_readonly_signed_accounts if i<h.num_required_signatures else i<n-h.num_readonly_unsigned_accounts
  instructions=[Instruction(msg.account_keys[ix.program_id_index],bytes(ix.data),[AccountMeta(msg.account_keys[i],msg.is_signer(i),writable(i)) for i in ix.accounts]) for ix in msg.instructions]
  # Buy's WSOL account is still open until the original final close instruction.
  instructions.insert(-1,sell)
  out=MessageV0.try_compile(key(s['wallet']),instructions,[],msg.recent_blockhash);tx=VersionedTransaction.populate(out,[Signature.default()]);wire=base64.b64encode(bytes(tx)).decode()
  result=await rpc.call('simulateTransaction',[wire,{'encoding':'base64','sigVerify':False,'commitment':'processed','accounts':{'encoding':'base64','addresses':addresses[:2]}}])
  (folder/'roundtrip_simulation.json').write_text(json.dumps(result,indent=2));(folder/'roundtrip_unsigned.json').write_text(json.dumps({'wire':wire,'expected_sell':expected,'tokens':amount,'packet_bytes':len(bytes(tx))},indent=2))
  print(json.dumps({'err':result['value']['err'],'packet_bytes':len(bytes(tx)),'units':result['value'].get('unitsConsumed'),'tokens_after':int.from_bytes(base64.b64decode(result['value']['accounts'][1]['data'][0])[64:72],'little') if result['value']['accounts'] and result['value']['accounts'][1] else None}))
asyncio.run(main())
