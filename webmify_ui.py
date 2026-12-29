#!/usr/bin/env python3
"""Point-and-click control panel for the Art Fixer / webmify daemon.

Run:  python3 webmify_ui.py
Opens http://127.0.0.1:8766 in your browser. From there you can
start/stop the daemon, pull updates, copy the Art Fixer button into
Tabletop Simulator's Saved Objects, and install a desktop launcher
so you never have to copy/paste commands again.
"""
import base64, json, os, shutil, subprocess, sys, threading, urllib.request, webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent
BASE_URL = "https://cdn.jsdelivr.net/gh/ShyCatsu/tts-webm@main/webm"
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


def saved_objects_dir():
    candidates = [
        Path.home() / ".local/share/Tabletop Simulator/Saves/Saved Objects/Magic",
        Path.home() / ".local/share/Tabletop Simulator/Saves/Saved Objects",
        Path.home() / "My Games/Tabletop Simulator/Saves/Saved Objects/Magic",
    ]
    return next((c for c in candidates if c.parent.exists()), candidates[0])


def ensure_git_identity():
    subprocess.run(["git", "-C", str(REPO), "config", "user.email", "webmify@localhost"],
                   capture_output=True)
    subprocess.run(["git", "-C", str(REPO), "config", "user.name", "webmify"],
                   capture_output=True)


def copy_marvelizer():
    src = REPO / "Marvelizer.json"
    if not src.exists():
        return "Marvelizer.json not in repo yet - Pull latest updates first."
    dest_dir = saved_objects_dir()
    dest_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy(src, dest_dir / "Marvelizer.json")
    return f"Copied Marvelizer into {dest_dir}. Delete + respawn it in TTS to get the new version."


def copy_button():
    src = REPO / "Art_Fixer.json"
    dest_dir = saved_objects_dir()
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


def list_media():
    webm_dir = REPO / "webm"
    items = []
    if webm_dir.exists():
        for f in sorted(webm_dir.glob("*.webm")):
            items.append({
                "name": f.name,
                "size_kb": round(f.stat().st_size / 1024),
                "url": BASE_URL + "/" + f.name,
            })
    return items


def delete_media(name):
    if "/" in name or "\\" in name or not name.endswith(".webm"):
        return "Invalid file name."
    target = REPO / "webm" / name
    if not target.exists():
        return "That file is already gone."
    target.unlink()
    ensure_git_identity()
    subprocess.run(["git", "-C", str(REPO), "add", "-A", "webm"], capture_output=True)
    commit = subprocess.run(["git", "-C", str(REPO), "commit", "-m", f"webmify: remove {name}"],
                            capture_output=True, text=True)
    if commit.returncode != 0:
        return f"Deleted {name} locally, but commit failed: {(commit.stderr or commit.stdout).strip()[-200:]}"
    pull = subprocess.run(["git", "-C", str(REPO), "pull", "--rebase"],
                          capture_output=True, text=True)
    push = subprocess.run(["git", "-C", str(REPO), "push"],
                          capture_output=True, text=True)
    if push.returncode != 0:
        return f"Deleted {name} locally, but push failed: {(push.stderr or pull.stderr).strip()[-200:]}"
    return f"Deleted {name} and pushed. Cards using it will stop loading that art."


