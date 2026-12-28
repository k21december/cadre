"""Cami's small web API for the HUD and the owner's phone: tasks, Stop, approvals, takeover, live view.

    python -m cami.api set-password   # once; stored as an scrypt hash in $CAMI_HOME/api.pass (0600)
    python -m cami.api serve          # binds display.bind_host() (Tailscale IP, else 127.0.0.1):CAMI_API_PORT

Stdlib only. Plain http: Tailscale already encrypts the hop between the owner's devices and the box.
"""
import hashlib
import hmac
import html
import http.cookies
import json
import os
import re
import secrets
import select
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from cami import board, daemon, grok, tasks
from cami.computer import display

PORT = int(os.environ.get("CAMI_API_PORT", 6181))  # 6081 is held by the box's own remote desktop
PASS_FILE = display.HOME_DIR / "api.pass"
SESSION_SECS = 12 * 3600
N, R, P = 2**14, 8, 1
FAILS_PER_IP, FAILS_GLOBAL, WINDOW = 5, 20, 60
M_HTML = (Path(__file__).parent / "web" / "m.html").read_text()
ACT_MAX_BODY, ACT_MAX_TEXT = 4096, 500
NO_PASSWORD = "No API password yet. Set one with: .venv/bin/python -m cami.api set-password"
# Where the web HUD is hosted; it calls this API cross-origin over Tailscale Serve HTTPS.
HUD_ORIGINS = {os.environ.get("CADRE_HUD_ORIGIN", "https://your-name.github.io")}
SERVE_HOST = os.environ.get("CAMI_SERVE_HOST", "your-box.your-tailnet.ts.net")  # tailscale serve :443 -> API
SERVE_NOVNC_PORT = int(os.environ.get("CAMI_SERVE_NOVNC_PORT", 8443))  # tailscale serve :8443 -> noVNC :6099


# -- password ---------------------------------------------------------------------------------
def _scrypt(pw: str, salt: bytes, n=N, r=R, p=P) -> bytes:
    return hashlib.scrypt(pw.encode(), salt=salt, n=n, r=r, p=p, dklen=32)


def set_password(pw: str, path: Path = PASS_FILE) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    salt = secrets.token_bytes(16)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:  # params stored so they can be raised later without breaking old files
        f.write(f"scrypt:{N}:{R}:{P}:{salt.hex()}:{_scrypt(pw, salt).hex()}\n")
    os.replace(tmp, path)


def check_password(pw: str, path: Path) -> bool:
    try:
        _, n, r, p, salt, want = path.read_text().strip().split(":")
    except (OSError, ValueError):
        return False
    return hmac.compare_digest(_scrypt(pw, bytes.fromhex(salt), int(n), int(r), int(p)), bytes.fromhex(want))


# -- auth: the one gate every /api/* route goes through -------------------------------------------
def authed(handler) -> bool:
    """Valid session from 'Authorization: Bearer <t>' (HUD's Rust side) or the cami_session cookie (/m)."""
    handler.via_cookie = False
    auth = handler.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        token = auth[7:].strip()
    else:
        jar = http.cookies.SimpleCookie()
        try:
            jar.load(handler.headers.get("Cookie", ""))
        except http.cookies.CookieError:
            return False
        token = jar["cami_session"].value if "cami_session" in jar else ""
        handler.via_cookie = True
    return handler.server.session_ok(token)


