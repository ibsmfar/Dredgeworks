"""Durable own-order state, never a transaction archive. Integer accounting.

One coordinator owns mutations. Writes precede external submission. SQLite
failure stops new submissions; existing positions remain recoverable on disk.
"""
import json, sqlite3, fcntl, time
from pathlib import Path

class Ledger:
    def __init__(self,path):
        self.path=Path(path);self.path.parent.mkdir(parents=True,exist_ok=True)
        self.lock=open(str(path)+'.lock','a')
        try:fcntl.flock(self.lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            self.lock.close()
            raise RuntimeError('Another engine owns this ledger') from None
        self.db=sqlite3.connect(path)
        self.db.execute('pragma journal_mode=WAL');self.db.execute('pragma synchronous=FULL')
        self.db.executescript('''CREATE TABLE IF NOT EXISTS snapshot(id INTEGER PRIMARY KEY CHECK(id=1),data TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,at REAL NOT NULL,kind TEXT NOT NULL,data TEXT NOT NULL);''')
    def load(self):
        r=self.db.execute('select data from snapshot where id=1').fetchone()
        return json.loads(r[0]) if r else None
    def commit(self,state,kind,details):
        with self.db:
            self.db.execute('insert into snapshot values(1,?) on conflict(id) do update set data=excluded.data',(json.dumps(state,allow_nan=False),))
            self.db.execute('insert into events(at,kind,data) values(?,?,?)',(time.time(),kind,json.dumps(details,allow_nan=False)))
    def close(self):self.db.close();self.lock.close()
