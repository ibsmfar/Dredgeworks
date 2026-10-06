import asyncio,ssl,json,certifi,aiohttp
from pathlib import Path
from solders.pubkey import Pubkey
from zeta.execution.config import api_key,env_file,ROOT,Settings
from zeta.execution.transport import RPC
from zeta.execution.broker import Broker
class PublicOnly:
 def __init__(self,key):self.key=Pubkey.from_string(key)
 def pubkey(self):return self.key
async def main():
 pin=json.loads(Path('zeta/execution/runtime/funding.json').read_text())
 async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=ssl.create_default_context(cafile=certifi.where())),timeout=aiohttp.ClientTimeout(total=20)) as s:
  rpc=RPC(s,api_key());b=Broker(s,rpc,PublicOnly(pin['wallet']),env_file(ROOT/'.env')['JUPITER_API_KEY'],Settings(slippage_bps=100,max_fee_lamports=10000,max_setup_lamports=5000000))
  fx=await b.fx();p={'mint':'B2hMdbYBG5nNfR5iQweqYoSnwfXEi5HRc1q9hHTvpump','pool':'DREbuv4GwHUDfsVf9vh2pumZgkjwUm7pqacQ4Ypfkd6y','cost_lamports':int(.5/fx*1e9),'protected_lamports':pin['protected_lamports']}
  try:
   result=await b.build_unsigned(p,'buy');result.pop('message');result.pop('wire');result['sol_usd']=fx;result['signed']=False;result['submitted']=False
  except Exception as e:result={'error':type(e).__name__,'detail':str(e) if isinstance(e,ValueError) else 'Provider call failed'}
  Path('zeta/execution/evidence/orders_20261005/unsigned_buy_simulation.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result))
asyncio.run(main())
