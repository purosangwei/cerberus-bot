import os
import sqlite3
import threading
import time

from . import config as C

SCHEMA = """
create table if not exists watches (chat_id text, address text, label text, warn real, danger real, critical real,
  primary key (chat_id, address));
create table if not exists levels (chat_id text, address text, key text, level text, last_alert real,
  primary key (chat_id, address, key));
create table if not exists settings (k text primary key, v text);
create table if not exists actions (ts real, coin text, kind text, detail text, live int);
create table if not exists meta (k text primary key, v text);
"""


class Store:
    def __init__(self, path=None):
        os.makedirs(C.DATA_DIR, exist_ok=True)
        path = path or os.path.join(C.DATA_DIR, "aegis.db")
        fresh = not os.path.exists(path)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self._lk = threading.RLock()       # one connection shared by several threads: one statement at a time
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        old = os.path.join(os.path.dirname(path), "cerberus.db")
        if fresh and os.path.exists(old):
            # Aegis starts clean on the shared disk; only the market-wide liquidation history comes across
            try:
                src = sqlite3.connect(old)
                for k, v in src.execute("select k, v from settings where k in ('liqhours', 'liqstats')"):
                    self.db.execute("insert or replace into settings values (?,?)", (k, v))
                self.db.commit(); src.close()
            except Exception as e:
                print("liq history copy skipped:", e, flush=True)

    # watches
    def add_watch(self, chat, address, label=""):
        self.db.execute("insert or replace into watches values (?,?,?,?,?,?)",
                        (str(chat), address.lower(), label, C.WARN_PCT, C.DANGER_PCT, C.CRITICAL_PCT))
        self.db.commit()

    def remove_watch(self, chat, key):
        key = key.lower()
        n = self.db.execute("delete from watches where chat_id=? and (address=? or lower(label)=?)",
                            (str(chat), key, key)).rowcount
        self.db.execute("delete from levels where chat_id=? and address not in (select address from watches where chat_id=?)",
                        (str(chat), str(chat)))
        self.db.commit()
        return n

    def watches(self, chat=None):
        if chat is None:
            return [dict(r) for r in self.db.execute("select * from watches")]
        return [dict(r) for r in self.db.execute("select * from watches where chat_id=?", (str(chat),))]

    def set_levels(self, chat, warn, danger, critical):
        self.db.execute("update watches set warn=?, danger=?, critical=? where chat_id=?", (warn, danger, critical, str(chat)))
        self.db.commit()

    # per-position alert state
    def level(self, chat, address, key):
        r = self.db.execute("select level, last_alert from levels where chat_id=? and address=? and key=?",
                            (str(chat), address, key)).fetchone()
        return (r["level"], r["last_alert"]) if r else ("safe", 0.0)

    def set_level(self, chat, address, key, level, alerted, now=None):
        prev = self.level(chat, address, key)[1]
        self.db.execute("insert or replace into levels values (?,?,?,?,?)",
                        (str(chat), address, key, level, (now or time.time()) if alerted else prev))

    def keys(self, chat, address):
        return [r["key"] for r in self.db.execute("select key from levels where chat_id=? and address=?", (str(chat), address))]

    def drop_key(self, chat, address, key):
        self.db.execute("delete from levels where chat_id=? and address=? and key=?", (str(chat), address, key))

    # settings / actions
    def get(self, k, default=None):
        with self._lk:
            r = self.db.execute("select v from settings where k=?", (k,)).fetchone()
        return r["v"] if r else default

    def put(self, k, v):
        with self._lk:
            self.db.execute("insert or replace into settings values (?,?)", (k, str(v)))
            self.db.commit()

    def log_action(self, coin, kind, detail, live):
        self.db.execute("insert into actions values (?,?,?,?,?)", (time.time(), coin, kind, detail, int(live)))
        self.db.commit()

    def actions_since(self, secs, coin=None):
        q, a = "select count(*) n from actions where ts>?", [time.time() - secs]
        if coin:
            q += " and coin=?"
            a.append(coin)
        return self.db.execute(q, a).fetchone()["n"]

    def commit(self):
        self.db.commit()
