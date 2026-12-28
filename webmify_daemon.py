#!/usr/bin/env python3
"""Local helper for the Art Fixer button in Tabletop Simulator.

The button POSTs mp4/gif URLs to http://127.0.0.1:8765/convert.
This daemon downloads each one, converts it to webm with ffmpeg,
writes it into <repo>/webm/, commits + pushes, and replies with a
{old_url: new_url} map so the button can rewrite the table.

Run it on the same machine as TTS, from inside your clone:
    python3 webmify_daemon.py --repo ~/tts-webm \
        --base-url https://raw.githubusercontent.com/ShyCatsu/tts-webm/main/webm
Requires: ffmpeg, git with push access to the repo.
"""
import argparse, hashlib, json, subprocess, tempfile, urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ARGS = None
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) tts-webmify"}


def download(url, dest):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=120) as r, open(dest, "wb") as f:
        while chunk := r.read(1 << 16):
            f.write(chunk)


def convert(url):
    name = hashlib.sha256(url.encode()).hexdigest()[:12] + ".webm"
    source = url
    if "imgur.com/" in url and url.lower().endswith(".webm"):
        # Imgur doesn't serve webm; the mp4 twin is the real file
        source = url[:-5] + ".mp4"
        if "://imgur.com/" in source:
            source = source.replace("://imgur.com/", "://i.imgur.com/")
    dest = Path(ARGS.repo).expanduser() / "webm" / name
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not dest.exists():
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / ("in.gif" if ".gif" in url.lower() else "in.mp4")
            download(source, src)
            subprocess.run([
                "ffmpeg", "-y", "-i", str(src), "-an",
                "-c:v", "libvpx-vp9", "-b:v", "0", "-crf", "32",
                "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2",
                "-deadline", "good", "-cpu-used", "2", str(dest),
            ], check=True, capture_output=True)
    return name, dest


def git_push():
    repo = str(Path(ARGS.repo).expanduser())
    subprocess.run(["git", "-C", repo, "add", "webm"], check=True)
    status = subprocess.run(["git", "-C", repo, "status", "--porcelain"],
                            capture_output=True, text=True)
    if status.stdout.strip():
        subprocess.run(["git", "-C", repo, "commit", "-m", "webmify: add converted webm(s)"], check=True)
        subprocess.run(["git", "-C", repo, "push"], check=True)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        if self.path != "/convert":
            self.send_response(404); self.end_headers(); return
        length = int(self.headers.get("Content-Length", 0))
        payload = json.loads(self.rfile.read(length) or b"{}")
        urls = payload.get("urls", [])
        mapping, errors = {}, {}
        for url in urls:
            try:
                name, _ = convert(url)
                mapping[url] = ARGS.base_url.rstrip("/") + "/" + name
                print(f"{url} -> {mapping[url]}")
            except Exception as e:
                errors[url] = str(e)
                print(f"FAILED {url}: {e}")
        try:
            git_push()
        except Exception as e:
            errors["_git"] = str(e)
            print(f"git push failed: {e}")
        body = json.dumps({"map": mapping, "errors": errors}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default="~/tts-webm")
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--port", type=int, default=8765)
    ARGS = ap.parse_args()
    print(f"webmify daemon on http://127.0.0.1:{ARGS.port}  repo={ARGS.repo}")
    HTTPServer(("127.0.0.1", ARGS.port), Handler).serve_forever()
