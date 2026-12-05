"""Drive the dashboard in headless Chrome, capture frames, and lay the narration clips on a timeline."""
import asyncio, base64, json, subprocess, sys, time, urllib.request
from pathlib import Path
import websockets

CH = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
HERE = Path(__file__).parent
FRAMES = HERE / "frames"
W, H = 1920, 1080


def dur(name):
    return float(subprocess.run(["ffprobe", "-v", "0", "-show_entries", "format=duration", "-of", "csv=p=0",
                                 str(HERE / f"{name}.aiff")], capture_output=True, text=True).stdout)


class CDP:
    def __init__(self, ws):
        self.ws, self.n, self.wait = ws, 0, {}

    async def pump(self):
        async for raw in self.ws:
            m = json.loads(raw)
            f = self.wait.pop(m.get("id"), None)
            if f and not f.done():
                f.set_result(m)

    async def call(self, method, **params):
        self.n += 1
        f = asyncio.get_event_loop().create_future()
        self.wait[self.n] = f
        await self.ws.send(json.dumps({"id": self.n, "method": method, "params": params}))
        return await f

    async def js(self, expr):
        r = await self.call("Runtime.evaluate", expression=expr, returnByValue=True)
        return r.get("result", {}).get("result", {}).get("value")


FIND = """(() => {
  const want = %s;
  const els = [...document.querySelectorAll('button, [role=tab], label')].filter(e => {
    const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 && e.innerText.trim().includes(want); });
  if (!els.length) {
    const all = [...document.querySelectorAll('p, span, div')].filter(e => {
      const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 && e.innerText.trim() === want; });
    if (!all.length) return null;
    const t = all[all.length - 1]; t.scrollIntoView({block: 'center'});
    const q = t.getBoundingClientRect();
    return [q.left - 24, q.top + q.height / 2];
  }
  const e = els[0]; e.scrollIntoView({block: 'center'});
  const r = e.getBoundingClientRect();
  return [r.left + Math.min(r.width / 2, 120), r.top + r.height / 2];
})()"""

RING = """(() => { let d = document.getElementById('demo-ring'); if (!d) { d = document.createElement('div'); d.id = 'demo-ring';
  d.style.cssText = 'position:fixed;width:44px;height:44px;border:5px solid #f2a600;border-radius:50%%;z-index:99999;pointer-events:none;background:rgba(242,166,0,0.25)';
  document.body.appendChild(d); } d.style.left = (%f - 22) + 'px'; d.style.top = (%f - 22) + 'px'; d.style.display = 'block'; })()"""


async def click(c, text, settle=1.2):
    pos = None
    for _ in range(20):
        pos = await c.js(FIND % json.dumps(text))
        if pos:
            break
        await asyncio.sleep(0.5)
    if not pos:
        raise RuntimeError(f"not found: {text}")
    await asyncio.sleep(0.4)
    pos = await c.js(FIND % json.dumps(text))
    x, y = pos
    await c.js(RING % (x, y))
    await asyncio.sleep(0.7)
    for kind in ("mousePressed", "mouseReleased"):
        await c.call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1)
    await asyncio.sleep(0.4)
    await c.js("document.getElementById('demo-ring').style.display='none'")
    await asyncio.sleep(settle)


async def scroll_to(c, y):
    await c.js(f"(document.querySelector('[data-testid=stMain]') || document.scrollingElement).scrollTo({{top: {y}, behavior: 'smooth'}})")
    await asyncio.sleep(1.0)


async def frames(c, stamps, stop):
    i = 0
    while not stop.is_set():
        t = time.monotonic()
        r = await c.call("Page.captureScreenshot", format="jpeg", quality=80)
        (FRAMES / f"f{i:05d}.jpg").write_bytes(base64.b64decode(r["result"]["data"]))
        stamps.append(t)
        i += 1
        await asyncio.sleep(max(0.0, 0.2 - (time.monotonic() - t)))


async def main():
    FRAMES.mkdir(exist_ok=True)
    for f in FRAMES.glob("*.jpg"):
        f.unlink()
    p = subprocess.Popen([CH, "--headless=new", "--remote-debugging-port=9334", f"--user-data-dir={HERE}/chrome",
                          f"--window-size={W},{H}", "--hide-scrollbars", "about:blank"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(60):
            try:
                tabs = json.load(urllib.request.urlopen("http://127.0.0.1:9334/json")); break
            except Exception:
                time.sleep(0.25)
        ws = await websockets.connect([t for t in tabs if t["type"] == "page"][0]["webSocketDebuggerUrl"], max_size=200_000_000)
        c = CDP(ws)
        pump = asyncio.create_task(c.pump())
        await c.call("Emulation.setDeviceMetricsOverride", width=W, height=H, deviceScaleFactor=1, mobile=False)
        await c.call("Page.navigate", url="http://localhost:8501")
        await asyncio.sleep(12)
        stamps, cues, stop = [], [], asyncio.Event()
        cap = asyncio.create_task(frames(c, stamps, stop))
        await asyncio.sleep(0.5)
        t0 = time.monotonic()

        async def say(name, extra=0.6):
            cues.append((name, time.monotonic() - t0))
            await asyncio.sleep(dur(name) + extra)

        def cue(name):
            cues.append((name, time.monotonic() - t0))
            return dur(name)

        await say("a_intro")
        d = cue("b_play")
        s = time.monotonic()
        await asyncio.sleep(0.8)
        await click(c, "Play the storm")
        await asyncio.sleep(max(0.0, d + 0.6 - (time.monotonic() - s)))
        for _ in range(8):                            # let the replay finish
            if await c.js("[...document.querySelectorAll('button')].some(b => b.innerText.includes('Stop') && !b.disabled)"):
                await asyncio.sleep(0.5)
            else:
                break
        await click(c, "Desk")
        await click(c, "Governed action", settle=1.5)
        await say("c1_stop2")
        d = cue("c2_approve")
        s = time.monotonic()
        await click(c, "Show an example request", settle=2.5)
        await asyncio.sleep(max(0.0, 5.0 - (time.monotonic() - s)))
        await click(c, "Approve", settle=3.0)
        await asyncio.sleep(max(0.0, d + 0.8 - (time.monotonic() - s)))
        await scroll_to(c, 0)
        await click(c, "Right but blocked", settle=1.5)
        await say("d1_stop3")
        await click(c, "Reveal outcome", settle=1.0)
        await say("d2_reveal")
        await click(c, "Authority lost", settle=1.5)
        d = cue("e_stop4")
        s = time.monotonic()
        await asyncio.sleep(6.0)
        await scroll_to(c, 520)
        await asyncio.sleep(max(0.0, d + 0.6 - (time.monotonic() - s)))
        await scroll_to(c, 0)
        await click(c, "Sponsor tools", settle=1.5)
        d = cue("f_tools")
        s = time.monotonic()
        await asyncio.sleep(11.0)
        await scroll_to(c, 420)
        await asyncio.sleep(max(0.0, d + 0.6 - (time.monotonic() - s)))
        await say("g_close", extra=1.2)
        stop.set()
        await cap
        total = time.monotonic() - t0
        (HERE / "timeline.json").write_text(json.dumps({"stamps": [x - t0 for x in stamps], "cues": cues, "total": total}))
        print("recorded", round(total, 1), "s,", len(stamps), "frames")
        pump.cancel()
    finally:
        p.terminate()

asyncio.run(main())
