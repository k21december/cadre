"""Cami's own screen on the box: Xvfb :99, a headed Chromium with its own profile, and a private live view.

    Xvfb :99 ── Chromium (profile ~/.cami/browser-profile, CDP on 127.0.0.1:9222)
       └── x11vnc -localhost -rfbauth (5900) ── websockify BIND:6080 + /usr/share/novnc ── HUD Live panel

Each piece is its own process group (setsid), so stop() kills it and everything it spawned.
Chromium runs as a separate process (not inside our Python) and Playwright attaches over CDP; that
way the browser outlives one task, takeover can attach a second Playwright client, and stop() is one killpg.
BIND is the Tailscale IP when Tailscale is up, else 127.0.0.1. Never 0.0.0.0.
"""
import json
import os
import secrets
import shutil
import signal
import socket
import subprocess
import tempfile
import time
from pathlib import Path

import cami

DISPLAY = os.environ.get("CAMI_DISPLAY", ":99")  # overridable so two test runs never share a screen
SCREEN = "1280x800x24"
# The box's own remote desktop (display :1) already holds 5900/6080, so Cami uses the display-:99
# convention (5900+99) and 6099. Env-overridable for a clean machine.
VNC_PORT = int(os.environ.get("CAMI_VNC_PORT", 5999))
WEB_PORT = int(os.environ.get("CAMI_WEB_PORT", 6099))
CDP_PORT = int(os.environ.get("CAMI_CDP_PORT", 9222))
HOME_DIR = Path(os.environ.get("CAMI_HOME", Path.home() / ".cami"))
PROFILE = HOME_DIR / "browser-profile"
VNC_PASS = HOME_DIR / "vnc.pass"          # x11vnc -rfbauth file (obfuscated, 0600)
VNC_SECRET = HOME_DIR / "vnc.secret"      # plaintext for the HUD to log in with (0600, never printed)
NOVNC = Path("/usr/share/novnc")
PIDS = cami.RUNTIME / f"display-{DISPLAY.lstrip(':')}.json"
ORDER = ("xvfb", "chromium", "x11vnc", "websockify")


def profile_dir() -> Path:
    """Cami's browser profile. Must sit under ~/.cami so it can never be the owner's personal Chrome."""
    p = PROFILE.resolve()
    assert p.is_relative_to(HOME_DIR.resolve()) and HOME_DIR.resolve().name == ".cami", p
    return p


def bind_host() -> str:
    """Tailscale IPv4 if tailscale is installed and up, else 127.0.0.1."""
    if shutil.which("tailscale"):
        try:
            ip = subprocess.run(["tailscale", "ip", "-4"], capture_output=True, text=True, timeout=5)
            addr = ip.stdout.strip().splitlines()[0] if ip.returncode == 0 and ip.stdout.strip() else ""
            if addr.startswith("100."):  # Tailscale CGNAT range; anything else means not up
                return addr
        except (OSError, subprocess.TimeoutExpired):
            pass
    return "127.0.0.1"


def live_url(host: str | None = None) -> str:
    return f"http://{host or bind_host()}:{WEB_PORT}/vnc.html?autoconnect=1&resize=scale"


def cdp_url() -> str:
    return f"http://127.0.0.1:{CDP_PORT}"


