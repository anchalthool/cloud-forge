"""Subprocess helper: tool lookup, timeouts, and output truncation."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

MAX_OUTPUT_CHARS = 200_000


class ToolNotFoundError(RuntimeError):
    """A required CLI (terraform, checkov, cfn-lint) is not installed."""


@dataclass
class ProcResult:
    returncode: int
    stdout: str
    stderr: str
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out

    @property
    def combined(self) -> str:
        return "\n".join(part for part in (self.stdout, self.stderr) if part).strip()


def resolve_tool(name: str) -> str | None:
    """Find a CLI on PATH, falling back to the active virtualenv's bin dir
    (so `uvicorn` works even when the venv is not activated)."""
    found = shutil.which(name)
    if found:
        return found
    candidate = Path(sys.executable).parent / name
    return str(candidate) if candidate.exists() else None


def truncate(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    if len(text) <= limit:
        return text
    return f"... [truncated {len(text) - limit} chars] ...\n" + text[-limit:]


def _to_text(value: str | bytes | None) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


def run(
    cmd: list[str],
    *,
    cwd: Path | None = None,
    timeout: int,
    env: dict[str, str] | None = None,
    stdin: str | None = None,
) -> ProcResult:
    exe = resolve_tool(cmd[0])
    if exe is None:
        raise ToolNotFoundError(f"'{cmd[0]}' is not installed or not on PATH")

    full_env = {**os.environ, **(env or {})}
    log.debug("run %s (cwd=%s, timeout=%ss)", " ".join(cmd), cwd, timeout)
    try:
        proc = subprocess.run(
            [exe, *cmd[1:]],
            cwd=cwd,
            env=full_env,
            input=stdin,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        return ProcResult(
            returncode=-1,
            stdout=truncate(_to_text(exc.stdout)),
            stderr=truncate(_to_text(exc.stderr) + f"\nTimed out after {timeout}s"),
            timed_out=True,
        )
    return ProcResult(proc.returncode, truncate(proc.stdout), truncate(proc.stderr))
