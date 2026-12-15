import asyncio
from playwright.async_api import async_playwright
SHIELD='<svg viewBox="0 0 100 108"><path d="M50 6 L90 21 V50 C90 76 72 92 50 102 C28 92 10 76 10 50 V21 Z" fill="none" stroke="#f0b90b" stroke-width="7" stroke-linejoin="round"/><circle cx="31" cy="50" r="8" fill="#ffe27a"/><circle cx="50" cy="42" r="8" fill="#ff8a3d"/><circle cx="69" cy="50" r="8" fill="#ff4d5e"/></svg>'
def page(w,h,k,name,word="Cerberus",chip=False,links=False,url=True,stack=False,hold=True):
    lv='<div class="lv"><span><i style="background:#ffe27a"></i>Growl 15%</span><span><i style="background:#ff8a3d"></i>Bark 8%</span><span><i style="background:#ff4d5e"></i>Bite 4%</span></div>'
    lk=('<div class="lk"><span><em>Bot</em>@CerberusShieldBot</span><span><em>Live liqs</em>@CerberusUnderworld</span>'
        '<span><em>Chat</em>@CerberusERC20</span><span><em>X</em>@cerberuShield</span><span class="y"><em>Web</em>app-cerber.us</span></div>') if links else ''
    head=(f'<div class="main col">{SHIELD}<h1>{word}</h1></div>' if stack else f'<div class="main">{SHIELD}<h1>{word}</h1></div>')
    return f'''<!doctype html><html><head><meta charset="utf-8"><style>
@font-face{{font-family:Ox;src:url(Oxanium.woff2) format("woff2");font-weight:200 800}}
*{{margin:0;box-sizing:border-box}}
body{{width:{w}px;height:{h}px;overflow:hidden;font-family:Ox;color:#f7f3e6;
 background:radial-gradient({w*.42:.0f}px {h*.72:.0f}px at 50% 44%,rgba(70,54,6,.9),rgba(0,0,0,0) 70%),#000}}
.grid{{position:absolute;inset:0;background-image:linear-gradient(rgba(240,185,11,.06) 1px,transparent 1px),linear-gradient(90deg,rgba(240,185,11,.06) 1px,transparent 1px);
 background-size:{50*k:.0f}px {50*k:.0f}px;-webkit-mask-image:radial-gradient({w*.47:.0f}px {h*.66:.0f}px at 50% 46%,#000,transparent 75%)}}
.wrap{{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:{26*k:.0f}px}}
.main{{display:flex;align-items:center;gap:{28*k:.0f}px}} .main.col{{flex-direction:column;gap:{22*k:.0f}px}}
.main svg{{width:{96*k*(1.5 if stack else 1):.0f}px;filter:drop-shadow(0 0 {32*k:.0f}px rgba(240,185,11,.35))}}
h1{{font-weight:{500 if word.startswith("$") else 300};font-size:{104*k:.0f}px;line-height:1;letter-spacing:{".05em" if word.startswith("$") else "-.01em"};color:{"#f0b90b" if word.startswith("$") else "#f7f3e6"}}}
.txt{{text-align:center;margin-top:{-14*k:.0f}px}}
.tag{{color:#f0b90b;font-weight:500;font-size:{30*k:.0f}px;letter-spacing:.06em}}
.ven{{color:#857a5c;font-weight:300;font-size:{22*k:.0f}px;margin-top:{8*k:.0f}px}}
.lv{{display:flex;gap:{34*k:.0f}px;font-size:{22*k:.0f}px;color:#bdb397}}
.lv span{{display:flex;align-items:center;gap:{10*k:.0f}px}}.lv i{{width:{12*k:.0f}px;height:{12*k:.0f}px;border-radius:50%}}
.lk{{display:flex;gap:{30*k:.0f}px;flex-wrap:wrap;justify-content:center;max-width:{(w*.72 if w==h else w*.9):.0f}px}}
.lk span{{display:flex;flex-direction:column;align-items:center;font-size:{21*k:.0f}px;color:#f7f3e6}}
.lk em{{font-style:normal;font-size:{15*k:.0f}px;color:#857a5c}} .lk .y{{color:#f0b90b}}
.chip{{font-size:{19*k:.0f}px;font-weight:600;letter-spacing:.06em;color:#000;background:#f0b90b;border-radius:999px;padding:{6*k:.0f}px {18*k:.0f}px}}

.hold{{font-size:{27*k:.0f}px;font-weight:400;color:#f7f3e6;letter-spacing:.01em}} .hold b{{font-weight:600;color:#f0b90b}}
.url{{position:absolute;right:{56*k:.0f}px;top:{40*k:.0f}px;color:#f0b90b;font-size:{24*k:.0f}px}}
</style></head><body><div class="grid"></div>{'<div class="url">app-cerber.us</div>' if url else ''}
<div class="wrap">{head}<div class="txt"><p class="tag">Don't wake up liquidated.</p><p class="ven">Hyperliquid &amp; Binance Futures</p></div>{lv}{'<p class="hold">Alerts are free. <b>Holders get saved.</b></p>' if hold else ''}{lk}{'<span class="chip">NOW ON BSC</span>' if chip else ''}</div></body></html>'''
SETS=[("cerberus-dexscreener-header",1500,500,1,dict(word="$CERBERUS",chip=True)),
      ("cerberus-og-image",1200,630,1,dict(links=False,url=True)),
      ("cerberus-telegram-post",1280,640,1,dict(links=True,url=False)),
      ("cerberus-square",1080,1080,1.3,dict(word="$CERBERUS",links=True,url=False,chip=True,stack=True))]
async def m():
  async with async_playwright() as pw:
    b=await pw.chromium.launch()
    for name,w,h,k,kw in SETS:
        open(f"/tmp/bs/{name}.html","w").write(page(w,h,k,name,**kw))
        p=await b.new_page(viewport={'width':w,'height':h},device_scale_factor=2)
        await p.goto(f"file:///tmp/bs/{name}.html"); await p.wait_for_timeout(500)
        await p.screenshot(path=f"/tmp/bs/{name}.png")
        ov=await p.evaluate("(()=>{const e=document.querySelector('.wrap');return [...e.children].map(c=>{const r=c.getBoundingClientRect();return [Math.round(r.top),Math.round(r.bottom),Math.round((r.left+r.right)/2)]})})()")
        print(name, w, h, ov)
    await b.close()
asyncio.run(m())
