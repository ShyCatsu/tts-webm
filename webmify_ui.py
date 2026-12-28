#!/usr/bin/env python3
"""Point-and-click control panel for the Art Fixer / webmify daemon.

Run:  python3 webmify_ui.py
Opens http://127.0.0.1:8766 in your browser. From there you can
start/stop the daemon, pull updates, copy the Art Fixer button into
Tabletop Simulator's Saved Objects, and install a desktop launcher
so you never have to copy/paste commands again.
"""
import json, os, shutil, subprocess, sys, threading, urllib.request, webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent
BASE_URL = "https://raw.githubusercontent.com/ShyCatsu/tts-webm/main/webm"
DAEMON_PORT = 8765
UI_PORT = 8766
daemon_proc = None
log_lines = []


def log(msg):
    log_lines.append(str(msg))
    del log_lines[:-100]
    print(msg, flush=True)


def daemon_running():
    global daemon_proc
    if daemon_proc is not None and daemon_proc.poll() is None:
        return True
    daemon_proc = None
    # maybe one is already running from a terminal
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{DAEMON_PORT}/convert",
                                     data=b'{"urls": []}',
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=2)
        return True
    except Exception:
        return False


def start_daemon():
    global daemon_proc
    if daemon_running():
        return "Daemon already running."
    daemon_proc = subprocess.Popen(
        [sys.executable, str(REPO / "webmify_daemon.py"),
         "--repo", str(REPO), "--base-url", BASE_URL],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    def pump():
        for line in daemon_proc.stdout:
            log("[daemon] " + line.rstrip())
    threading.Thread(target=pump, daemon=True).start()
    return "Daemon started. Leave this window/program running while you play."


def stop_daemon():
    global daemon_proc
    if daemon_proc is not None and daemon_proc.poll() is None:
        daemon_proc.terminate()
        daemon_proc = None
        return "Daemon stopped."
    return "Daemon wasn't started from here (maybe it's in a terminal)."


def git_pull():
    proc = subprocess.run(["git", "-C", str(REPO), "pull", "--rebase"],
                          capture_output=True, text=True)
    out = (proc.stdout + proc.stderr).strip()
    log(out)
    return out or "Already up to date."


def copy_button():
    src = REPO / "Art_Fixer.json"
    candidates = [
        Path.home() / ".local/share/Tabletop Simulator/Saves/Saved Objects/Magic",
        Path.home() / ".local/share/Tabletop Simulator/Saves/Saved Objects",
        Path.home() / "My Games/Tabletop Simulator/Saves/Saved Objects/Magic",
    ]
    dest_dir = next((c for c in candidates if c.parent.exists()), candidates[0])
    dest_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy(src, dest_dir / "Art Fixer.json")
    return f"Copied Art Fixer to {dest_dir}. Delete the old spawned copy in TTS and spawn it fresh."


def install_launcher():
    desktop = Path.home() / "Desktop"
    apps = Path.home() / ".local/share/applications"
    apps.mkdir(parents=True, exist_ok=True)
    content = f"""[Desktop Entry]
Type=Application
Name=Art Fixer (webmify)
Comment=Control panel for the TTS Art Fixer daemon
Exec=python3 {REPO}/webmify_ui.py
Icon=applications-multimedia
Terminal=false
Categories=Game;Utility;
"""
    (apps / "art-fixer-webmify.desktop").write_text(content)
    if desktop.exists():
        target = desktop / "Art Fixer.desktop"
        target.write_text(content)
        target.chmod(0o755)
    return "Launcher installed. Look for 'Art Fixer' on your desktop / in your apps. (On the Deck desktop you may need to right-click it and allow launching.)"


def status():
    return {
        "daemon": daemon_running(),
        "ffmpeg": bool(shutil.which("ffmpeg")),
        "git": bool(shutil.which("git")),
        "repo": str(REPO),
        "log": log_lines[-30:],
    }


ACTIONS = {
    "start": start_daemon,
    "stop": stop_daemon,
    "pull": git_pull,
    "copy_button": copy_button,
    "install_launcher": install_launcher,
}

PAGE = """<!doctype html><html><head><meta charset="utf-8">
<title>Art Fixer control panel</title>
<style>
body{font-family:sans-serif;background:#17171c;color:#eee;max-width:640px;margin:2rem auto;padding:0 1rem}
button{display:block;width:100%;padding:1rem;margin:.6rem 0;font-size:1.1rem;border:0;border-radius:10px;background:#2e5e35;color:#fff;cursor:pointer}
button:hover{background:#387544} button.secondary{background:#33333d}
#status{background:#22222a;border-radius:10px;padding:1rem;white-space:pre-wrap}
#log{background:#101014;border-radius:10px;padding:1rem;white-space:pre-wrap;font-family:monospace;font-size:.85rem;max-height:300px;overflow:auto}
</style></head><body>
<h1>Art Fixer</h1>
<div id="status">checking...</div>
<button onclick="act('start')">▶ Start daemon</button>
<button onclick="act('pull')" class="secondary">⬇ Pull latest updates from GitHub</button>
<button onclick="act('copy_button')" class="secondary">🃏 Copy Art Fixer button into TTS Saved Objects</button>
<button onclick="act('install_launcher')" class="secondary">🖥 Install desktop launcher</button>
<button onclick="act('stop')" class="secondary">⏹ Stop daemon</button>
<p>Workflow: Start daemon → in TTS spawn Art Fixer → press FIX ART.</p>
<h3>Log</h3><div id="log"></div>
<script>
async function refresh(){
  const s = await (await fetch('/status')).json();
  document.getElementById('status').textContent =
    'Daemon: ' + (s.daemon ? 'RUNNING ✅' : 'not running ❌') +
    '\\nffmpeg: ' + (s.ffmpeg ? 'found ✅' : 'MISSING ❌') +
    '\\ngit: ' + (s.git ? 'found ✅' : 'MISSING ❌') +
    '\\nRepo: ' + s.repo;
  document.getElementById('log').textContent = s.log.join('\\n');
}
async function act(name){
  const r = await (await fetch('/action/' + name, {method:'POST'})).json();
  alert(r.message); refresh();
}
refresh(); setInterval(refresh, 3000);
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send_json(self, obj):
        body = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers(); self.wfile.write(body)

    def do_GET(self):
        if self.path == "/status":
            self.send_json(status()); return
        body = PAGE.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers(); self.wfile.write(body)

    def do_POST(self):
        name = self.path.rsplit("/", 1)[-1]
        fn = ACTIONS.get(name)
        if fn is None:
            self.send_json({"message": "Unknown action"}); return
        try:
            msg = fn(); log(msg)
        except Exception as e:
            msg = f"Failed: {e}"; log(msg)
        self.send_json({"message": msg})


if __name__ == "__main__":
    print(f"Art Fixer control panel: http://127.0.0.1:{UI_PORT}")
    threading.Timer(0.5, lambda: webbrowser.open(f"http://127.0.0.1:{UI_PORT}")).start()
    HTTPServer(("127.0.0.1", UI_PORT), Handler).serve_forever()
