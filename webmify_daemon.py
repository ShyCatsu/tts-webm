#!/usr/bin/env python3
"""Local helper for the Art Fixer button in Tabletop Simulator.

The button POSTs mp4/gif (and broken Imgur webm) URLs to
http://127.0.0.1:8765/convert. This daemon downloads each one,
converts it to webm with ffmpeg, writes it into <repo>/webm/,
commits + pushes, and replies with a {old_url: new_url} map so
the button can rewrite the table.

Run it on the same machine as TTS, from inside your clone:
    python3 webmify_daemon.py --repo ~/tts-webm \
        --base-url https://raw.githubusercontent.com/ShyCatsu/tts-webm/main/webm
Requires: ffmpeg, git with push access to the repo.
"""
import argparse, hashlib, json, shutil, subprocess, tempfile, time, urllib.error, urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ARGS = None
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"}


def candidate_sources(url):
    """URLs to try downloading, best first.

    Imgur doesn't serve .webm at all, and some uploads only exist as
    .gif while others only as .mp4, so try the twins. Also normalize
    imgur.com -> i.imgur.com, since the bare host serves an HTML page.
    """
    if "imgur.com/" in url:
        base = url
        for ext in (".webm", ".gifv", ".mp4", ".gif"):
            if base.lower().endswith(ext):
                base = base[: -len(ext)]
                break
        if "://imgur.com/" in base:
            base = base.replace("://imgur.com/", "://i.imgur.com/")
        return [base + ".mp4", base + ".gif"]
    return [url]


def download(url, dest):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=120) as r:
        ctype = r.headers.get_content_type()
        if ctype == "text/html":
            raise RuntimeError(f"{url} returned an HTML page, not a video")
        with open(dest, "wb") as f:
            while chunk := r.read(1 << 16):
                f.write(chunk)
    if dest.stat().st_size == 0:
        raise RuntimeError(f"{url} downloaded as an empty file")


def convert(url):
    if "raw.githubusercontent.com/" in url and url.lower().endswith(".webm"):
        # already one of ours; re-encode in place (e.g. VP9 -> VP8)
        name = url.rsplit("/", 1)[-1]
        dest = Path(ARGS.repo).expanduser() / "webm" / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            src = td / "in.webm"
            download(url, src)
            tmp_out = td / "out.webm"
            proc = subprocess.run([
                "ffmpeg", "-y", "-i", str(src), "-an",
                "-c:v", "libvpx", "-b:v", "0", "-crf", "12",
                "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2", "-pix_fmt", "yuv420p",
                "-deadline", "good", "-cpu-used", "2", str(tmp_out),
            ], capture_output=True, text=True)
            if proc.returncode != 0 or not tmp_out.exists() or tmp_out.stat().st_size == 0:
                tail = "\n".join(proc.stderr.strip().splitlines()[-3:])
                raise RuntimeError(f"ffmpeg re-encode failed on {url}: {tail}")
            shutil.move(str(tmp_out), str(dest))
        return name, dest
    name = hashlib.sha256(url.encode()).hexdigest()[:12] + ".webm"
    dest = Path(ARGS.repo).expanduser() / "webm" / name
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and dest.stat().st_size > 0:
        return name, dest
    errors = []
    for source in candidate_sources(url):
        try:
            with tempfile.TemporaryDirectory() as td:
                td = Path(td)
                src = td / ("in.gif" if source.lower().endswith(".gif") else "in.mp4")
                download(source, src)
                tmp_out = td / "out.webm"
                proc = subprocess.run([
                    "ffmpeg", "-y", "-i", str(src), "-an",
                    "-c:v", "libvpx", "-b:v", "0", "-crf", "12",  # VP8: Unity VideoPlayer on Linux cannot play VP9
                    "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2", "-pix_fmt", "yuv420p",
                    "-deadline", "good", "-cpu-used", "2", str(tmp_out),
                ], capture_output=True, text=True)
                if proc.returncode != 0 or not tmp_out.exists() or tmp_out.stat().st_size == 0:
                    tail = "\n".join(proc.stderr.strip().splitlines()[-3:])
                    raise RuntimeError(f"ffmpeg failed on {source}: {tail}")
                shutil.move(str(tmp_out), str(dest))
            return name, dest
        except Exception as e:
            errors.append(str(e))
    raise RuntimeError("; ".join(errors))


