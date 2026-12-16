"""Card images for the Aegis Telegram bot (HTML rendered to PNG).

Look: obsidian and platinum with one electric-blue accent; one colour per state.
  watch = blue, brace = orange, shield = red, safe = green.
"""
import html

W, H = 1280, 720

COLORS = {
    # obsidian and platinum, electric blue as the accent ("mint" kept as the key name for the accent)
    "bg": "#07080b", "bg2": "#0f1a2e", "line": "rgba(170,179,194,0.10)",
    "fg": "#eef1f6", "muted": "#aab3c2", "faint": "#6f7888",
    "mint": "#3d8bff", "growl": "#3d8bff", "bark": "#ff8a3d", "bite": "#ff4d5e",
    "safe": "#0ecb81",
}
LEVEL = {
    "safe": ("SAFE", COLORS["safe"]), "warn": ("WATCH", COLORS["growl"]),
    "danger": ("BRACE", COLORS["bark"]), "critical": ("SHIELD", COLORS["bite"]),
}

BASE_CSS = f"""
* {{ box-sizing: border-box; margin: 0; padding: 0; }}
html, body {{ width: {W}px; height: {H}px; background: {COLORS['bg']}; }}
body {{ font-family: "Inter", sans-serif; color: {COLORS['fg']}; -webkit-font-smoothing: antialiased; }}
.card {{ position: relative; width: {W}px; height: {H}px; padding: 56px 64px;
  background: radial-gradient(120% 90% at 85% 0%, {COLORS['bg2']} 0%, {COLORS['bg']} 60%);
  display: flex; flex-direction: column; overflow: hidden; }}
.card::after {{ content: ""; position: absolute; inset: 18px; border: 1px solid {COLORS['line']}; border-radius: 28px; pointer-events: none; }}
.top {{ display: flex; justify-content: space-between; align-items: center; }}
.brand {{ display: flex; align-items: center; gap: 14px; font: 700 22px "Inter Display", "Inter"; letter-spacing: 0.22em; color: {COLORS['muted']}; }}
.pill {{ font: 700 20px "Inter Display", "Inter"; letter-spacing: 0.14em; padding: 10px 20px; border-radius: 999px; }}
.num {{ font-variant-numeric: tabular-nums; }}
.label {{ font: 600 17px "Inter"; letter-spacing: 0.16em; text-transform: uppercase; color: {COLORS['faint']}; }}
.foot {{ margin-top: auto; display: flex; justify-content: space-between; font: 500 19px "Inter"; color: {COLORS['faint']}; }}
"""


def _mark(color, size=38, anim=False):
    # the Aegis mark: a round shield seen face-on; the bright arc on the rim is the risk gauge
    return f"""<svg width="{size}" height="{size}" viewBox="0 0 40 40" fill="none" style="overflow:visible">
      <circle cx="20" cy="20" r="17" stroke="#d9dee7" stroke-width="2.4"/>
      <circle cx="20" cy="20" r="11.5" stroke="#aab3c2" stroke-opacity=".45" stroke-width="1.2"/>
      <circle cx="20" cy="20" r="2.6" fill="#d9dee7"/>
      <path class="{'head' if anim else ''}" d="M20 3 A17 17 0 0 1 36.6 16.4" stroke="{color}" stroke-width="2.6" stroke-linecap="round"/>
    </svg>"""


import os as _os
# Manrope for text and Michroma for the wordmark (both SIL Open Font License), bundled so cards render without network
_FD = _os.path.join(_os.path.dirname(__file__), "assets", "fonts")
FONT = {"family": "Manrope", "file": None,
        "weights": {w: _os.path.join(_FD, "michroma.woff2") for w in (400, 500, 600, 700, 800)},   # Michroma throughout
        "brand": _os.path.join(_FD, "michroma.woff2")}


def use_font(family, woff2_path):
    """Use one font file for every card (embedded, so rendering needs no network)."""
    FONT["family"], FONT["file"], FONT["weights"] = family, woff2_path, None


def _doc(body):
    css = BASE_CSS
    if FONT["family"]:
        import base64
        b64 = lambda f: base64.b64encode(open(f, "rb").read()).decode()
        if FONT.get("weights"):
            face = "".join(f"@font-face {{ font-family: 'CardFont'; src: url(data:font/woff2;base64,{b64(f)}) format('woff2'); font-weight: {w}; }}"
                           for w, f in FONT["weights"].items())
            pct = _os.path.join(_FD, "manrope-600.woff2")   # Michroma's % reads like "o/o"; take that one glyph from Manrope
            face += (f"@font-face {{ font-family: 'PctFont'; src: url(data:font/woff2;base64,{b64(pct)}) format('woff2'); "
                     f"font-weight: 100 900; unicode-range: U+0025; }}")   # only the % sign; everything else falls through to CardFont
            if FONT.get("brand"):
                face += (f"@font-face {{ font-family: 'BrandFont'; src: url(data:font/woff2;base64,{b64(FONT['brand'])}) format('woff2'); }}"
                         "* { font-synthesis: none !important; } .brand { font-family: 'BrandFont' !important; font-weight: 400 !important; letter-spacing: 0.3em !important; }")
        else:
            face = (f"@font-face {{ font-family: 'CardFont'; src: url(data:font/woff2;base64,{b64(FONT['file'])}) format('woff2'); "
                    f"font-weight: 100 900; }}")
        css = face + css.replace('"Inter Display", "Inter"', "'PctFont','CardFont'").replace('"Inter", sans-serif', "'PctFont','CardFont', sans-serif").replace('"Inter"', "'PctFont','CardFont'")
        body = body.replace("'Inter Display','Inter'", "'PctFont','CardFont'").replace("'Inter'", "'PctFont','CardFont'")
    return f"<!doctype html><html><head><meta charset='utf-8'><style>{css}</style></head><body>{body}</body></html>"


