#!/usr/bin/env python3
"""Draws a draft of the tool house_draw in a hidden Chrome on this computer, so that nobody has to open its link.

usage: draw.py [--chrome PROGRAM] [--minutes N]

It reads one line of JSON on its input: run the command that house_draw answers with as draw_here. It needs Python 3.9 and
Chrome or Chromium, and no package. It fetches one zip with the page and all that the page asks for, answers the page from it, and
sends the drawing back. Each of the two keys works once, for 15 minutes. Then call house_draw with the draft to see the pictures.

Chrome is started by itself, with a profile that is deleted afterwards. It gets the page from this program, at an address of this
computer that only it can open, and reaches nothing else."""
import argparse
import base64
import http.client
import http.cookies
import json
import os
import pathlib
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MOST = 4 << 20  # bytes of what the page may send at once
POLICY = "default-src 'none'; script-src 'self'; worker-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self'; img-src 'self' blob: data:; connect-src 'self' blob: data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
CHROMES = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/Applications/Chromium.app/Contents/MacOS/Chromium", "google-chrome", "google-chrome-stable", "chromium", "chromium-browser"]


class Wrong(Exception):
    pass


def visible(s, most=300):
    """text from elsewhere, for a terminal"""
    return "".join(c if c.isprintable() else " " for c in str(s))[:most]


class Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):
        return None  # the key is for one address