class Server(ThreadingHTTPServer):
    daemon_threads = True  # open SSE streams must not block shutdown

    def __init__(self, host: str, port: int, registry: tasks.Registry, pass_file: Path = PASS_FILE,
                 handle=None, publish=None):
        if host in ("0.0.0.0", "::", "[::]", ""):
            raise SystemExit("Refusing to listen on every interface. Cami only binds localhost or Tailscale.")
        super().__init__((host, port), Handler)
        self.registry, self.pass_file = registry, Path(pass_file)
        self.handle, self.publish = handle, publish  # None = real router.handle / ntfy reply topic (tests inject)
        self.edith_answer = None                     # None = cami.edith.answer (resumes Edith's claude session)
        self.origin = f"http://{host}:{self.server_address[1]}"
        self.live = display.live_url(host)
        self.sessions: dict[str, float] = {}   # token -> expiry, in memory: a restart signs everyone out
        self.fails: list[tuple[float, str]] = []  # (time, client ip) of failed logins
        self.lock = threading.Lock()

    def session_ok(self, token: str) -> bool:
        with self.lock:
            exp = self.sessions.get(token) if token else None
            if exp and exp < time.time():
                del self.sessions[token]
                exp = None
            return bool(exp)

    def new_session(self) -> str:
        token = secrets.token_hex(32)
        with self.lock:
            self.sessions[token] = time.time() + SESSION_SECS
        return token

    def blocked(self, ip: str) -> bool:
        with self.lock:
            now = time.time()
            self.fails = [(t, a) for t, a in self.fails if now - t < WINDOW]
            return sum(a == ip for _, a in self.fails) >= FAILS_PER_IP or len(self.fails) >= FAILS_GLOBAL

    def failed(self, ip: str) -> None:
        with self.lock:
            self.fails.append((time.time(), ip))

    def snapshot(self) -> dict:
        # Read tasks.json directly: Registry._read() rewrites the file (its lock context always saves),
        # which would bump the mtime the stream watches. os.replace makes this lock-free read consistent.
        try:
            all_tasks = json.loads(self.registry.state.read_text())
        except FileNotFoundError:
            all_tasks = {}
        clean = [{k: v for k, v in t.items() if k not in ("pid", "pgid")} for t in all_tasks.values()]
        running = sorted((t for t in clean if t["status"] in tasks.ACTIVE), key=lambda t: t["created"])
        done = sorted((t for t in clean if t["status"] not in tasks.ACTIVE), key=lambda t: t["updated"], reverse=True)
        owner = next((t for t in running if t.get("browser_owner")), None)
        browser = owner and {"task_id": owner["id"], "goal": owner["goal"], "mode": owner.get("mode", "cami")}
        return {"running": running, "history": done[:20], "browser": browser, "live_url": self.live}

    def later_publisher(self):
        """Where replies after the first go: the daemon's ntfy reply topic, or nowhere if not set up yet."""
        if self.publish:
            return self.publish
        topic = daemon.load_config().get("approve_topic")
        if not topic:
            return lambda r: None  # the task registry still records progress for the Tasks panel
        base = (os.environ.get("CAMI_NTFY_BASE") or os.environ.get("CAMI_NTFY_URL") or "https://ntfy.sh").rstrip("/")
        return daemon.http_publish(base, topic)

    def state_stamp(self):
        try:
            st = self.registry.state.stat()
            return st.st_mtime_ns, st.st_size, st.st_ino
        except FileNotFoundError:
            return None


