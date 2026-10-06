"""Exception evidence without exception payloads, locals, URLs or source text."""
import traceback
from pathlib import Path

class FeedError(RuntimeError):
    def __init__(self,reason,**details):
        super().__init__(reason)
        self.reason=reason
        self.details={k:v for k,v in details.items() if k in ('close_code','provider_code','http_status') and type(v) is int}

def diagnostic(error):
    chain=[];seen=set()
    while error is not None and id(error) not in seen and len(chain)<4:
        seen.add(id(error))
        item={'type':type(error).__name__,'frames':[{'file':Path(f.filename).name,'function':f.name,'line':f.lineno} for f in traceback.extract_tb(error.__traceback__)[-8:]]}
        if isinstance(error,FeedError):item.update(reason=error.reason,**error.details)
        chain.append(item);error=error.__cause__ or error.__context__
    return {'exception_chain':chain}
