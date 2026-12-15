"""Safe Windows subprocess execution with full process-tree termination and pipe draining.

Prevents three classic Windows bugs across headless Edge/Chrome, LibreOffice, yt-dlp,
FFmpeg, and Tesseract subprocesses:
1. 4 KB stdout/stderr pipe deadlocks when polling without draining pipes.
2. Orphaned child processes (Edge Crashpad/renderers, soffice.bin, yt-dlp->ffmpeg)
   surviving ``proc.kill()`` and holding file locks on temporary directories.
3. ``TemporaryDirectory.__exit__`` raising ``PermissionError: [WinError 32]`` after
   a child process briefly keeps a lockfile open.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

CREATION_NO_WINDOW: int = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@dataclass(frozen=True)
class ProcessResult:
    returncode: int
    stdout: str
    stderr: str
    cancelled: bool = False
    timed_out: bool = False


def terminate_process_tree(proc: subprocess.Popen[bytes] | subprocess.Popen[str]) -> None:
    """Force-terminate a subprocess and all of its descendants on Windows/POSIX."""
    pid = getattr(proc, "pid", None)
    if os.name == "nt" and pid:
        try:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
                creationflags=CREATION_NO_WINDOW,
            )
        except Exception:
            pass

    if proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=2.0)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
            try:
                proc.wait(timeout=3.0)
            except Exception:
                pass
    else:
        try:
            proc.wait(timeout=1.0)
        except Exception:
            pass


def _drain_stream(
    stream,
    chunks: list[bytes],
    line_callback: Callable[[str], None] | None = None,
) -> None:
    """Drain a binary pipe until EOF, optionally dispatching decoded lines."""
    if stream is None:
        return
    try:
        if line_callback is None:
            while True:
                chunk = stream.read(4096)
                if not chunk:
                    break
                chunks.append(chunk)
        else:
            for raw_line in iter(stream.readline, b""):
                chunks.append(raw_line)
                try:
                    line_callback(raw_line.decode("utf-8", errors="replace"))
                except Exception:
                    pass
    except Exception:
        pass
    finally:
        try:
            stream.close()
        except Exception:
            pass


def run_cancellable_process(
    cmd: list[str],
    *,
    timeout: float = 120.0,
    cancel_event: threading.Event | None = None,
    cwd: str | Path | None = None,
    env: dict[str, str] | None = None,
    on_stdout_line: Callable[[str], None] | None = None,
    on_stderr_line: Callable[[str], None] | None = None,
    poll_interval: float = 0.08,
) -> ProcessResult:
    """Run an external command with concurrent pipe draining, timeout, and tree-kill cancel."""
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=str(cwd) if cwd is not None else None,
        env=env,
        creationflags=CREATION_NO_WINDOW,
    )

    stdout_chunks: list[bytes] = []
    stderr_chunks: list[bytes] = []
    t_out = threading.Thread(
        target=_drain_stream,
        args=(proc.stdout, stdout_chunks, on_stdout_line),
        daemon=True,
    )
    t_err = threading.Thread(
        target=_drain_stream,
        args=(proc.stderr, stderr_chunks, on_stderr_line),
        daemon=True,
    )
    t_out.start()
    t_err.start()

    cancelled = False
    timed_out = False
    deadline = time.monotonic() + max(1.0, float(timeout))

    try:
        while proc.poll() is None:
            if cancel_event is not None and cancel_event.is_set():
                cancelled = True
                terminate_process_tree(proc)
                break
            if time.monotonic() > deadline:
                timed_out = True
                terminate_process_tree(proc)
                break
            time.sleep(poll_interval)
    finally:
        if proc.poll() is None:
            terminate_process_tree(proc)
        t_out.join(timeout=3.0)
        t_err.join(timeout=3.0)

    rc = proc.returncode if proc.returncode is not None else -1
    out_text = b"".join(stdout_chunks).decode("utf-8", errors="replace")
    err_text = b"".join(stderr_chunks).decode("utf-8", errors="replace")
    return ProcessResult(
        returncode=rc,
        stdout=out_text,
        stderr=err_text,
        cancelled=cancelled,
        timed_out=timed_out,
    )


@contextlib.contextmanager
def safe_temp_dir(prefix: str = "altconvert_") -> Iterator[Path]:
    """Create a temp directory whose cleanup retries briefly and never crashes on WinError 32."""
    raw_dir = tempfile.mkdtemp(prefix=prefix)
    path = Path(raw_dir)
    try:
        yield path
    finally:
        for attempt in range(4):
            if not path.exists():
                break
            try:
                shutil.rmtree(path)
                break
            except OSError:
                if attempt < 3:
                    time.sleep(0.15 * (attempt + 1))
                else:
                    shutil.rmtree(path, ignore_errors=True)