def git(*args, check=True):
    repo = str(Path(ARGS.repo).expanduser())
    proc = subprocess.run(["git", "-C", repo, *args],
                          capture_output=True, text=True)
    if check and proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: "
                           f"{(proc.stderr or proc.stdout).strip()[-400:]}")
    return proc


def git_push():
    # make sure commits can be authored on a fresh Deck
    git("config", "user.email", "webmify@localhost")
    git("config", "user.name", "webmify")
    git("add", "webm")
    if git("status", "--porcelain").stdout.strip():
        git("commit", "-m", "webmify: add converted webm(s)")
    # pull first: the repo may have moved (button/daemon updates)
    branch = git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip() or "main"
    pull = git("pull", "--rebase", "origin", branch, check=False)
    if pull.returncode != 0:
        # maybe the branch doesn't exist on the remote yet; push creates it
        push = git("push", "-u", "origin", branch, check=False)
        if push.returncode != 0:
            raise RuntimeError(f"git pull/push failed: {pull.stderr.strip()[-200:]} / {push.stderr.strip()[-200:]}")
        return
    push = git("push", "origin", branch, check=False)
    if push.returncode != 0:
        raise RuntimeError(f"git push failed: {push.stderr.strip()[-300:]}")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        if self.path != "/convert":
            self.send_response(404); self.end_headers(); return
        try:
            length = int(self.headers.get("Content-Length", 0))
            payload = json.loads(self.rfile.read(length) or b"{}")
            urls = payload.get("urls", [])
        except Exception as e:
            body = json.dumps({"map": {}, "errors": {"_request": str(e)}}).encode()
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers(); self.wfile.write(body); return
        mapping, errors = {}, {}
        for url in urls:
            try:
                name, _ = convert(url)
                mapping[url] = ARGS.base_url.rstrip("/") + "/" + name
                print(f"{url} -> {mapping[url]}", flush=True)
            except Exception as e:
                errors[url] = str(e)
                print(f"FAILED {url}: {e}", flush=True)
        if mapping:
            try:
                git_push()
            except Exception as e:
                # don't hand back URLs that aren't on GitHub yet;
                # keeping the originals lets the button retry cleanly
                errors["_git"] = str(e)
                mapping = {}
                print(f"git push failed: {e}", flush=True)
        if mapping:
            # verify each new URL actually serves before the button
            # rewrites anything; raw.githubusercontent can lag a push
            for url in list(mapping):
                new_url = mapping[url]
                if not new_url.startswith("https://raw.githubusercontent.com/"):
                    continue
                ok = False
                for attempt in range(6):
                    try:
                        req = urllib.request.Request(new_url, method="HEAD", headers=UA)
                        with urllib.request.urlopen(req, timeout=15) as r:
                            ok = r.status == 200
                    except Exception:
                        ok = False
                    if ok:
                        break
                    time.sleep(2)
                if not ok:
                    errors[url] = f"pushed but {new_url} not serving yet; URL left unchanged, press again in a bit"
                    del mapping[url]
                    print(f"NOT SERVING YET {new_url}", flush=True)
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
    if not shutil.which("ffmpeg"):
        raise SystemExit("ffmpeg not found on PATH - install it or put a static "
                         "build in ~/bin and add that to PATH, then restart me.")
    if not (Path(ARGS.repo).expanduser() / ".git").exists():
        raise SystemExit(f"{ARGS.repo} is not a git clone - clone the repo there first.")
    print(f"webmify daemon on http://127.0.0.1:{ARGS.port}  repo={ARGS.repo}", flush=True)
    HTTPServer(("127.0.0.1", ARGS.port), Handler).serve_forever()
