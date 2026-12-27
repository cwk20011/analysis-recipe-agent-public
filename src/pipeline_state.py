"""SQLite 실행 기록과 배타 실행·호출 의도. 원문과 인증 정보는 저장하지 않는다."""
import json
from contextlib import closing
from pathlib import Path
import sqlite3
from uuid import uuid4


def call_states(path):
    if not Path(path).exists():
        return {}
    with closing(sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True)) as db:
        return dict(db.execute('SELECT key,status FROM calls'))


class Store:
    def __init__(self,path):
        path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
        self.db=sqlite3.connect(path,timeout=5)
        self.db.executescript('''CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY,payload TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS calls(key TEXT PRIMARY KEY,run_id TEXT NOT NULL,status TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS writer(singleton INTEGER PRIMARY KEY CHECK(singleton=1),owner TEXT,run_id TEXT);''')

    def load(self,run_id):
        row=self.db.execute('SELECT payload FROM runs WHERE id=?',(run_id,)).fetchone()
        if not row:raise ValueError('실행 기록이 없습니다.')
        return json.loads(row[0])

    def create(self,state):
        try:
            with self.db:self.db.execute('INSERT INTO runs VALUES(?,?)',(state['run_id'],json.dumps(state)))
        except sqlite3.IntegrityError as error:
            raise ValueError('같은 실행 ID가 있습니다. resume을 사용하세요.') from error

    def save(self,state):
        with self.db:self.db.execute('UPDATE runs SET payload=? WHERE id=?',(json.dumps(state),state['run_id']))

    def claim(self,run_id):
        owner=uuid4().hex
        try:
            with self.db:self.db.execute('INSERT INTO writer VALUES(1,?,?)',(owner,run_id))
        except sqlite3.IntegrityError as error:
            raise ValueError('다른 실행 또는 중단된 실행이 잠금을 보유합니다. 상태를 확인하세요.') from error
        return owner

    def release(self,owner):
        with self.db:self.db.execute('DELETE FROM writer WHERE owner=?',(owner,))

    def recover(self,run_id,confirmed):
        if not confirmed:raise ValueError('이전 작업자가 종료됐는지 먼저 확인해야 합니다.')
        with self.db:self.db.execute('DELETE FROM writer WHERE run_id=?',(run_id,))

    def used(self,run_id):
        return self.db.execute('SELECT count(*) FROM calls WHERE run_id=?',(run_id,)).fetchone()[0]

    def reserve(self,key,run_id,limit):
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            if self.db.execute('SELECT 1 FROM calls WHERE key=?',(key,)).fetchone():
                return False
            if self.used(run_id)>=limit:raise ValueError('승인된 호출 수 한도를 소진했습니다.')
            self.db.execute('INSERT INTO calls VALUES(?,?,?)',(key,run_id,'intent'))
        return True

    def settle(self,key,status):
        with self.db:self.db.execute('UPDATE calls SET status=? WHERE key=?',(status,key))

    def close(self):self.db.close()