def upload_media(name, data_b64):
    name = Path(name).name
    if not name.lower().endswith(".webm"):
        return "Only .webm files, please (VP8 for TTS on Linux)."
    raw = base64.b64decode(data_b64)
    if not raw.startswith(b"\x1a\x45\xdf\xa3"):
        return "That doesn't look like a webm file."
    dest = REPO / "webm" / name
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(raw)
    ensure_git_identity()
    subprocess.run(["git", "-C", str(REPO), "add", "webm"], capture_output=True)
    commit = subprocess.run(["git", "-C", str(REPO), "commit", "-m", f"webmify: add {name}"],
                            capture_output=True, text=True)
    if commit.returncode != 0 and "nothing to commit" not in commit.stdout:
        return f"Saved {name} locally, but commit failed: {(commit.stderr or commit.stdout).strip()[-200:]}"
    subprocess.run(["git", "-C", str(REPO), "pull", "--rebase"], capture_output=True)
    push = subprocess.run(["git", "-C", str(REPO), "push"], capture_output=True, text=True)
    if push.returncode != 0:
        return f"Saved {name} locally, but push failed: {push.stderr.strip()[-200:]}"
    return f"Added {name} to the repo. TTS URL: {BASE_URL}/{name}"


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
    "copy_marvelizer": copy_marvelizer,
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
<button onclick="act('copy_marvelizer')" class="secondary">🦸 Copy Marvelizer into TTS Saved Objects</button>
<button onclick="act('install_launcher')" class="secondary">🖥 Install desktop launcher</button>
<button onclick="act('stop')" class="secondary">⏹ Stop daemon</button>
<p>Workflow: Start daemon → in TTS spawn Art Fixer → press FIX ART.</p>
<h3>Add art to the repo</h3>
<input type="file" id="upload" accept=".webm" style="margin:.6rem 0">
<button onclick="uploadFile()" class="secondary">⬆ Upload webm to repo</button>
<h3>Converted art in the repo</h3>
<div id="gallery">loading...</div>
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
async function gallery(){
  const items = await (await fetch('/media')).json();
  const el = document.getElementById('gallery');
  if (!items.length) { el.textContent = 'No converted webms yet.'; return; }
  el.innerHTML = items.map(i => `
    <div style="background:#22222a;border-radius:10px;padding:1rem;margin:.6rem 0">
      <video src="/webm/${i.name}" autoplay loop muted playsinline
             style="width:180px;border-radius:8px;display:block"></video>
      <div style="font-family:monospace;font-size:.85rem;margin:.5rem 0">${i.name} (${i.size_kb} KB)</div>
      <button class="secondary" onclick="navigator.clipboard.writeText('${i.url}');alert('URL copied')">Copy URL for TTS</button>
      <button class="secondary" onclick="del('${i.name}')">Delete</button>
    </div>`).join('');
}
async function del(name){
  if (!confirm('Delete ' + name + ' from the repo? Cards using it will break.')) return;
  const r = await (await fetch('/delete/' + name, {method:'POST'})).json();
  alert(r.message); gallery(); refresh();
}
async function uploadFile(){
  const f = document.getElementById('upload').files[0];
  if (!f) { alert('Pick a .webm file first'); return; }
  const data = await new Promise(res => {
    const r = new FileReader();
    r.onload = () => res(r.result.split(',')[1]);
    r.readAsDataURL(f);
  });
  const r = await (await fetch('/upload', {method:'POST',
    headers:{'Content-Type':'application/json'},
    body: JSON.stringify({name: f.name, data})})).json();
  alert(r.message); gallery(); refresh();
}
refresh(); gallery(); setInterval(refresh, 3000);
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
        if self.path == "/media":
            self.send_json(list_media()); return
        if self.path.startswith("/webm/"):
            name = self.path.rsplit("/", 1)[-1]
            target = REPO / "webm" / name
            if name.endswith(".webm") and target.exists():
                body = target.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "video/webm")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers(); self.wfile.write(body); return
            self.send_response(404); self.end_headers(); return
        body = PAGE.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers(); self.wfile.write(body)

    def do_POST(self):
        if self.path == "/upload":
            try:
                length = int(self.headers.get("Content-Length", 0))
                payload = json.loads(self.rfile.read(length) or b"{}")
                msg = upload_media(payload.get("name", ""), payload.get("data", ""))
                log(msg)
            except Exception as e:
                msg = f"Upload failed: {e}"; log(msg)
            self.send_json({"message": msg}); return
        if self.path.startswith("/delete/"):
            name = self.path.rsplit("/", 1)[-1]
            try:
                msg = delete_media(name); log(msg)
            except Exception as e:
                msg = f"Failed: {e}"; log(msg)
            self.send_json({"message": msg}); return
        name = self.path.rsplit("/", 1)[-1]
        fn = ACTIONS.get(name)
        if fn is None:
            self.send_json({"message": "Unknown action"}); return
        try:
            msg = fn(); log(msg)
        except Exception as e:
            msg = f"Failed: {e}"; log(msg)
        self.send_json({"message": msg})


def bootstrap():
    """If this file was downloaded on its own (not inside the clone),
    find or make the clone in ~/tts-webm and run the UI from there."""
    if (REPO / ".git").exists():
        return
    home_clone = Path.home() / "tts-webm"
    if not (home_clone / ".git").exists():
        print("First run: cloning ShyCatsu/tts-webm into ~/tts-webm ...")
        proc = subprocess.run(
            ["git", "clone", "git@github.com:ShyCatsu/tts-webm.git", str(home_clone)])
        if proc.returncode != 0:
            raise SystemExit("Clone failed. Make sure your GitHub SSH key is set up, "
                             "then run me again.")
    os.execv(sys.executable, [sys.executable, str(home_clone / "webmify_ui.py")])


if __name__ == "__main__":
    bootstrap()
    print(f"Art Fixer control panel: http://127.0.0.1:{UI_PORT}")
    threading.Timer(0.5, lambda: webbrowser.open(f"http://127.0.0.1:{UI_PORT}")).start()
    HTTPServer(("127.0.0.1", UI_PORT), Handler).serve_forever()