def _e(x):
    return html.escape(str(x))


def _px(x):
    if x is None:
        return "–"
    return f"{x:,.0f}" if x >= 1000 else f"{x:,.2f}" if x >= 1 else f"{x:.6g}"


def alert_card(p, wallet, when):
    """p: position dict from risk.assess (coin, side, lev, margin_type, mark, liq, dist_pct, size, pnl, level)."""
    word, color = LEVEL[p["level"]]
    dist = p["dist_pct"] or 0
    # meter: 0% (liquidation) on the left to 20%+ on the right
    fill = max(2.0, min(100.0, dist / 20 * 100))
    pnl = p.get("pnl") or 0
    pnl_s = ('+' if pnl >= 0 else '−') + (f"${abs(pnl):,.2f}" if abs(pnl) < 10 else f"${abs(pnl):,.0f}")
    line = {"warn": "Watch. Liquidation distance narrowing.",
            "danger": "Brace. Reduce size or add margin.",
            "critical": "Shield. One normal move from liquidation.",
            "safe": "All clear."}[p["level"]]
    circ = 2 * 3.14159 * 150
    arc = circ * max(0.03, min(1.0, 1 - dist / 20))      # the ring fills as liquidation gets closer
    body = f"""
<div class="card" style="background:radial-gradient(70% 90% at 80% 40%, color-mix(in srgb,{color} 16%,transparent) 0%, {COLORS['bg']} 70%)">
  <div class="top">
    <div class="brand">{_mark(COLORS['mint'])}AEGIS</div>
    {"<div class='pill live' style='color:#ffd36b;border:1px solid rgba(255,211,107,.4)'>● STORM</div>" if p.get('storm') else ""}
  </div>
  <div style="display:flex;justify-content:space-between;align-items:center;flex:1">
    <div>
      <div class="brand" style="font-size:66px;color:{color};letter-spacing:0.14em">{word}</div>
      <div style="font:800 58px/1 'Inter Display','Inter';margin-top:30px">{_e(p['coin'])}</div>
      <div style="font:600 22px 'Inter';color:{COLORS['muted']};margin-top:12px;letter-spacing:0.04em">{_e(p['side']).upper()} · {_e(p.get('lev') or '')}x · {_e(p.get('margin_type','cross')).upper()}</div>
    </div>
    <div style="position:relative;width:340px;height:340px;margin-right:10px">
      <svg width="340" height="340" viewBox="0 0 340 340" style="position:absolute;inset:0;overflow:visible">
        <circle cx="170" cy="170" r="150" fill="none" stroke="rgba(170,179,194,0.12)" stroke-width="16"/>
        <circle cx="170" cy="170" r="150" fill="none" stroke="{color}" stroke-width="16" stroke-linecap="round"
          stroke-dasharray="{arc:.0f} {circ:.0f}" transform="rotate(-90 170 170)" style="filter:drop-shadow(0 0 10px {color})"/>
      </svg>
      <div style="position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center">
        <div class="num count" data-v="{dist:.1f}" data-from="20" data-dec="1" data-suf="%" style="font:800 64px/1 'Inter Display','Inter';letter-spacing:-0.03em">{dist:.1f}%</div>
        <div class="label" style="margin-top:10px;font-size:13px;letter-spacing:0.12em">from liquidation</div>
      </div>
    </div>
  </div>
  <div style="display:grid;grid-template-columns:repeat(4,1fr);gap:24px">
    <div><div class="label">Mark</div><div class="num" style="font:700 32px 'Inter Display','Inter';margin-top:8px">${_px(p['mark'])}</div></div>
    <div><div class="label">Liquidation</div><div class="num" style="font:700 32px 'Inter Display','Inter';margin-top:8px;color:{color}">${_px(p['liq'])}</div></div>
    {_eta_cell(p, color)}
    <div><div class="label">PnL</div><div class="num" style="font:700 32px 'Inter Display','Inter';margin-top:8px;color:{COLORS['safe'] if pnl >= 0 else COLORS['bite']}">{pnl_s}</div></div>
  </div>
  <div class="foot" style="margin-top:28px"><span>{_e(_fix_line(p) or line)}</span><span>{_e(wallet)} · {_e(when)}</span></div>
</div>"""
    return _doc(body)


