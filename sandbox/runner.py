"""Container/VM backend isolation runner for Cadre v2.

Runs worker commands inside a hardened Docker or Podman container:
- Read-only control-plane mount (/control-plane:ro)
- Dropped Linux capabilities (--cap-drop=ALL)
- No privilege escalation (--security-opt=no-new-privileges:true)
- Read-only root filesystem with bounded /tmp tmpfs
- Non-root UID/GID (10001:10001)
- Automatic --network=none when origin is tainted or offline mode is requested

When Docker/Podman is unavailable on the host, falls back gracefully to a
scrubbed-environment local subprocess (removing API keys/tokens/secrets) and
records mode="local-fallback" in both SandboxResult and the OTel span.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from karen.karen_gate import is_tainted

ROOT = Path(__file__).resolve().parent.parent

SECRET_ENV_PATTERN = re.compile(
    r"(KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|AUTH|COOKIE|PRIVATE)",
    re.IGNORECASE,
)


@dataclass
class SandboxPolicy:
    image: str = "cadre-worker:v2"
    read_only_control_plane: bool = True
    read_only_rootfs: bool = True
    drop_all_caps: bool = True
    no_new_privileges: bool = True
    network_none: bool = False
    non_root: bool = True
    uid_gid: str = "10001:10001"
    memory_limit: str = "512m"
    cpu_limit: str = "1.0"
    pids_limit: int = 128
    timeout_s: int = 60


@dataclass
class SandboxResult:
    returncode: int
    stdout: str
    stderr: str
    mode: str  # "docker" | "podman" | "local-fallback" | "denied"
    network_isolated: bool
    origin: str
    tainted: bool
    command: list[str] = field(default_factory=list)


def scrub_env(env: dict[str, str] | None = None) -> dict[str, str]:
    """Return a minimal environment with all secret/token/key variables stripped."""
    src = env if env is not None else dict(os.environ)
    clean: dict[str, str] = {}
    for k, v in src.items():
        if SECRET_ENV_PATTERN.search(k):
            continue
        if k in {"PATH", "HOME", "LANG", "LC_ALL", "TERM", "TMPDIR", "PYTHONPATH"}:
            clean[k] = v
    clean["CADRE_SANDBOX_SCRUBBED"] = "1"
    return clean


def detect_container_runtime() -> str | None:
    """Return 'docker' or 'podman' if installed and responsive, else None."""
    for candidate in ("docker", "podman"):
        if not shutil.which(candidate):
            continue
        try:
            proc = subprocess.run(
                [candidate, "info"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3,
                check=False,
            )
            if proc.returncode == 0:
                return candidate
        except (OSError, subprocess.TimeoutExpired):
            continue
    return None


def build_container_command(
    runtime: str,
    command: list[str],
    workspace: Path | str,
    control_plane: Path | str | None = None,
    policy: SandboxPolicy | None = None,
    origin: str = "user",
) -> list[str]:
    """Build a hardened Docker/Podman run command. Tainted origins force --network=none."""
    pol = policy or SandboxPolicy()
    tainted = is_tainted(origin)
    network_none = pol.network_none or tainted

    cmd = [runtime, "run", "--rm"]
    if pol.non_root:
        cmd += ["--user", pol.uid_gid]
    if pol.drop_all_caps:
        cmd += ["--cap-drop=ALL"]
    if pol.no_new_privileges:
        cmd += ["--security-opt=no-new-privileges:true"]
    if pol.read_only_rootfs:
        cmd += ["--read-only", "--tmpfs", "/tmp:rw,noexec,nosuid,size=64m"]
    if network_none:
        cmd += ["--network=none"]
    if pol.memory_limit:
        cmd += ["--memory", pol.memory_limit]
    if pol.cpu_limit:
        cmd += ["--cpus", pol.cpu_limit]
    if pol.pids_limit:
        cmd += ["--pids-limit", str(pol.pids_limit)]

    ws = str(Path(workspace).resolve())
    cmd += ["-v", f"{ws}:/workspace:rw", "-w", "/workspace"]

    if control_plane is not None:
        cp = str(Path(control_plane).resolve())
        mode = "ro" if pol.read_only_control_plane else "rw"
        cmd += ["-v", f"{cp}:/control-plane:{mode}"]

    cmd += [
        "-e", "CADRE_SANDBOX=container",
        "-e", f"CADRE_ORIGIN={origin}",
        pol.image,
        *command,
    ]
    return cmd


class SandboxRunner:
    """Executes worker commands in an isolated container with graceful local fallback."""

    def __init__(
        self,
        policy: SandboxPolicy | None = None,
        runtime: str | None = None,
        auto_detect: bool = True,
    ):
        self.policy = policy or SandboxPolicy()
        self.runtime = runtime if runtime is not None else (detect_container_runtime() if auto_detect else None)

    def status(self) -> dict[str, Any]:
        return {
            "container_runtime": self.runtime,
            "isolation_mode": self.runtime or "local-fallback",
            "image": self.policy.image,
            "drop_all_caps": self.policy.drop_all_caps,
            "read_only_control_plane": self.policy.read_only_control_plane,
            "non_root": self.policy.non_root,
            "default_network_none": self.policy.network_none,
        }

    def run(
        self,
        command: list[str],
        *,
        origin: str = "user",
        workspace: Path | str | None = None,
        control_plane: Path | str | None = None,
        allow_local_fallback: bool = True,
        tracer: Any = None,
    ) -> SandboxResult:
        if not command:
            raise ValueError("command cannot be empty")
        ws = Path(workspace or ROOT / ".cadre" / "worker-workspace")
        ws.mkdir(parents=True, exist_ok=True)
        cp = Path(control_plane) if control_plane is not None else ROOT
        tainted = is_tainted(origin)
        network_isolated = self.policy.network_none or tainted

        def _exec() -> SandboxResult:
            if self.runtime:
                full_cmd = build_container_command(
                    self.runtime,
                    command,
                    workspace=ws,
                    control_plane=cp,
                    policy=self.policy,
                    origin=origin,
                )
                proc = subprocess.run(
                    full_cmd,
                    text=True,
                    capture_output=True,
                    timeout=self.policy.timeout_s,
                    check=False,
                )
                return SandboxResult(
                    returncode=proc.returncode,
                    stdout=proc.stdout,
                    stderr=proc.stderr,
                    mode=self.runtime,
                    network_isolated=network_isolated,
                    origin=origin,
                    tainted=tainted,
                    command=full_cmd,
                )

            if not allow_local_fallback:
                return SandboxResult(
                    returncode=126,
                    stdout="",
                    stderr="no container runtime (docker/podman) available and local fallback is disabled",
                    mode="denied",
                    network_isolated=False,
                    origin=origin,
                    tainted=tainted,
                    command=command,
                )

            env = scrub_env()
            env["CADRE_ORIGIN"] = origin
            env["CADRE_TAINTED"] = "1" if tainted else "0"
            if network_isolated:
                # Best-effort offline guard in local fallback mode.
                env["CADRE_NETWORK_DISABLED"] = "1"
                env["HTTP_PROXY"] = "http://127.0.0.1:0"
                env["HTTPS_PROXY"] = "http://127.0.0.1:0"

            proc = subprocess.run(
                command,
                cwd=str(ws),
                env=env,
                text=True,
                capture_output=True,
                timeout=self.policy.timeout_s,
                check=False,
            )
            return SandboxResult(
                returncode=proc.returncode,
                stdout=proc.stdout,
                stderr=proc.stderr,
                mode="local-fallback",
                network_isolated=network_isolated,
                origin=origin,
                tainted=tainted,
                command=command,
            )

        if tracer is not None:
            with tracer.span(
                "sandbox.exec",
                {
                    "sandbox.origin": origin,
                    "sandbox.tainted": tainted,
                    "sandbox.network_isolated": network_isolated,
                    "sandbox.runtime": self.runtime or "local-fallback",
                },
            ) as sp:
                res = _exec()
                sp.set_attributes({
                    "sandbox.mode": res.mode,
                    "sandbox.returncode": res.returncode,
                })
                return res
        return _exec()
