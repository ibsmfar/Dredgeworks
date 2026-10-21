import copy, fcntl, os, time
from zeta.research.downside_v3 import run as r
BAD = 'rl_continuous_primary_first12h_20260908T155907Z_20260811_p001'
original_protocol = r.protocol
spec = original_protocol()
old = r.read(r.SOURCE/'protocol.json')
filtered = copy.deepcopy(spec)
deferred = []
for split, rows in spec['cohorts'].items():
    keep = []
    for ordinal, row in enumerate(rows):
        windows = next(ws for ws in old[split][row['day']] if ws[0]['mint'] == row['mint'])
        missing = not (r.OUT/'severity'/(row['mint']+'.json')).exists()
        if missing and any(w['policy_version'] == BAD for w in windows):
            deferred.append(dict(split=split, original_ordinal=ordinal, mint=row['mint'], policy=BAD))
        else:
            keep.append(row)
    filtered['cohorts'][split] = keep
write = r.write
pulse = r.pulse
r.protocol = lambda: filtered

def guarded_write(path, data):
    if path.name == 'DATA_READY.json':
        write(r.OUT/'DEFERRED_PASS_COMPLETE.json', dict(at=time.time(), completed=data['completed'], total=6500, deferred=deferred, ready_for_fit=False))
    else:
        write(path, data)

def guarded_pulse(stage, **kw):
    if 'total' in kw:
        kw['total'] = 6500
    kw['deferred_coins'] = len(deferred)
    pulse('awaiting_deferred_shard' if stage == 'data_ready' else stage, **kw)

r.write = guarded_write
r.pulse = guarded_pulse
with (r.OUT/'run.lock').open('a') as lock:
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    write(r.OUT/'DEFERRED_SHARD.json', dict(at=time.time(), user_authorized=True, deferred=deferred, original_protocol_sha256=r.sha(r.OUT/'PROTOCOL.json'), original_cohort_preserved=True, fit_blocked=True))
    write(r.OUT/'process.json', dict(pid=os.getpid(), at=time.time(), action='prepare_deferred_shard', argv=['deferred_prepare.py']))
    try:
        r.prepare()
    except Exception as error:
        import traceback
        write(r.OUT/'ERROR.json', dict(at=time.time(), type=type(error).__name__, message=str(error), traceback=traceback.format_exc()))
        guarded_pulse('error', error_type=type(error).__name__)
        raise