def _eta_cell(p, color):
    if p.get("eta"):
        from .risk import fmt_eta
        return (f"<div><div class='label'>Liquidation in</div><div class='num' style=\"font:700 34px 'Inter Display','Inter';"
                f"margin-top:8px;color:{color}\">{_e(fmt_eta(p['eta']['eta_min']))}</div></div>")
    return (f"<div><div class='label'>Size</div><div class='num' style=\"font:700 34px 'Inter Display','Inter';margin-top:8px\">"
            f"{p['size']:,.4g} {_e(p['coin'])}</div></div>")


def _fix_line(p):
    f = p.get("fix")
    if not f:
        return ""
    if "cut" in f:
        from .edge import fix_text
        return fix_text(f).replace("🩹 ", "")
    if f.get("cut_pct", 0) < 0.5:
        return ""
    from .risk import _money
    return f"Fix: add ≈{_money(f['add_usd'])} margin or cut ≈{f['cut_pct']:.0f}% → back to {f['target']:g}%"


def status_card(account, positions, wallet, when):
    # the pill shows the worst thing on the card, not just the account margin
    order = ["safe", "warn", "danger", "critical"]
    worst = max([account["level"]] + [p["level"] for p in positions], key=order.index)
    word, color = LEVEL[worst]
    rows = ""
    shown = positions[:3]
    for p in shown:
        w, c = LEVEL[p["level"]]
        d = "no liq" if p["dist_pct"] is None else ("far" if p["dist_pct"] > 100 else f"{p['dist_pct']:.1f}%")
        rows += f"""
    <div style="display:flex;align-items:baseline;gap:22px;padding:20px 0;border-top:1px solid {COLORS['line']}">
      <div style="font:800 44px 'Inter Display','Inter'">{_e(p['coin'])}</div>
      <div style="font:600 24px 'Inter';color:{COLORS['muted']};letter-spacing:0.04em;flex:1">{_e(p['side']).upper()} · {_e(p.get('lev') or '')}x</div>
      <div class="num" style="font:800 44px 'Inter Display','Inter';color:{c}">{d}</div>
    </div>"""
    more = f"<div class='label' style='margin-top:12px;font-size:20px'>+{len(positions) - len(shown)} more</div>" if len(positions) > len(shown) else ""
    body = f"""
<div class="card">
  <div class="top">
    <div class="brand">{_mark(COLORS['mint'])}AEGIS</div>
    <div class="pill live" style="color:{color};background:color-mix(in srgb,{color} 14%,transparent);border:1px solid color-mix(in srgb,{color} 40%,transparent)">● {word}</div>
  </div>
  <div style="display:flex;gap:72px;margin-top:30px">
    <div><div class="label">Account value</div><div class="num count" data-v="{account['value']:.0f}" data-from="0" data-dec="0" data-pre="$" style="font:800 64px/1.05 'Inter Display','Inter';margin-top:6px">${account['value']:,.0f}</div></div>
    <div><div class="label">Margin used</div><div class="num" style="font:800 64px/1.05 'Inter Display','Inter';margin-top:6px;color:{LEVEL[account['level']][1]}">{account['ratio_pct'] or 0:.0f}%</div></div>
    <div><div class="label">Positions</div><div class="num" style="font:800 64px/1.05 'Inter Display','Inter';margin-top:6px">{len(positions)}</div></div>
  </div>
  <div style="margin-top:24px">{rows}</div>{more}
  <div class="foot"><span>Distance to liquidation</span><span>{_e(wallet)} · {_e(when)}</span></div>
</div>"""
    return _doc(body)


def welcome_card():
    body = f"""
<div class="card">
  <div style="flex:1;display:flex;flex-direction:column;justify-content:center">
  <div style="display:flex;align-items:center;gap:28px">{_mark(COLORS['mint'], 120, anim=True)}
    <div><div class="brand" style="font-size:84px;color:{COLORS['fg']};gap:0">AEGIS</div>
    <div style="font:600 30px 'Inter';color:{COLORS['muted']};margin-top:16px">Hold the line.</div></div>
  </div>
  <div style="display:flex;gap:18px;margin-top:64px">
    <div class="pill" style="color:{COLORS['growl']};border:1px solid color-mix(in srgb,{COLORS['growl']} 40%,transparent)">● WATCH 15%</div>
    <div class="pill" style="color:{COLORS['bark']};border:1px solid color-mix(in srgb,{COLORS['bark']} 40%,transparent)">● BRACE 8%</div>
    <div class="pill" style="color:{COLORS['bite']};border:1px solid color-mix(in srgb,{COLORS['bite']} 40%,transparent)">● SHIELD 4%</div>
  </div>
  </div>
  <div class="foot" style="margin-top:0"><span>Perps risk layer · Hyperliquid &amp; Binance · read-only</span><span>/watch 0x…</span></div>
</div>"""
    return _doc(body)


# ------------------------------------------------------------------ one render at a time, never forever
import threading as _th
_RLOCK = [_th.Lock()]