def ensure_password() -> None:
    """Generate the VNC password once. Fed to x11vnc on stdin (never argv, never printed)."""
    HOME_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    if VNC_PASS.exists() and VNC_SECRET.exists():
        return
    pw = secrets.token_urlsafe(6)[:8]  # VNC auth only uses the first 8 characters
    with tempfile.TemporaryDirectory(dir=HOME_DIR) as tmp:
        # Interactive -storepasswd writes $HOME/.vnc/passwd; a private HOME keeps it out of ~/.vnc.
        subprocess.run(["x11vnc", "-storepasswd"], input=f"{pw}\n{pw}\ny\n", text=True, timeout=10,
                       env={**os.environ, "HOME": tmp}, capture_output=True, check=True)
        os.replace(Path(tmp) / ".vnc" / "passwd", VNC_PASS)
    os.chmod(VNC_PASS, 0o600)
    fd = os.open(VNC_SECRET, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(pw)


def chromium_path() -> str:
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        return pw.chromium.executable_path


def no_password_prompts() -> None:
    """Turn off the "Save password?" bubble (it covers forms). Only while Chromium is down: it rewrites
    Preferences on exit, so this takes effect from the next start."""
    prefs = profile_dir() / "Default" / "Preferences"
    prefs.parent.mkdir(parents=True, exist_ok=True)
    d = json.loads(prefs.read_text()) if prefs.exists() else {}
    d["credentials_enable_service"] = False
    d.setdefault("profile", {})["password_manager_enabled"] = False
    tmp = prefs.with_suffix(".tmp")
    tmp.write_text(json.dumps(d))
    os.replace(tmp, prefs)


def commands(host: str) -> dict[str, list[str]]:
    assert host != "0.0.0.0" and host not in ("::", "[::]"), "never bind publicly"
    return {
        "xvfb": ["Xvfb", DISPLAY, "-screen", "0", SCREEN, "-nolisten", "tcp"],
        "chromium": [chromium_path(), f"--user-data-dir={profile_dir()}",
                     f"--remote-debugging-port={CDP_PORT}", "--remote-debugging-address=127.0.0.1",
                     "--no-first-run", "--no-default-browser-check", "--disable-sync",
                     "--hide-crash-restore-bubble", "--disable-session-crashed-bubble",  # a restart must not offer to reload filled tabs
                     "--password-store=basic", "--window-position=0,0", "--window-size=1280,800",
                     "--start-maximized", "about:blank"],
        "x11vnc": ["x11vnc", "-display", DISPLAY, "-rfbauth", str(VNC_PASS), "-localhost", "-forever",
                   "-shared", "-rfbport", str(VNC_PORT), "-quiet"],
        "websockify": ["websockify", "--web", str(NOVNC), f"{host}:{WEB_PORT}", f"127.0.0.1:{VNC_PORT}"],
    }


def _port_open(host: str, port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex((host, port)) == 0


def _wait(ok, what: str, secs: float = 20.0) -> None:
    end = time.monotonic() + secs
    while time.monotonic() < end:
        if ok():
            return
        time.sleep(0.2)
    raise RuntimeError(f"{what} did not come up within {secs:.0f}s")


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


def running() -> dict:
    """{name: pid} for pieces still alive, from the pid file."""
    if not PIDS.exists():
        return {}
    state = json.loads(PIDS.read_text())
    return {k: v for k, v in state.get("pids", {}).items() if _alive(v)}


def start() -> dict:
    """Start whatever isn't running yet. Returns {pids, bind, live_url, cdp_url}. Idempotent."""
    ensure_password()
    profile_dir().mkdir(parents=True, exist_ok=True)
    host = bind_host()
    alive = running()
    cmds = commands(host)
    env = {**os.environ, "DISPLAY": DISPLAY}
    log_dir = cami.RUNTIME / f"display-logs-{DISPLAY.lstrip(':')}"
    log_dir.mkdir(parents=True, exist_ok=True)
    checks = {
        "xvfb": lambda: Path(f"/tmp/.X11-unix/X{DISPLAY.lstrip(':')}").exists(),
        "chromium": lambda: _port_open("127.0.0.1", CDP_PORT),
        "x11vnc": lambda: _port_open("127.0.0.1", VNC_PORT),
        "websockify": lambda: _port_open(host, WEB_PORT),
    }
    pids = dict(alive)
    try:
        for name in ORDER:
            if name in alive:
                continue
            if name != "xvfb" and checks[name]():
                raise RuntimeError(f"{name}: its port is already taken by another program")
            if name == "xvfb" and checks[name]():
                raise RuntimeError(f"display {DISPLAY} is already in use by another program")
            if name == "chromium":
                no_password_prompts()
            with open(log_dir / f"{name}.log", "ab") as log:
                proc = subprocess.Popen(cmds[name], env=env, stdin=subprocess.DEVNULL, stdout=log,
                                        stderr=subprocess.STDOUT, start_new_session=True)
            pids[name] = proc.pid
            _save(pids, host)
            _wait(lambda: proc.poll() is None and checks[name](), name)
    except Exception:
        stop()
        raise
    return {"pids": pids, "bind": host, "live_url": live_url(host), "cdp_url": cdp_url()}


def _save(pids: dict, host: str) -> None:
    PIDS.parent.mkdir(parents=True, exist_ok=True)
    PIDS.write_text(json.dumps({"pids": pids, "bind": host}))


def stop() -> None:
    """Kill each piece's whole process group, newest first. Safe to call twice."""
    if not PIDS.exists():
        return
    pids = json.loads(PIDS.read_text()).get("pids", {})
    for name in reversed(ORDER):
        pid = pids.get(name)
        if not pid:
            continue
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(pid, sig)  # setsid made pid == pgid
            except ProcessLookupError:
                break
            end = time.monotonic() + 3
            while time.monotonic() < end and _alive(pid):
                time.sleep(0.1)
            if not _alive(pid):
                break
        try:
            os.waitpid(pid, os.WNOHANG)  # reap if it was our child
        except ChildProcessError:
            pass
    PIDS.unlink(missing_ok=True)


if __name__ == "__main__":
    import sys
    if sys.argv[1:] == ["stop"]:
        stop()
        print("stopped")
    else:
        info = start()
        print(json.dumps({k: info[k] for k in ("bind", "live_url", "cdp_url")}))
