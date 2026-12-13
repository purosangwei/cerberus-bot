"""Auto-save for holders: the guarded address must hold CERB_HOLD_PCT of $CERBERUS; owner exempt; free alerts unaffected."""
import os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["DATA_DIR"] = tempfile.mkdtemp(); os.environ.setdefault("TELEGRAM_BOT_TOKEN", "TEST")
os.environ["CERB_OWNER_CHAT_ID"] = "42"; os.environ["CERB_AUTOSAVE"] = "holders"; os.environ["CERB_VAULT_KEY"] = "11" * 32
from cerberus import holders as H, autosave as AS, main as M
fails = 0
def ok(n, c, x=""):
    global fails; print(("PASS " if c else "FAIL ") + n, "" if c else x); fails += 0 if c else 1
SUP = 10**27; bal = {"0x" + "aa" * 20: SUP // 100, "0x" + "bb" * 20: SUP // 100000}
def fake_call(to, data):
    if data == "0x18160ddd": return SUP
    return bal.get("0x" + data[-40:], 0)
H._call = fake_call
CA = "0x" + "cd" * 20
ok("1% holder passes", H.is_holder("0x" + "aa" * 20, CA))
ok("0.001% holder fails", not H.is_holder("0x" + "bb" * 20, CA))
ok("no CA: nobody holds", not H.is_holder("0x" + "aa" * 20, ""))
ok("holders mode lets anyone set up", AS.available(7) and AS.available(42))
class R:
    ok = True
    def json(self): return {"ok": True, "result": []}
class S:
    def __init__(s): s.calls = []
    def post(s, url, json=None, data=None, files=None, timeout=None): s.calls.append((url.rsplit("/", 1)[1], json or data)); return R()
M._S = S(); M.MKT = None
bot = M.Bot(); sent = []
bot.send = lambda chat, text, *a, **k: sent.append((chat, text))
bot.saver.rule = lambda a: {"on_": 1, "chat_id": 7}
bot.store.put("ca", CA)
ok("holder: save allowed", bot.holder_ok("0x" + "aa" * 20))
ok("non-holder: save skipped", not bot.holder_ok("0x" + "bb" * 20))
ok("non-holder told once", len(sent) == 1 and "no longer holds" in sent[0][1])
bot.holder_ok("0x" + "bb" * 20); ok("not told twice in a day", len(sent) == 1)
bot.saver.rule = lambda a: {"on_": 1, "chat_id": 42}
ok("owner exempt", bot.holder_ok("0x" + "bb" * 20))
sys.exit(1 if fails else 0)