def _guarded(timeout):
    """Run a headless-browser render in its own thread, one at a time, and give up after `timeout` seconds.
    A hung browser used to block the channel poster for hours; now the caller gets an error and falls back to text."""
    def deco(fn):
        def wrapper(*a, **k):
            lock = _RLOCK[0]
            if not lock.acquire(timeout=timeout):
                raise RuntimeError("renderer busy")
            box = {}

            def run():
                try:
                    box["r"] = fn(*a, **k)
                except Exception as e:
                    box["e"] = e
                finally:
                    lock.release()
            t = _th.Thread(target=run, daemon=True)
            t.start()
            t.join(timeout)
            if t.is_alive():
                _RLOCK[0] = _th.Lock()     # abandon the stuck browser; later renders get a fresh lock
                print("render timed out:", fn.__name__, flush=True)
                raise RuntimeError("render timed out")
            if "e" in box:
                raise box["e"]
            return box.get("r")
        wrapper.__name__ = fn.__name__
        return wrapper
    return deco


@_guarded(45)
def render(html_doc, path, scale=2):
    """Render a card to PNG. Needs Playwright + Chromium."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        pg = b.new_page(viewport={"width": W, "height": H}, device_scale_factor=scale)
        pg.set_content(html_doc)
        pg.screenshot(path=path)
        b.close()
    return path


def banner(level, coin, dist_pct, side="", lev=""):
    """Slim header image for Telegram photo messages (caption carries the detail)."""
    word, color = LEVEL[level]
    d = "–" if dist_pct is None else f"{dist_pct:.1f}%"
    body = f"""
<div class="card" style="height:{BANNER_H}px;padding:44px 64px;justify-content:center">
  <div style="display:flex;justify-content:space-between;align-items:center">
    <div class="brand">{_mark(COLORS['mint'], 44)}AEGIS</div>
    <div class="pill live" style="color:{color};background:color-mix(in srgb,{color} 14%,transparent);border:1px solid color-mix(in srgb,{color} 40%,transparent)">● {word}</div>
  </div>
  <div style="display:flex;justify-content:space-between;align-items:baseline;margin-top:34px">
    <div style="font:800 92px/1 'Inter Display','Inter';letter-spacing:-0.02em">{_e(coin)} <span style="font:600 30px 'Inter';color:{COLORS['muted']};letter-spacing:0.04em">{_e(side).upper()} {_e(lev)}{'x' if lev else ''}</span></div>
    <div class="num" style="font:800 92px/1 'Inter Display','Inter';color:{color};letter-spacing:-0.02em">{d}</div>
  </div>
</div>"""
    return _doc(body).replace(f"height: {H}px", f"height: {BANNER_H}px")


BANNER_H = 400


@_guarded(45)
def render_banner(html_doc, path, scale=2):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        pg = b.new_page(viewport={"width": W, "height": BANNER_H}, device_scale_factor=scale)
        pg.set_content(html_doc)
        pg.screenshot(path=path)
        b.close()
    return path


# ---------------------------------------------------------------- animation
ANIM_JS = """
<script>
const ease = x => 1 - Math.pow(1 - Math.min(Math.max(x, 0), 1), 3);
const kids = [...document.querySelectorAll('.card > *')];
function fmt(v, el) {
  const d = +(el.dataset.dec || 0);
  return (el.dataset.pre || '') + v.toLocaleString('en-US', {minimumFractionDigits: d, maximumFractionDigits: d}) + (el.dataset.suf || '');
}
window.setT = ms => {
  kids.forEach((k, i) => {            // content slides in, one row after another
    const p = ease((ms - i * 70) / 420);
    k.style.opacity = p; k.style.transform = `translateY(${(1 - p) * 14}px)`;
  });
  document.querySelectorAll('.mfill').forEach(el => {
    const p = ease((ms - 350 - (+(el.dataset.d || 0)) * 90) / 900);
    el.style.width = (+el.dataset.w * p) + '%';
  });
  document.querySelectorAll('.count').forEach(el => {
    const p = ease((ms - 300) / 1000), from = +el.dataset.from, to = +el.dataset.v;
    el.textContent = fmt(from + (to - from) * p, el);
  });
  document.querySelectorAll('.pill.live').forEach(el => {   // the alert pill breathes
    const g = 0.5 + 0.5 * Math.sin(ms / 1400 * Math.PI * 2);
    el.style.boxShadow = `0 0 ${10 + 26 * g}px color-mix(in srgb, currentColor ${25 + 35 * g}%, transparent)`;
  });
  document.querySelectorAll('.head').forEach((el, i) => {    // three heads wake up in turn
    el.style.opacity = ease((ms - 300 - i * 260) / 260) ;
  });
};
setT(0);
</script>"""


@_guarded(150)
def render_video(html_doc, path, seconds=4.2, fps=30, scale=1.5, height=None):
    """Render an animated card to MP4 (H.264, silent). Telegram plays it as a looping animation."""
    import os, shutil, subprocess, tempfile
    from playwright.sync_api import sync_playwright
    h = height or H
    doc = html_doc.replace("</body>", ANIM_JS + "</body>")
    tmp = tempfile.mkdtemp()
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        pg = b.new_page(viewport={"width": W, "height": h}, device_scale_factor=scale)
        pg.set_content(doc)
        n = int(seconds * fps)
        for i in range(n):
            pg.evaluate(f"setT({i * 1000 / fps})")
            pg.screenshot(path=os.path.join(tmp, f"f{i:04d}.png"))
        b.close()
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(fps), "-i", os.path.join(tmp, "f%04d.png"),
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18", "-preset", "slow", "-movflags", "+faststart",
                    "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2", path], check=True)
    shutil.rmtree(tmp)
    return path


# ------------------------------------------------------------------ staged look (matches the launch film)
# The card floats on a dark stage under one mint key light, turned slightly in 3D with a mint rim,
# and a big tag on the left ("Shield" on a red bar, "4% from liquidation" under it), like shot 2 of the film.

def _usd(v):
    v = v or 0
    return f"${v / 1e9:,.2f}B" if v >= 1e9 else f"${v / 1e6:,.1f}M" if v >= 1e6 else f"${v / 1e3:,.0f}k" if v >= 1e3 else f"${v:,.0f}"


def liq_card(ev, st, when):
    """One liquidation for the live feed: the size, the market, and today's running total."""
    color = COLORS["bite"] if ev["side"] == "long" else COLORS["mint"]
    big = _usd(ev["usd"])
    body = f"""
<div class="card">
  <div class="top">
    <div class="brand">{_mark(COLORS['mint'])}AEGIS · LIVE</div>
    <div class="pill live" style="color:{color};background:color-mix(in srgb,{color} 14%,transparent);border:1px solid color-mix(in srgb,{color} 40%,transparent)">● {'STORM · ' if st.get('storm') else ''}LIQUIDATED</div>
  </div>
  <div style="margin-top:46px">
    <div class="num" style="font:800 150px/0.92 'Inter Display','Inter';letter-spacing:-0.035em;color:{color}">{big}</div>
    <div style="display:flex;align-items:baseline;gap:22px;margin-top:18px">
      <div style="font:800 56px 'Inter Display','Inter'">{_e(ev['coin'])}</div>
      <div style="font:600 26px 'Inter';color:{COLORS['muted']};letter-spacing:0.06em">{_e(ev['side']).upper()} · AT ${_px(ev['px'])}</div>
    </div>
  </div>
  <div style="display:flex;gap:64px;margin-top:40px">
    <div><div class="label">Caught today</div><div class="num" style="font:800 40px 'Inter Display','Inter';margin-top:6px">{_usd(st.get('usd'))}</div></div>
    <div><div class="label">Liquidations</div><div class="num" style="font:800 40px 'Inter Display','Inter';margin-top:6px">{st.get('count', 0)}</div></div>
    <div><div class="label">Longs / shorts</div><div class="num" style="font:800 40px 'Inter Display','Inter';margin-top:6px"><span style="color:{COLORS['bite']}">{_usd(st.get('long_usd'))}</span> <span style="color:{COLORS['faint']}">/</span> <span style="color:{COLORS['mint']}">{_usd(st.get('short_usd'))}</span></div></div>
  </div>
  <div class="foot"><span>Perps risk layer. Monitor your positions with Aegis.</span><span>Hyperliquid · {_e(when)}</span></div>
</div>"""
    return _doc(body)


