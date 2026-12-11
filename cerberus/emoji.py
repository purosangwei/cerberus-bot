"""Cerberus's own animated custom emoji (assets/emoji/*.webm, made by tools/make_emoji.py).

The pack is created once under the owner's Telegram account (CERB_OWNER_CHAT_ID): by itself at start, or with
/emojipack. Its ids are saved on the disk (DATA_DIR/emoji.json). After that, every HTML message the bot sends has
its plain emoji swapped for the animated ones. Custom emoji in messages need the bot owner to have Telegram
Premium; if Telegram refuses them, the bot sends the plain version and stops trying until the next restart.
Buttons get the animated emoji as their icon too (icon_custom_emoji_id): Telegram allows that in messages a bot
sends to private, group and supergroup chats when its owner has Premium. Same fallback: plain if refused.
"""
import json
import os
import threading

from . import config as C

ASSETS = os.path.join(os.path.dirname(__file__), "assets", "emoji")
IDS_PATH = os.path.join(C.DATA_DIR, "emoji.json")
ORDER = ["shield", "dog", "status", "wallet", "levels", "help", "bell", "mute", "safe", "growl", "bark", "bite", "add", "clock"]
PLAIN = {"shield": "🛡", "dog": "🐕", "status": "📊", "wallet": "👛", "levels": "🎚", "help": "❔", "bell": "🔔",
         "mute": "🔕", "safe": "🟢", "growl": "🟡", "bark": "🟠", "bite": "🔴", "add": "➕", "clock": "⏱"}
_state = {"loaded": False, "ids": {}, "on": True, "kb": True}
# button labels that start with one of these get that icon (⚙ shares the levels icon)
BUTTON = dict({v: k for k, v in PLAIN.items()}, **{"⚙": "levels"})
_lock = threading.Lock()


def ids():
    if not _state["loaded"]:
        try:
            with open(IDS_PATH) as f:
                _state["ids"] = json.load(f).get("ids") or {}
        except Exception:
            _state["ids"] = {}
        _state["loaded"] = True
    return _state["ids"]


def saved_pack():
    try:
        with open(IDS_PATH) as f:
            return json.load(f).get("pack")
    except Exception:
        return None


def reset():
    """Forget the saved ids (e.g. the bot changed, so its pack is a different one)."""
    _state.update(loaded=True, ids={})


def active():
    return _state["on"] and bool(ids())


def disable():
    _state["on"] = False


def disable_kb():
    _state["kb"] = False


def swap_kb(kb):
    """Copy of an inline keyboard where a label's leading emoji becomes the button's animated icon."""
    if not kb or not _state["kb"] or not active():
        return kb
    m = ids()
    rows = []
    for row in kb.get("inline_keyboard", []):
        out = []
        for b in row:
            b = dict(b)
            t = b.get("text", "")
            head = t[:1]
            key = BUTTON.get(head)
            if key and m.get(key) and "icon_custom_emoji_id" not in b:
                b["icon_custom_emoji_id"] = m[key]
                b["text"] = t[1:].lstrip("\ufe0f").strip()
            out.append(b)
        rows.append(out)
    return dict(kb, inline_keyboard=rows)


def variants(text, kb, fancy=True):
    """Versions to try in order: animated text and buttons, then plain buttons, then all plain.
    Each item is (text, kb, text_is_animated, kb_is_animated). fancy=False: plain only (channels, where
    Telegram doesn't allow a bot's custom emoji; trying there would wrongly switch them off everywhere)."""
    if not fancy:
        return [(text, kb, False, False)]
    rt, rk = swap(text), swap_kb(kb)
    out, seen = [], set()
    for t, k in ((rt, rk), (rt, kb), (text, kb)):
        sig = (t, json.dumps(k, sort_keys=True))
        if sig not in seen:
            seen.add(sig)
            out.append((t, k, t != text, k != kb))
    return out


def settle(first, used):
    """After a send went through with `used`: switch off what Telegram refused in `first`, so later sends skip it."""
    if first[3] and not used[3]:
        disable_kb()
        print("custom emoji button icons refused, plain buttons from now on", flush=True)
    if first[2] and not used[2]:
        disable()
        print("custom emoji refused, plain text from now on", flush=True)


