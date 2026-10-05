import argparse,asyncio,json,sys,time
from pathlib import Path
from .config import HOME,ROOT,Settings,api_key,wallet,env_file

def doctor():
    from .model import Model
    m=Model();key=api_key();w=wallet()
    print(json.dumps({'wallet':str(w.pubkey()),'helius_key_present':bool(key),'model_rounds':550,
      'cutoff':m.cutoff,'max_transaction_version':1,'live_started':False,'torch_loaded':'torch' in sys.modules},indent=2))

async def run(args):
    import aiohttp
    from .transport import RPC
    from .model import Model
    from .ledger import Ledger
    from .engine import Engine
    from .broker import Broker
    from .runtime import Runtime
    if args.live:
        ready=json.loads((HOME/'execution/readiness.json').read_text())
        if not ready['live_enabled']:
            raise ValueError('Live signing disabled: production integration verification incomplete')
    key=api_key();w=wallet();jkey=env_file(ROOT/'.env').get('JUPITER_API_KEY')
    if not jkey:raise ValueError('Jupiter API key missing from explicit config')
    limits=Settings(slippage_bps=args.slippage_bps,max_fee_lamports=args.max_fee_lamports,max_setup_lamports=args.max_setup_lamports)
    limits.require_live_limits()
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10),connector=aiohttp.TCPConnector(ssl=__import__("ssl").create_default_context(cafile=__import__("certifi").where()))) as session:
        rpc=RPC(session,key);balance=(await rpc.call('getBalance',[str(w.pubkey()),{'commitment':'confirmed'}]))['value']
        path=HOME/'execution/runtime'/('live' if args.live else 'paper')/'ledger.sqlite'
        ledger=Ledger(path);engine=Engine(ledger,limits)
        try:
            pin_path=HOME/'execution/runtime/funding.json'
            if args.live:
                if not pin_path.exists():raise ValueError('Run read-only funding preflight first')
                pin=json.loads(pin_path.read_text())
                if pin['wallet']!=str(w.pubkey()):raise ValueError('Funding wallet mismatch')
                initial=pin['initial_balance_lamports']
                if engine.state is None and balance<initial:raise ValueError('Wallet balance fell since snapshot; reconcile funding')
            else:initial=balance
            engine.initialize(initial,str(w.pubkey()),'live' if args.live else 'paper')
            broker=Broker(session,rpc,w,jkey,limits)
            runtime=Runtime(engine,Model(),broker,session,key,paper=not args.live)
            await runtime.run()
        finally:ledger.close()

def main():
    p=argparse.ArgumentParser(description='Zeta isolated execution runtime; no trading on import.')
    p.add_argument('command',choices=['doctor','run','report'])
    p.add_argument('--live',action='store_true',help='Explicit live signing/submission; default is paper')
    p.add_argument('--slippage-bps',type=int);p.add_argument('--max-fee-lamports',type=int);p.add_argument('--max-setup-lamports',type=int)
    a=p.parse_args()
    try:
        if a.command=='doctor':doctor()
        elif a.command=='report':
            from .report import report
            print(json.dumps(report(HOME/'execution/runtime'/('live' if a.live else 'paper')/'ledger.sqlite'),indent=2))
        else:asyncio.run(run(a))
    except KeyboardInterrupt:print('Stopped. Reconcile journaled orders before resuming.')
    except Exception as e:
        # Never dump exception payloads from networking/signing libraries.
        print('Zeta stopped:',type(e).__name__,file=sys.stderr);raise SystemExit(1)
if __name__=='__main__':main()