def liq_tag(ev):
    color = COLORS["bite"] if ev["side"] == "long" else COLORS["mint"]
    return "Rekt", color, f"{_usd(ev['usd'])} {ev['coin']} {ev['side']}"


def status_tag(account, positions):
    """Tag for a status card: the worst thing on it, or Safe."""
    order = ["safe", "warn", "danger", "critical"]
    worst = max(positions, key=lambda p: order.index(p["level"])) if positions else None
    if worst is None or worst["level"] == "safe":
        if account["level"] != "safe":
            return tag_for(account["level"], sub=f"Account margin {account['ratio_pct']:.0f}% used")
        n = len(positions)
        return "Safe", COLORS["mint"], f"{n} position{'s' if n != 1 else ''}, all clear"
    return tag_for(worst["level"], sub=f"{worst['coin']} {worst['dist_pct']:.1f}% from liquidation")


def tag_for(level, dist_pct=None, sub=None):
    word, color = LEVEL[level]
    if sub is None:
        sub = "" if dist_pct is None else f"{dist_pct:.1f}% from liquidation"
    return word.capitalize(), color, sub


def _stage_doc(card_png_b64, word, color, sub):
    cw, ch = 810, round(810 * 9 / 16)
    cx, cy = 820, 365
    body = f"""
<div style="position:relative;width:{W}px;height:{H}px;overflow:hidden;
  background:radial-gradient(110% 85% at 66% 18%, rgba(15,26,46,0.95) 0%, rgba(9,13,22,0.92) 45%, #050608 100%)">
  <div style="position:absolute;left:{cx - cw * 0.75}px;top:{cy - ch * 0.8}px;width:{cw * 1.5}px;height:{ch * 1.6}px;
    background:radial-gradient(closest-side, rgba(61,139,255,0.12), rgba(61,139,255,0));filter:blur(10px)"></div>
  <div style="position:absolute;inset:0;perspective:1400px;perspective-origin:{cx}px {cy}px">
    <div style="position:absolute;left:{cx - cw / 2}px;top:{cy - ch / 2}px;width:{cw}px;height:{ch}px;
      transform:rotateY(-7deg) rotateX(2deg) translateZ(30px)">
      <div style="position:absolute;inset:0;border-radius:22px;box-shadow:-8px 12px 26px rgba(0,0,0,0.35),-26px 38px 70px rgba(0,0,0,0.45)"></div>
      <img src="data:image/png;base64,{card_png_b64}" style="position:absolute;inset:0;width:100%;height:100%">
      <div style="position:absolute;inset:0;border-radius:22px;box-shadow:inset 0 0 0 1.5px rgba(61,139,255,0.45),0 0 36px rgba(61,139,255,0.1)"></div>
    </div>
  </div>
  <div style="position:absolute;left:80px;top:{cy - 70}px;font-family:'CardFont';font-weight:700;color:{COLORS['fg']}">
    <div style="font-size:76px;line-height:1.05;position:relative;display:inline-block">
      <span style="position:absolute;left:-10px;right:-11px;top:1px;bottom:-3px;background:{color};border-radius:6px"></span>
      <span style="position:relative;color:#050505">{_e(word)}</span>
    </div>
    <div style="font-size:27px;font-weight:600;color:{COLORS['muted']};margin-top:16px;max-width:290px;line-height:1.3">{_e(sub)}</div>
  </div>
  <div style="position:absolute;inset:0;background:radial-gradient(ellipse 75% 70% at 50% 50%, rgba(0,0,0,0) 55%, rgba(0,0,0,0.45) 100%)"></div>
</div>"""
    return _doc(body)


