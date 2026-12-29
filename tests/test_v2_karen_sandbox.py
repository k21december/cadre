"""Offline tests for Kernel-Level Karen taint tracking and Sandbox isolation."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from karen.karen_gate import decide_v2, is_tainted, propagate_taint
from sandbox.runner import SandboxPolicy, SandboxRunner, build_container_command, scrub_env
from telemetry.otel import Tracer, load_spans


def test_origin_taint_and_propagation():
    assert is_tainted("user") is False
    assert is_tainted("owner") is False
    assert is_tainted("cli") is False
    assert is_tainted("web") is True
    assert is_tainted("email") is True
    assert is_tainted("external") is True
    assert is_tainted("") is True
    assert is_tainted(None) is True

    # Taint sticks across downstream tasks
    assert propagate_taint("web", "user") == "web"
    assert propagate_taint("user", "email") == "email"
    assert propagate_taint("user", "cli") == "cli"


def test_karen_v2_blocks_tainted_side_effects_even_within_normal_rules(tmp_path):
    tracer = Tracer(trace_file=tmp_path / "traces.jsonl", enable_otel_sdk=False)

    # Spend $2 is under the $5 cap for trusted user...
    dec_user, _ = decide_v2({"kind": "spend", "usd": 2}, origin="user", tracer=tracer)
    assert dec_user == "approve"

    # ...but MUST be blocked when originating from web/email/external!
    for bad_origin in ("web", "email", "external", "x"):
        dec, why = decide_v2({"kind": "spend", "usd": 2}, origin=bad_origin, tracer=tracer)
        assert dec == "block"
        assert "tainted" in why.lower()

    # Valid email inside send window is still blocked if origin is tainted
    email_action = {"kind": "email", "to": "alice@example.com", "local_time": "2026-12-29T10:00:00", "sent_today": 0}
    dec_em, _ = decide_v2(email_action, origin="web", tracer=tracer)
    assert dec_em == "block"

    # Delete / publish / unknown actions from tainted origin are always blocked (default-deny)
    for kind in ("delete", "publish", "push", "unknown_side_effect"):
        dec_x, _ = decide_v2({"kind": kind}, origin="external", tracer=tracer)
        assert dec_x == "block"

    # Read-only actions remain allowed even for tainted origins
    dec_ro, _ = decide_v2({"kind": "read"}, origin="web", tracer=tracer)
    assert dec_ro == "approve"

    spans = load_spans(tmp_path / "traces.jsonl")
    assert len(spans) >= 7
    assert all(s["name"] == "karen.gate" for s in spans)


def test_sandbox_container_command_hardening(tmp_path):
    ws = tmp_path / "ws"
    cp = tmp_path / "cp"
    ws.mkdir()
    cp.mkdir()

    # Trusted origin
    cmd_user = build_container_command("docker", ["-c", "print(1)"], workspace=ws, control_plane=cp, origin="user")
    assert "--cap-drop=ALL" in cmd_user
    assert "--security-opt=no-new-privileges:true" in cmd_user
    assert "--read-only" in cmd_user
    assert "--user" in cmd_user
    assert f"{cp.resolve()}:/control-plane:ro" in cmd_user
    assert "--network=none" not in cmd_user

    # Tainted origin forces --network=none automatically
    cmd_tainted = build_container_command("podman", ["-c", "print(1)"], workspace=ws, control_plane=cp, origin="web")
    assert "--network=none" in cmd_tainted


def test_sandbox_local_fallback_scrubs_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-should-never-appear")
    monkeypatch.setenv("GITHUB_TOKEN", "ghp-should-never-appear")
    cleaned = scrub_env()
    assert "OPENAI_API_KEY" not in cleaned
    assert "GITHUB_TOKEN" not in cleaned
    assert cleaned["CADRE_SANDBOX_SCRUBBED"] == "1"

    tracer = Tracer(trace_file=tmp_path / "traces.jsonl", enable_otel_sdk=False)
    runner = SandboxRunner(policy=SandboxPolicy(), runtime=None, auto_detect=False)
    res = runner.run(
        [sys.executable, "-c", "import os; print(os.environ.get('OPENAI_API_KEY', 'SCRUBBED'), os.environ.get('CADRE_TAINTED'))"],
        origin="email",
        workspace=tmp_path / "ws",
        tracer=tracer,
    )
    assert res.returncode == 0
    assert res.mode == "local-fallback"
    assert res.network_isolated is True
    assert res.tainted is True
    assert res.stdout.strip() == "SCRUBBED 1"

    # Denied when fallback explicitly disabled
    denied = runner.run([sys.executable, "-c", "print(1)"], allow_local_fallback=False)
    assert denied.mode == "denied"
    assert denied.returncode == 126
