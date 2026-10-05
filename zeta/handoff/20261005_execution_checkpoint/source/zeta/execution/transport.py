"""Read transport with sanitized errors and explicit version support."""
import asyncio, json
from urllib.parse import quote
from .versions import MAX_TRANSACTION_VERSION

class RPC:
    def __init__(self, session, key):
        self.session=session
        self.url='https://mainnet.helius-rpc.com/?api-key='+quote(key,safe='')
    async def call(self, method, params):
        try:
            async with self.session.post(self.url,json={'jsonrpc':'2.0','id':1,'method':method,'params':params}) as r:
                if r.status != 200: raise RuntimeError('RPC HTTP status '+str(r.status))
                data=await r.json()
        except RuntimeError: raise
        except Exception: raise RuntimeError('RPC transport failure: '+method) from None
        if data.get('error'):raise RuntimeError('RPC error '+str(data['error'].get('code'))+': '+method)
        return data['result']
    async def transaction(self, signature):
        return await self.call('getTransaction',[signature,{'encoding':'jsonParsed','commitment':'confirmed','maxSupportedTransactionVersion':MAX_TRANSACTION_VERSION}])

async def stream(session,key,accounts):
    """Caller must invalidate history on reconnect; never silently bridge a gap."""
    url='wss://atlas-mainnet.helius-rpc.com/?api-key='+quote(key,safe='')
    try:
        async with session.ws_connect(url,heartbeat=15,max_msg_size=8*1024*1024) as ws:
            await ws.send_json({'jsonrpc':'2.0','id':1,'method':'transactionSubscribe','params':[
                {'accountInclude':accounts,'failed':False,'vote':False},
                {'commitment':'processed','encoding':'jsonParsed','transactionDetails':'full',
                 'maxSupportedTransactionVersion':MAX_TRANSACTION_VERSION}]})
            async for msg in ws:
                if msg.type.name != 'TEXT':
                    if msg.type.name in ('CLOSE','CLOSED','ERROR'):break
                    continue
                data=json.loads(msg.data)
                if data.get('error'):raise RuntimeError('Stream subscription rejected; check plan/version support')
                if 'params' in data:yield data['params']['result']
    except RuntimeError:raise
    except Exception:raise RuntimeError('Stream disconnected; coin histories must be resynchronized') from None
    raise RuntimeError('Stream ended; coin histories must be resynchronized')