@_guarded(45)
def render_staged(card_doc, path, word, color, sub, scale=2):
    """Card on the film's stage. One browser: cut the card out, then shoot the stage."""
    import base64
    from playwright.sync_api import sync_playwright
    cut = card_doc.replace("</style>", "html,body{background:transparent!important}.card{border-radius:30px}</style>", 1)
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        pg = b.new_page(viewport={"width": W, "height": H}, device_scale_factor=scale)
        pg.set_content(cut)
        png = pg.screenshot(omit_background=True)
        pg.set_content(_stage_doc(base64.b64encode(png).decode(), word, color, sub))
        pg.screenshot(path=path)
        b.close()
    return path


# ------------------------------------------------------------------ menu panels (same stage, glass panel on the right)

def _panel_doc(word, color, sub, inner):
    glass = ("background:linear-gradient(160deg, rgba(20,32,56,0.75), rgba(9,13,22,0.88));"
             "border:1.5px solid rgba(61,139,255,0.35);border-radius:26px;"
             "box-shadow:0 0 40px rgba(61,139,255,0.08), -20px 30px 70px rgba(0,0,0,0.45)")
    body = f"""
<div style="position:relative;width:{W}px;height:{H}px;overflow:hidden;font-family:'CardFont';color:{COLORS['fg']};
  background:radial-gradient(110% 85% at 66% 18%, rgba(15,26,46,0.95) 0%, rgba(9,13,22,0.92) 45%, #050608 100%)">
  <div style="position:absolute;left:470px;top:60px;width:760px;height:600px;
    background:radial-gradient(closest-side, rgba(61,139,255,0.10), rgba(61,139,255,0));filter:blur(10px)"></div>
  <div style="position:absolute;left:64px;top:56px;display:flex;align-items:center;gap:12px;font-weight:700;font-size:19px;letter-spacing:0.24em;color:{COLORS['muted']}">{_mark(COLORS['mint'], 30)} AEGIS</div>
  <div style="position:absolute;left:80px;top:290px;font-weight:700">
    <div style="font-size:72px;line-height:1.05;position:relative;display:inline-block">
      <span style="position:absolute;left:-10px;right:-11px;top:1px;bottom:-3px;background:{color};border-radius:6px"></span>
      <span style="position:relative;color:#050505">{_e(word)}</span>
    </div>
    <div style="font-size:26px;font-weight:600;color:{COLORS['muted']};margin-top:16px;max-width:330px;line-height:1.3">{_e(sub)}</div>
  </div>
  <div style="position:absolute;left:500px;top:120px;width:700px;height:480px;{glass};padding:44px 48px;display:flex;flex-direction:column">{inner}</div>
  <div style="position:absolute;inset:0;background:radial-gradient(ellipse 75% 70% at 50% 50%, rgba(0,0,0,0) 55%, rgba(0,0,0,0.45) 100%)"></div>
</div>"""
    return _doc(body)


def guard_panel():
    step = lambda n, t, s: f"""
    <div style="display:flex;gap:26px;align-items:flex-start;padding:26px 0;border-top:1px solid {COLORS['line']}">
      <div style="font-size:40px;font-weight:800;color:{COLORS['mint']};width:62px;font-variant-numeric:tabular-nums">{n}</div>
      <div><div style="font-size:32px;font-weight:700">{t}</div><div style="font-size:21px;color:{COLORS['muted']};margin-top:6px">{s}</div></div>
    </div>"""
    inner = (f"<div style='font-size:17px;letter-spacing:0.2em;color:{COLORS['faint']};font-weight:600;margin-bottom:14px'>THREE STEPS</div>"
             + step("01", "Paste your address", "Hyperliquid 0x…, or a Binance read-only key")
             + step("02", "Add a name", "Optional: main, degen, cold…")
             + step("03", "Monitoring", "Polled every 20 seconds"))
    return _panel_doc("Guard", COLORS["mint"], "Read-only. Aegis never asks for a key.", inner)