class Handler(BaseHTTPRequestHandler):
    server: Server

    # Log only method, path, status. Never headers, cookies or bodies.
    def log_request(self, code="-", size="-"):
        sys.stderr.write(f"{self.command} {self.path.split('?')[0]} {code}\n")

    def log_message(self, *args):
        pass

    def cors_headers(self):
        """CORS for the hosted web HUD only (exact origin match). Other origins get no CORS headers."""
        origin = self.headers.get("Origin", "")
        if origin not in HUD_ORIGINS:
            return []
        return [
            ("Access-Control-Allow-Origin", origin),
            ("Access-Control-Allow-Methods", "GET, POST, OPTIONS"),
            ("Access-Control-Allow-Headers", "Authorization, Content-Type"),
            ("Access-Control-Allow-Credentials", "true"),
            ("Access-Control-Allow-Private-Network", "true"),
            ("Vary", "Origin"),
        ]

    def via_https(self) -> bool:
        """True when the browser reached us through Tailscale Serve (HTTPS); tailscaled sets X-Forwarded-Proto."""
        return self.headers.get("X-Forwarded-Proto", "").split(",")[0].strip().lower() == "https"

    def do_OPTIONS(self):
        self.send_response(204)
        for k, v in self.cors_headers():
            self.send_header(k, v)
        self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def send(self, code: int, body, ctype="application/json", headers=()):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in list(headers) + self.cors_headers():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.route("GET")

    def do_POST(self):
        self.route("POST")

    def route(self, method: str):
        path = self.path.split("?")[0]
        board_result = re.fullmatch(r"/api/board/(b[0-9a-f]{6})/result", path)
        if method == "POST" and path == "/api/relay":   # Jarvis forwards the owner's iMessage texts (same BOARD_TOKEN)
            return self.relay() if board_token_ok(self) else self.send(401, {"error": "sign in first"})
        if method == "POST" and board_result and board_token_ok(self):
            return self.board_result(board_result[1])   # Jarvis calls back with the separate board token
        if path.startswith("/api/") and path != "/api/login":
            if not authed(self):
                return self.send(401, {"error": "sign in first"})
            origin = self.headers.get("Origin")
            if method == "POST" and self.via_cookie and origin and origin != self.server.origin:
                return self.send(403, {"error": "That request came from another site, so I ignored it."})
        reg = self.server.registry
        if (method, path) == ("POST", "/api/login"):
            return self.login()
        if (method, path) == ("GET", "/m"):
            return self.page_m()
        if (method, path) == ("GET", "/live"):
            return self.page_live()
        if (method, path) == ("GET", "/api/live"):
            return self.send(200, {"url": self.live_url_with_password()})
        if (method, path) == ("GET", "/api/tasks"):
            return self.send(200, self.server.snapshot())
        if (method, path) == ("GET", "/api/tasks/stream"):
            return self.stream()
        m = re.fullmatch(r"/api/tasks/(\w+)/stop", path)
        if method == "POST" and m:
            t = reg.get(m[1])
            if not t:
                return self.send(404, {"error": "I can't find that task."})
            if t["status"] not in tasks.ACTIVE:
                return self.send(409, {"error": "That task already finished."})
            return self.send(200, {"ok": True, "task": _clean(reg.stop(m[1]))})
        if method == "POST" and path in ("/api/browser/takeover", "/api/browser/handback"):
            owner = reg.browser_owner()
            if not owner:
                return self.send(409, {"error": "Nothing is using the browser right now."})
            act = reg.takeover if path.endswith("takeover") else reg.handback
            return self.send(200, {"ok": True, "task": _clean(act(owner["id"]))})
        if (method, path) == ("GET", "/api/board"):
            return self.send(200, {"tasks": board.mod().tasks(50), "summary": board.mod().summary()})
        if (method, path) == ("GET", "/api/now"):
            return self.send(200, board.now().snapshot())
        if method == "POST" and board_result:
            return self.board_result(board_result[1])
        m = re.fullmatch(r"/api/board/(b[0-9a-f]{6})/answer", path)
        if method == "POST" and m:
            body = self.read_json()
            text = (body or {}).get("text")
            if not isinstance(text, str) or not text.strip() or len(text) > ACT_MAX_TEXT:
                return self.send(400, {"error": f"Send text: 1 to {ACT_MAX_TEXT} characters."})
            from cami import edith
            ok = (self.server.edith_answer or edith.answer)(m[1], text.strip())
            if not ok:
                return self.send(409, {"error": "That task isn't waiting for an answer."})
            return self.send(200, {"ok": True})
        if (method, path) == ("POST", "/api/act"):
            return self.act()
        m = re.fullmatch(r"/api/approve/(\w+)", path)
        if method == "POST" and m:
            t = reg.get(m[1])
            if not t or t.get("approval") != "pending":
                return self.send(409, {"error": "There's nothing waiting for your OK on that task."})
            return self.send(200, {"ok": True, "task": _clean(reg.approve(m[1]))})
        self.send(404, {"error": "not found"})

    def login(self):
        ip = self.client_address[0]
        if self.server.blocked(ip):
            return self.send(429, {"error": "Too many tries. Wait a minute and try again."})
        if not self.server.pass_file.exists():
            return self.send(401, {"error": NO_PASSWORD})
        try:
            size = int(self.headers.get("Content-Length", 0))
            pw = json.loads(self.rfile.read(min(size, 4096)) or b"{}").get("password", "")
        except (ValueError, AttributeError):
            pw = ""
        if not isinstance(pw, str) or not pw or not check_password(pw, self.server.pass_file):
            self.server.failed(ip)
            return self.send(401, {"error": "That password didn't work."})
        token = self.server.new_session()
        # No Secure flag: plain http inside Tailscale's encrypted tunnel; Secure would stop the cookie.
        cookie = f"cami_session={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age={SESSION_SECS}"
        self.send(200, {"ok": True, "token": token}, headers=[("Set-Cookie", cookie)])

    def read_json(self, limit=ACT_MAX_BODY * 4):
        try:
            size = int(self.headers.get("Content-Length", 0))
        except ValueError:
            size = -1
        if not 0 < size <= limit:
            return None
        try:
            v = json.loads(self.rfile.read(size))
        except ValueError:
            return None
        return v if isinstance(v, dict) else None

    def board_result(self, tid: str):
        """A bot (Jarvis) posts its result: {"result": ..., "status": "done"|"failed", "say": "..."}."""
        body = self.read_json()
        if body is None:
            return self.send(400, {"error": "Send a JSON object."})
        st = body.get("status", "done")
        if st not in ("done", "failed", "running", "waiting-you"):
            return self.send(400, {"error": "status must be done, failed, running or waiting-you"})
        b = board.mod()
        t = b.get(tid)
        if not t:
            return self.send(404, {"error": "no such board task"})
        say = str(body.get("say") or body.get("result") or "")[:300]
        t = b.update(tid, t["owner"], f"result: {say}" if say else "result posted", status=st,
                     result=body.get("result"))
        return self.send(200, {"ok": True, "task": t})

    def act(self):
        """One command in the owner's words, run exactly like a 'cami ...' ntfy message. Returns the first reply."""
        try:
            size = int(self.headers.get("Content-Length", 0))
        except ValueError:
            size = -1
        if not 0 < size <= ACT_MAX_BODY:
            return self.send(400, {"error": f"Send a JSON body under {ACT_MAX_BODY} bytes."})
        try:
            text = json.loads(self.rfile.read(size)).get("text")
        except (ValueError, AttributeError):
            return self.send(400, {"error": "That wasn't valid JSON."})
        if not isinstance(text, str) or not text.strip() or len(text.strip()) > ACT_MAX_TEXT:
            return self.send(400, {"error": f"Send text: 1 to {ACT_MAX_TEXT} characters."})
        first, later = [], self.server.later_publisher()
        # process() publishes its first reply before it starts any worker thread, so no lock is needed.
        daemon.process(text.strip(), lambda r: later(r) if first else first.append(r), handle=self.server.handle)
        r = first[0]
        if r.say == "On it." and not r.action:
            r.say = "On it. I'll tell you when it's done."
        self.send(200, daemon.payload(r))

    def stream(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in self.cors_headers():
            self.send_header(k, v)
        self.end_headers()
        stamp, last, quiet_since = object(), None, time.monotonic()
        try:
            while True:
                now_stamp = self.server.state_stamp()
                if now_stamp != stamp:
                    stamp = now_stamp
                    body = json.dumps(self.server.snapshot())
                    if body != last:
                        last = body
                        self.wfile.write(f"event: tasks\ndata: {body}\n\n".encode())
                        self.wfile.flush()
                        quiet_since = time.monotonic()
                if time.monotonic() - quiet_since >= 15:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    quiet_since = time.monotonic()
                # Doubles as the 0.5 s poll sleep: a readable socket with no data means the owner closed it.
                readable, _, _ = select.select([self.connection], [], [], 0.5)
                if readable and not self.connection.recv(1024):
                    return
        except (BrokenPipeError, ConnectionResetError, OSError):
            return

    def page_m(self):
        nonce = secrets.token_urlsafe(16)
        csp = (f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; "
               "connect-src 'self'; frame-src 'self'; img-src data:; form-action 'none'; "
               "base-uri 'none'; frame-ancestors 'none'")
        self.send(200, M_HTML.replace("NONCE", nonce).encode(), "text/html",
                  [("Content-Security-Policy", csp)])

    def relay(self):
        from . import relay
        try:
            size = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(size)) if 0 < size <= 4096 else None
        except (ValueError, AttributeError):
            body = None
        if not isinstance(body, dict) or not isinstance(body.get("text"), str):
            return self.send(400, {"error": 'Send JSON like {"text": "..."}.'})
        self.send(200, relay.handle(body["text"], source=str(body.get("from") or "imessage")[:20]))

    def live_url_with_password(self) -> str:
        """noVNC URL for a signed-in HUD. The VNC password rides in the #fragment, which browsers never send to a
        server, so it stays out of websockify/Serve logs; noVNC reads #password= itself."""
        live = self.server.live
        if self.via_https():
            live = f"https://{SERVE_HOST}:{SERVE_NOVNC_PORT}/vnc.html?autoconnect=1&resize=scale"
        pw = display.VNC_SECRET.read_text().strip() if display.VNC_SECRET.exists() else ""
        return live + (f"#password={pw}" if pw else "")

    def page_live(self):
        owner = self.server.snapshot()["browser"] if authed(self) else None
        bar = ""
        if owner:
            bar = (f'<p>Browser owned by task {html.escape(owner["task_id"])}: '
                   f'{html.escape(owner["goal"])}</p>')
        live = self.server.live
        if self.via_https():
            # Loaded over HTTPS (github.io HUD -> Tailscale Serve): an http:// noVNC iframe would be mixed content.
            live = f"https://{SERVE_HOST}:{SERVE_NOVNC_PORT}/vnc.html?autoconnect=1&resize=scale"
        src = html.escape(live)
        novnc_origin = re.match(r"https?://[^/]+", live)[0]
        page = (f'<!doctype html><html><head><meta charset="utf-8"><title>Browser Automator</title>'
                f'<meta name="viewport" content="width=device-width,initial-scale=1">'
                f'<link rel="icon" href="data:,"><style>html,body{{margin:0;height:100%;display:flex;'
                f'flex-direction:column;font:14px system-ui;background:#111;color:#eee}}p{{margin:6px 10px;'
                f'overflow-wrap:anywhere}}iframe{{flex:1;border:0;width:100%}}</style></head><body>'
                f'{bar}<iframe src="{src}" title="Browser Automator"></iframe></body></html>')
        csp = (f"default-src 'none'; style-src 'unsafe-inline'; img-src data:; frame-src {novnc_origin}; "
               "base-uri 'none'")  # no frame-ancestors: the HUD and /m embed this page
        # No X-Frame-Options and no frame-ancestors: the HUD (github.io) and /m embed this page.
        self.send(200, page.encode(), "text/html", [("Content-Security-Policy", csp)])