def swap(text):
    """Replace the plain emoji in an HTML message with the animated ones. Unchanged when there's no pack."""
    if not active():
        return text
    m = ids()
    for key, ch in PLAIN.items():
        i = m.get(key)
        if not i:
            continue
        tag = f'<tg-emoji emoji-id="{i}">{ch}</tg-emoji>'
        text = text.replace(ch + "️", ch).replace(ch, tag)
    return text


def em(key):
    return swap(PLAIN.get(key, ""))


def pack_name(bot_username):
    return f"cerberus_by_{bot_username}"


def ensure_pack(api, owner_id, force=False):
    """Create (or complete) the pack under owner_id and save the ids. api(method, data, files=None) -> dict."""
    with _lock:
        me = (api("getMe", {}).get("result") or {}).get("username")
        if not me:
            raise RuntimeError("getMe failed")
        name = pack_name(me)
        have = api("getStickerSet", {"name": name})
        stickers = ((have.get("result") or {}).get("stickers") or []) if have.get("ok") else []
        if not have.get("ok"):
            files, items = {}, []
            try:
                for n, key in enumerate(ORDER):
                    files[f"s{n}"] = open(os.path.join(ASSETS, f"{key}.webm"), "rb")
                    items.append({"sticker": f"attach://s{n}", "format": "video", "emoji_list": [PLAIN[key]]})
                r = api("createNewStickerSet", {"user_id": int(owner_id), "name": name, "title": "Cerberus",
                                                "sticker_type": "custom_emoji", "stickers": json.dumps(items)}, files=files)
            finally:
                for f in files.values():
                    f.close()
            if not r.get("ok"):
                raise RuntimeError("createNewStickerSet: " + str(r.get("description"))[:200])
        elif force and stickers:
            # swap every icon in place for the current artwork (new ids are read back below)
            for key, old in zip(ORDER, list(stickers)):
                with open(os.path.join(ASSETS, f"{key}.webm"), "rb") as f:
                    r = api("replaceStickerInSet", {"user_id": int(owner_id), "name": name, "old_sticker": old["file_id"],
                                                    "sticker": json.dumps({"sticker": "attach://s", "format": "video", "emoji_list": [PLAIN[key]]})},
                            files={"s": f})
                if not r.get("ok"):
                    raise RuntimeError("replaceStickerInSet: " + str(r.get("description"))[:200])
            for key in ORDER[len(stickers):]:
                with open(os.path.join(ASSETS, f"{key}.webm"), "rb") as f:
                    r = api("addStickerToSet", {"user_id": int(owner_id), "name": name,
                                                "sticker": json.dumps({"sticker": "attach://s", "format": "video", "emoji_list": [PLAIN[key]]})},
                            files={"s": f})
                if not r.get("ok"):
                    raise RuntimeError("addStickerToSet: " + str(r.get("description"))[:200])
        elif len(stickers) < len(ORDER):
            for key in ORDER[len(stickers):]:
                with open(os.path.join(ASSETS, f"{key}.webm"), "rb") as f:
                    r = api("addStickerToSet", {"user_id": int(owner_id), "name": name,
                                                "sticker": json.dumps({"sticker": "attach://s", "format": "video", "emoji_list": [PLAIN[key]]})},
                            files={"s": f})
                if not r.get("ok"):
                    raise RuntimeError("addStickerToSet: " + str(r.get("description"))[:200])
        stickers = (api("getStickerSet", {"name": name}).get("result") or {}).get("stickers") or []
        m = {key: s.get("custom_emoji_id") for key, s in zip(ORDER, stickers) if s.get("custom_emoji_id")}
        os.makedirs(C.DATA_DIR, exist_ok=True)
        with open(IDS_PATH, "w") as f:
            json.dump({"pack": name, "ids": m}, f, indent=1)
        _state.update(loaded=True, ids=m, on=True, kb=True)
        return name, m


def art_hash():
    """Fingerprint of the emoji artwork, so the pack refreshes itself when the art changes."""
    import hashlib
    h = hashlib.sha256()
    for key in ORDER:
        with open(os.path.join(ASSETS, f"{key}.webm"), "rb") as f:
            h.update(f.read())
    return h.hexdigest()[:16]
