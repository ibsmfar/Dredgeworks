"""Replay recorded ledger workload into a temporary copy, never the live DB."""
import json,sqlite3,tempfile,time,statistics
from pathlib import Path
from zeta.execution.ledger import Ledger
root=Path(__file__).resolve().parents[4]
source=sqlite3.connect('file:'+str(root/'zeta/execution/runtime/live/ledger.sqlite')+'?mode=ro',uri=True)
rows=source.execute('select kind,data from events where id between 76588 and 80318').fetchall()
with tempfile.TemporaryDirectory() as folder:
 path=Path(folder)/'copy.sqlite';copy=sqlite3.connect(path);source.backup(copy);copy.close();source.close()
 ledger=Ledger(path);state=ledger.load();before=len(ledger.db.execute('select data from snapshot').fetchone()[0]);ledger.commit(state,'benchmark_migration',{})
 after=len(ledger.db.execute('select data from snapshot').fetchone()[0]);times=[];started=time.perf_counter()
 for kind,data in rows:
  at=time.perf_counter();ledger.commit(state,kind,json.loads(data));times.append(time.perf_counter()-at)
 elapsed=time.perf_counter()-started
 restored=ledger.load()
 for field in ('positions','attempts','seen_signals','cash','fees_available'):assert restored[field]==state[field]
 result={'events':len(rows),'elapsed_seconds':elapsed,'events_per_second':len(rows)/elapsed,'mean_commit_seconds':statistics.mean(times),'p99_seconds':sorted(times)[int(.99*len(times))],'max_seconds':max(times),'snapshot_before_bytes':before,'snapshot_after_bytes':after,'recovery_verified':True,'scope':'Recorded event kinds/details with final historical state held constant; persistence throughput, not end-to-end feed/model replay'}
 ledger.close()
Path(__file__).with_name('results.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result))