def levels_panel(warn, danger, critical):
    col = lambda v, label, c, what: f"""
    <div style="flex:1;text-align:center">
      <div style="font-size:62px;font-weight:800;line-height:1;color:{c};font-variant-numeric:tabular-nums">{v:g}%</div>
      <div style="font-size:22px;font-weight:700;letter-spacing:0.2em;color:{COLORS['fg']};margin-top:18px">{label}</div>
      <div style="font-size:19px;line-height:1.35;color:{COLORS['muted']};margin-top:10px">{what}</div>
    </div>"""
    inner = (f"<div style='font-size:17px;letter-spacing:0.2em;color:{COLORS['faint']};font-weight:600'>YOUR ALERTS</div>"
             f"<div style='flex:1;display:flex;align-items:center'><div style='display:flex;align-items:flex-start;width:100%'>{col(warn, 'WATCH', COLORS['growl'], 'Getting close')}{col(danger, 'BRACE', COLORS['bark'], 'Add margin<br>or cut size')}{col(critical, 'SHIELD', COLORS['bite'], 'Last warning<br>every 10m')}</div></div>"
             f"<div style='font-size:21px;color:{COLORS['muted']};text-align:center;border-top:1px solid {COLORS['line']};padding-top:22px'>distance from your liquidation price</div>")
    return _panel_doc("Levels", COLORS["growl"], "Pick how early Aegis warns you.", inner)


def render_cached(name, html_doc, cache_dir):
    import os
    os.makedirs(cache_dir, exist_ok=True)
    import hashlib
    # the file name carries a hash of the design, so a restyle never serves an old image
    path = os.path.join(cache_dir, f"{name}-{hashlib.sha1(html_doc.encode()).hexdigest()[:10]}.png")
    if not os.path.exists(path):
        render(html_doc, path, scale=1.5)
    return path


# ---------------------------------------------------------------- proof card for a real save
import os
_ASSETS = os.path.join(os.path.dirname(__file__), "assets")


def _b64file(path):
    import base64
    with open(path, "rb") as f:
        return base64.b64encode(f.read()).decode()


def level_color(dist_pct, levels=(15, 8, 4)):
    from .risk import level_for_distance
    return LEVEL[level_for_distance(dist_pct, *levels)][1]


