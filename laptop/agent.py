"""Laptop agent. Listens on 127.0.0.1 only; publish with `tailscale serve`."""
import asyncio, base64, ctypes, getpass, hashlib, hmac, io, json, logging, os, subprocess, sys, time
from pathlib import Path
import mss, psutil, pyautogui, pyotp, pyperclip
from aiohttp import web, WSMsgType
from PIL import Image

HOME = Path.home() / ".myremote"; DROP = Path.home() / "RemoteDrop"
HOME.mkdir(exist_ok=True); DROP.mkdir(exist_ok=True)
CFG = HOME / "config.json"
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s",
    handlers=[logging.StreamHandler(), logging.FileHandler(HOME / "audit.log")])
log = logging.getLogger("remote"); logging.getLogger("aiohttp.access").setLevel(logging.WARNING)
pyautogui.PAUSE = 0; pyautogui.FAILSAFE = False
if os.name == "nt": ctypes.windll.user32.SetProcessDPIAware()
state = {"fails": 0, "until": 0, "step": 0, "busy": False}

def scrypt(pw, salt): return hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1).hex()

def setup():
    pw = getpass.getpass("New password (12+ characters): ")
    if len(pw) < 12 or pw != getpass.getpass("Repeat: "): sys.exit("Too short or no match.")
    salt, secret = os.urandom(16), pyotp.random_base32()
    CFG.write_text(json.dumps({"salt": salt.hex(), "hash": scrypt(pw, salt), "totp": secret}))
    print("Add this key to your authenticator app (time-based):", secret)

def login(cfg, m):
    if time.time() < state["until"]: return False
    step = int(time.time() // 30)
    ok = hmac.compare_digest(scrypt(str(m.get("password", "")), bytes.fromhex(cfg["salt"])), cfg["hash"])
    ok &= step > state["step"] and pyotp.TOTP(cfg["totp"]).verify(str(m.get("code", "")))
    if ok: state.update(fails=0, step=step)
    else:
        state["fails"] += 1
        if state["fails"] >= 5: state.update(fails=0, until=time.time() + 900)
    return ok

def grab(width, quality):
    with mss.mss() as s: shot = s.grab(s.monitors[1])
    img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
    img.thumbnail((width, width)); out = io.BytesIO(); img.save(out, "JPEG", quality=quality)
    return out.getvalue()

KEYS = set(pyautogui.KEYBOARD_KEYS)
POWER = {"lock": "rundll32 user32.dll,LockWorkStation",
         "sleep": "rundll32 powrprof.dll,SetSuspendState 0,1,0",
         "restart": "shutdown /r /t 30", "shutdown": "shutdown /s /t 30", "cancel": "shutdown /a"}

def act(m):
    t = m["t"]
    if t in ("move", "click", "double", "right", "nudge"):
        w, h = pyautogui.size()
        if t == "nudge": return pyautogui.moveRel(int(m["x"]), int(m["y"]))
        if "x" in m: pyautogui.moveTo(int(min(max(m["x"], 0), 1) * (w-1)), int(min(max(m["y"], 0), 1) * (h-1)))
        if t == "click": pyautogui.click()
        if t == "double": pyautogui.doubleClick()
        if t == "right": pyautogui.rightClick()
    elif t == "scroll": pyautogui.scroll(int(m["d"]))
    elif t == "keys":
        keys = [k for k in m["k"] if k in KEYS][:4]
        if keys: pyautogui.hotkey(*keys)
    elif t == "type":  # paste, so Tamil and other Unicode text works
        pyperclip.copy(str(m["s"])[:5000]); pyautogui.hotkey("ctrl", "v")
    elif t == "clipget": return {"t": "clip", "s": pyperclip.paste()[:5000]}
    elif t == "clipset": pyperclip.copy(str(m["s"])[:5000])
    elif t == "status":
        b = psutil.sensors_battery()
        return {"t": "status", "s": f"CPU {psutil.cpu_percent()}%, RAM {psutil.virtual_memory().percent}%, battery {round(b.percent) if b else '?'}%"}
    elif t == "power":
        log.info("power: %s", m["a"]); subprocess.run(POWER[m["a"]].split(), check=False)
    elif t == "list": return {"t": "files", "f": sorted(p.name for p in DROP.iterdir() if p.is_file())}
    elif t in ("get", "put"):
        p = DROP / Path(str(m["n"])).name
        if p.is_symlink(): return
        if t == "get":
            if p.stat().st_size > 10_000_000: return {"t": "note", "s": "File is over 10 MB"}
            return {"t": "file", "n": p.name, "d": base64.b64encode(p.read_bytes()).decode()}
        if p.exists(): return {"t": "note", "s": "A file with that name already exists"}
        p.write_bytes(base64.b64decode(m["d"])); log.info("upload: %s", p.name)
        return {"t": "note", "s": "Sent to RemoteDrop"}

async def socket(req):
    if req.headers.get("Origin", "").split("://")[-1] != req.host: raise web.HTTPForbidden()
    ws = web.WebSocketResponse(max_msg_size=15_000_000, heartbeat=20); await ws.prepare(req)
    try:
        m = await ws.receive_json(timeout=60)
        await asyncio.sleep(1)
        if state["busy"] or not login(req.app["cfg"], m):
            log.info("login refused"); await ws.send_json({"t": "denied"}); return ws
        state["busy"] = True; log.info("PHONE CONNECTED (close this window to cut access)")
        if os.name == "nt": ctypes.windll.user32.MessageBeep(0)
        try:
            await ws.send_json({"t": "ok"}); last = time.time()
            async for msg in ws:
                if msg.type != WSMsgType.TEXT or time.time() - last > 600: break
                try:
                    m = json.loads(msg.data)
                    if m["t"] == "frame":
                        await ws.send_bytes(await asyncio.to_thread(grab, 1600 if m.get("hd") else 960, 70 if m.get("hd") else 45))
                        continue
                    if m["t"] != "status": last = time.time()
                    reply = act(m)
                    if reply: await ws.send_json(reply)
                except Exception as e:
                    log.warning("command failed: %r", e)
                    await ws.send_json({"t": "note", "s": "That didn't work. Is the laptop locked?"})
        finally:
            state["busy"] = False; log.info("phone disconnected")
    except (asyncio.TimeoutError, TypeError, ValueError): pass
    finally: await ws.close()
    return ws

async def index(_):
    return web.FileResponse(Path(__file__).with_name("index.html"), headers={"X-Frame-Options": "DENY", "Cache-Control": "no-store"})

if __name__ == "__main__":
    if sys.argv[1:] == ["setup"]: setup(); sys.exit()
    if not CFG.exists(): sys.exit("Run: python agent.py setup")
    app = web.Application(); app["cfg"] = json.loads(CFG.read_text())
    app.add_routes([web.get("/", index), web.get("/ws", socket)])
    web.run_app(app, host="127.0.0.1", port=8765)