def board_token(path: str = grok.SECRETS_PATH, create: bool = False) -> str:
    """BOARD_TOKEN from secrets.env; with create=True, add a random one if absent. Never printed or logged."""
    tok = os.environ.get("BOARD_TOKEN") or grok._read_secrets(path).get("BOARD_TOKEN", "")
    if not tok and create:
        tok = secrets.token_urlsafe(32)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        with os.fdopen(fd, "a") as f:
            f.write(f"\nBOARD_TOKEN={tok}\n")
    return tok


def board_token_ok(handler) -> bool:
    auth = handler.headers.get("Authorization", "")
    want = board_token()
    return bool(want) and auth.startswith("Bearer ") and hmac.compare_digest(auth[7:].strip(), want)


def _clean(t: dict) -> dict:
    return {k: v for k, v in t.items() if k not in ("pid", "pgid")}


def main(argv: list[str]) -> None:
    if argv[:1] == ["set-password"]:
        import getpass
        pw = getpass.getpass("New password for Cami's web API: ") if sys.stdin.isatty() else sys.stdin.readline().rstrip("\n")
        if len(pw) < 8:
            raise SystemExit("Please use at least 8 characters.")
        set_password(pw)
        print(f"Password saved to {PASS_FILE}. Sign in again on your devices.")
    elif argv[:1] == ["serve"]:
        board_token(create=True)
        srv = Server(display.bind_host(), PORT, tasks.default)
        if not PASS_FILE.exists():
            print(NO_PASSWORD, file=sys.stderr)
        print(f"Cami API on {srv.origin} (phone page: {srv.origin}/m)", file=sys.stderr, flush=True)
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass
    else:
        raise SystemExit("usage: python -m cami.api set-password | serve")


if __name__ == "__main__":
    main(sys.argv[1:])