def ask(url, key, to=None, body=None):
    """fetches into the file `to`, or sends body"""
    r = urllib.request.Request(url, data=body, method="PUT" if body else "GET", headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    try:
        with urllib.request.build_opener(Stay).open(r, timeout=300) as res:
            if to:
                with open(to, "wb") as f:
                    shutil.copyfileobj(res, f)
            else:
                res.read()
    except urllib.error.HTTPError as e:
        try:
            why = json.loads(e.read(10000))["message"]
        except (ValueError, KeyError, TypeError):
            why = "no reason given"
        raise Wrong(f"the catalog answered {e.code}: {visible(why)}" + (". Call house_draw with the draft alone for a new command" if e.code == 401 else ""))
    except (OSError, http.client.HTTPException) as e:
        raise Wrong(f"{urllib.parse.urlsplit(url).hostname} did not answer: {visible(e)}")


def wanted(path, query):
    return path, tuple(sorted(urllib.parse.parse_qsl(query, keep_blank_values=True)))


def forward(to):
    return f'<!doctype html><meta name="referrer" content="no-referrer"><meta http-equiv="refresh" content="0;url={to}">'.encode()


class Door(ThreadingHTTPServer):
    """Lets in only the Chrome that this program started: the key in its first address opens once, for a cookie that every later request
    carries. Chrome gets the key from a file that only its owner reads, not on its command line, which any program can list."""
    daemon_threads = True

    def __init__(self, draft, pack):
        super().__init__(("127.0.0.1", 0), Page)
        self.draft, self.pack = draft, pack
        self.has = {wanted(a["path"], a["query"]): a for a in json.loads(pack.read("index.json"))}
        self.host = f"127.0.0.1:{self.server_address[1]}"
        self.key, self.cookie, self.spent = secrets.token_urlsafe(32), secrets.token_urlsafe(32), False
        self.lock, self.done = threading.Lock(), threading.Event()
        self.drawn, self.pictures, self.problem = {}, {}, ""

    def answer(self, path, query):
        a = self.has.get(wanted(path, query))
        with self.lock:
            return a and (a["type"], self.pack.read(a["file"]))

    def opens(self, key):
        with self.lock:
            ok = not self.spent and secrets.compare_digest(key.encode(), self.key.encode())
            self.spent = self.spent or ok
            return ok

    def end(self, problem=""):
        self.problem = self.problem or problem
        self.done.set()

    def handle_error(self, request, client_address):
        pass  # Chrome went away in the middle of an answer


class Page(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 60

    def log_message(self, *a):
        pass

    def answer(self, status, kind="text/plain", body=b"", **headers):
        self.send_response(status)
        for k, v in {"Content-Type": kind, "Content-Length": str(len(body)), "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Content-Security-Policy": POLICY, **headers}.items():
            self.send_header(k.replace("_", "-"), v)
        self.end_headers()
        self.wfile.write(body)

    def refuse(self, status=403):
        self.close_connection = True
        self.answer(status)

    def carries(self):
        try:
            got = http.cookies.SimpleCookie(self.headers.get("Cookie", "")).get("house")
        except http.cookies.CookieError:
            return False
        return got is not None and secrets.compare_digest(got.value.encode(), self.server.cookie.encode())

    def do_GET(self):
        door = self.server
        path, _, query = self.path.partition("?")
        if self.headers.get_all("Host") != [door.host]:
            return self.refuse()
        if not self.carries():
            if path == "/" and query.startswith("key=") and door.opens(query[4:]):
                # A page and not a redirect: the file that led here is another site, and the cookie does not go with a redirect of its request.
                return self.answer(200, "text/html; charset=utf-8", forward(f"/draw/{door.draft}"), Set_Cookie=f"house={door.cookie}; Path=/; HttpOnly; SameSite=Strict", Content_Security_Policy="default-src 'none'")
            return self.refuse()
        if got := door.answer(path, query):
            return self.answer(200, *got)
        if path != "/favicon.ico":
            door.end(f"the page asked for {visible(self.path)}, which the catalog did not send along: report that with feedback_send, and have the user open the link of the draft")
        self.refuse(404)

    def do_PUT(self):
        door = self.server
        own = f"/api/v1/drafts/{door.draft}"
        length = self.headers.get("Content-Length", "")
        if self.headers.get_all("Host") != [door.host] or self.headers.get("Origin") != f"http://{door.host}" or not self.carries():
            return self.refuse()
        if not length.isdigit() or int(length) > MOST:
            return self.refuse(413)
        body = self.rfile.read(int(length))
        if self.path.startswith(own + "/pictures/"):
            door.pictures[urllib.parse.unquote(self.path[len(own) + 10:])] = body
        elif self.path == own:
            door.drawn = json.loads(body)
        else:
            return self.refuse()
        if self.path == own and door.drawn.get("state") in ("drawn", "failed"):
            door.end()
        self.answer(204)


def find(asked):
    for c in [asked] if asked else CHROMES:
        if p := shutil.which(c):
            return p
    raise Wrong("no Chrome found. Name one with --chrome, or have the user open the link of the draft")


def draw(door, chrome, tmp, minutes):
    """until the page says that it is done"""
    threading.Thread(target=door.serve_forever, daemon=True).start()
    start = tmp / "start.html"
    start.touch(0o600)
    start.write_bytes(forward(f"http://{door.host}/?key={door.key}"))
    # On a Mac, Chrome copies itself at each start and leaves the copy when it is killed: hence the feature that is off, and SIGTERM below.
    p = subprocess.Popen([chrome, "--headless=new", "--mute-audio", "--disable-features=MacAppCodeSignClone", "--no-first-run", "--no-default-browser-check", "--disable-extensions", "--disable-sync", "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1", "--enable-unsafe-swiftshader", "--window-size=1400,1000", f"--user-data-dir={tmp / 'profile'}", start.as_uri()], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(int(minutes * 120)):
            if door.done.wait(.5):
                return
            if p.poll() is not None:
                raise Wrong(f"Chrome stopped by itself ({p.returncode})")
        raise Wrong(f"it was not drawn within {minutes:g} minutes")
    finally:
        if p.poll() is None:
            p.send_signal(signal.SIGTERM)
            try:
                p.wait(15)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait(15)
        door.shutdown()
        door.server_close()


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--chrome", help="the Chrome to draw with")
    a.add_argument("--minutes", type=float, default=6)
    a = a.parse_args()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))  # so that Chrome ends with this
    if sys.stdin.isatty():
        sys.exit("run the command that house_draw answers with, as draw_here")
    tmp = None
    try:
        try:
            job = json.loads(sys.stdin.readline())
            draft, url, pack, result = (job[k] for k in ("draft", "url", "pack", "result"))
        except (ValueError, KeyError, TypeError):
            raise Wrong("its input is not what house_draw gave")
        at = urllib.parse.urlsplit(url)
        if not re.fullmatch(r"draft-[a-z0-9]+", draft) or at.scheme != "https" and at.hostname not in ("127.0.0.1", "localhost"):
            raise Wrong("its input is not what house_draw gave")
        chrome = find(a.chrome)
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="house-draw-"))  # only its owner may read it
        ask(url, pack, to=tmp / "pack.zip")
        try:
            with zipfile.ZipFile(tmp / "pack.zip") as z:
                door = Door(draft, z)
                before = json.loads(door.answer(f"/api/v1/drafts/{draft}", "")[1])["drawn"]["state"]
                if before != "drawn":  # else the page would only show it
                    draw(door, chrome, tmp, a.minutes)
        except zipfile.BadZipFile:
            raise Wrong("the zip of the catalog did not come whole. Call house_draw with the draft alone for a new command")
        if before != "drawn":
            if door.problem:
                raise Wrong(door.problem)
            pictures = {k: base64.b64encode(v).decode() for k, v in door.pictures.items()}
            ask(url, result, body=json.dumps({"drawn": door.drawn, "pictures": pictures}).encode())
            if door.drawn["state"] == "failed":
                raise Wrong(visible(door.drawn.get("problem", "")))
        print(f"Drawn. Call house_draw with draft {draft} to see it.")
    except Wrong as e:
        sys.exit(f"not drawn: {e}")
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