def save_doc(coin, side, lev, size, venue, was, now, levels=(15, 8, 4), cut_pct=None, when=""):
    """The save card, told as the event: whose position, how close it came, what Aegis did, where it landed.
    A distance-to-liquidation track (liquidation on the left, safety to the right, level zones in their colours)
    with a 'before' marker and an 'after' marker, each in its level's colour."""
    f = os.path.join(_ASSETS, "fonts")
    pct = lambda v: f"{v:.1f}%" if v is not None else "—"
    land = now if now is not None else was
    wc, lc = level_color(was, levels), level_color(land, levels)
    scale = 2 * levels[0]                                   # track spans 0 .. twice the Watch level
    F = lambda v: max(0.0, min(1.0, (v or 0) / scale))
    X = lambda v: 100 * F(v)
    P = lambda v: f"calc(250px + (100% - 250px) * {F(v):.4f})"        # bar starts after the LIQUIDATION label
    close = now is not None and X(now) - X(was) < 22
    w, d, c = levels
    zones = (f'<i style="left:0;width:{X(c)}%;background:{LEVEL["critical"][1]}"></i>'
             f'<i style="left:{X(c)}%;width:{X(d) - X(c)}%;background:{LEVEL["danger"][1]}"></i>'
             f'<i style="left:{X(d)}%;width:{X(w) - X(d)}%;background:{LEVEL["warn"][1]}"></i>'
             f'<i style="left:{X(w)}%;width:{100 - X(w)}%;background:{LEVEL["safe"][1]}"></i>')
    ticks = ""
    after = (f'<div class="mk after" style="left:{P(now)};--c:{lc}"><div class="dot"></div>'
             f'<div class="lab"><span>AFTER</span><b>{pct(now)}</b></div></div>') if now is not None else ""
    move = (f'<div class="move" style="left:{P(was)};width:calc((100% - 250px) * {F(now) - F(was):.4f})"></div>') if now is not None else ""
    lev_s = f" {lev:g}x" if lev else ""
    did = f"Closed {cut_pct:g}% with one reduce-only order" if cut_pct else "One reduce-only order"
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>
@font-face{{font-family:Mi;src:url(data:font/woff2;base64,{_b64file(os.path.join(f, 'michroma.woff2'))})}}
@font-face{{font-family:Pct;src:url(data:font/woff2;base64,{_b64file(os.path.join(f, 'manrope-500.woff2'))});unicode-range:U+0025,U+2192,U+2014}}
@font-face{{font-family:Mr;src:url(data:font/woff2;base64,{_b64file(os.path.join(f, 'manrope-400.woff2'))})}}
@font-face{{font-family:Ms;src:url(data:font/woff2;base64,{_b64file(os.path.join(f, 'manrope-600.woff2'))})}}
*{{margin:0;padding:0;box-sizing:border-box}}
body{{width:1600px;background:#07080b;color:#eef1f6}}
.card{{position:relative;padding:76px 96px 70px;background:radial-gradient(80% 90% at 80% 0%,#0f1a2e 0%,#07080b 62%)}}
.card::before{{content:"";position:absolute;inset:0;background-image:linear-gradient(rgba(170,179,194,.035) 1px,transparent 1px),
  linear-gradient(90deg,rgba(170,179,194,.035) 1px,transparent 1px);background-size:64px 64px;pointer-events:none}}
.top{{display:flex;justify-content:space-between;align-items:center;position:relative}}
.brand{{font:20px Mi;letter-spacing:.32em;color:#aab3c2;display:flex;align-items:center;gap:14px}}
.live{{font:16px Mi;letter-spacing:.3em;color:{lc};display:flex;align-items:center;gap:12px}}
.live::before{{content:"";width:12px;height:12px;border-radius:50%;background:{lc};box-shadow:0 0 14px {lc}}}
.head{{margin-top:70px;position:relative}}
.k{{font:15px Mi;letter-spacing:.34em;color:#8a93a3}}
.pos{{font:76px Mi;margin-top:20px;letter-spacing:-.01em}} .pos em{{font-style:normal;color:#8a93a3}}
.meta{{font:30px Mr;color:#aab3c2;margin-top:18px}}
.track{{position:relative;margin:210px 0 0;height:22px}}
.track .bar{{position:absolute;top:0;bottom:0;left:250px;right:0;border-radius:11px;overflow:hidden;background:#141922}}
.track .bar i{{position:absolute;top:0;bottom:0;opacity:.28}}
.track u{{position:absolute;top:40px;transform:translateX(-50%);text-decoration:none;font:15px Pct,Mi;color:#6f7888}}
.liq{{position:absolute;left:0;top:50%;transform:translateY(-50%);font:15px Mi;letter-spacing:.3em;color:{LEVEL["critical"][1]}}}
.liq::after{{content:"";position:absolute;left:236px;top:-22px;width:4px;height:60px;background:{LEVEL["critical"][1]};border-radius:2px}}
.move{{position:absolute;top:8px;height:6px;background:linear-gradient(90deg,{wc},{lc});border-radius:3px;box-shadow:0 0 18px {lc}88}}
.mk{{position:absolute;top:50%;transform:translate(-50%,-50%)}}
.mk .dot{{width:40px;height:40px;border-radius:50%;background:#07080b;border:8px solid var(--c);box-shadow:0 0 24px var(--c)}}
.mk .lab{{position:absolute;left:50%;transform:translateX(-50%);text-align:center;white-space:nowrap}}
.mk .lab span{{display:block;font:14px Mi;letter-spacing:.32em;color:#8a93a3}}
.mk .lab b{{display:block;font:400 56px Pct,Mi;color:var(--c);margin-top:8px}}
.before .lab{{bottom:62px}} .after .lab{{bottom:62px}} .before.low .lab{{bottom:auto;top:62px}}
.did{{display:flex;gap:28px;align-items:center;margin-top:{170 if close else 110}px;font:30px Mr;color:#eef1f6;position:relative}}
.did .chk{{width:44px;height:44px;border-radius:50%;border:2px solid {lc};display:grid;place-items:center;color:{lc};font:24px Ms}}
.did small{{font:24px Mr;color:#8a93a3;margin-left:auto}}
.foot{{display:flex;justify-content:space-between;margin-top:56px;padding-top:28px;border-top:1px solid #1b222e;
  font:22px Mr;color:#8a93a3;position:relative}} .foot b{{color:#eef1f6;font-weight:400}}
</style></head><body><div class="card">
<div class="top"><div class="brand"><svg width="32" height="32" viewBox="0 0 120 120"><circle cx="60" cy="60" r="52" fill="none" stroke="#e6eaf1" stroke-width="7"/><circle cx="60" cy="60" r="8" fill="#e6eaf1"/><path d="M60 8 A52 52 0 0 1 110.6 47.5" fill="none" stroke="#3d8bff" stroke-width="9" stroke-linecap="round"/></svg>AEGIS</div>
<div class="live">POSITION SAVED{(" · " + _e(when)) if when else ""}</div></div>
<div class="head"><div class="k">A TRADER'S</div>
<div class="pos">{_e(coin.upper())} {_e(side.upper())}<em>{_e(lev_s.upper())}</em></div>
<div class="meta">{_e(size)} on {_e(venue)}, pulled back from liquidation</div></div>
<div class="track"><div class="liq">LIQUIDATION</div><div class="bar">{zones}</div>{ticks}{move}
<div class="mk before{' low' if close else ''}" style="left:{P(was)};--c:{wc}"><div class="dot"></div><div class="lab"><span>BEFORE</span><b>{pct(was)}</b></div></div>
{after}</div>
<div class="did"><div class="chk">✓</div>{_e(did)}<small>No withdrawal access</small></div>
<div class="foot"><span>Alerts are free. <b>Holders are protected.</b></span><span><b>$AEGIS</b> · @AegisLiqBot</span></div>
</div></body></html>"""


def render_save(doc, path):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        pg = b.new_page(viewport={"width": 1600, "height": 1000})
        pg.set_content(doc)
        pg.wait_for_timeout(300)
        pg.locator("body").screenshot(path=path, type="jpeg", quality=90)
        b.close()
    return path
