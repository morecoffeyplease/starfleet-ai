"""Disposable hosted diagnostic for the existing installed-dashboard witness."""

import os
from pathlib import Path
import platform
import re
import resource
import select
import shutil
import signal
import subprocess
import sys
import time
import unittest
from unittest import mock


COMPONENT = Path(__file__).resolve().parents[1] / "apps" / "pattern-buffer"
sys.path.insert(0, str(COMPONENT))
import test_pattern_buffer

TEST_NAME = "test_installed_command_runs_without_source_checkout"
REAL_POPEN = subprocess.Popen
TRACE_LIMIT = 16384


def redacted(data):
    return re.sub(r"(https?://[^\s#]+)#\S*", r"\1#<redacted>", data)


def run_case(mode):
    def launch(args, *positional, **kwargs):
        if not isinstance(args, (list, tuple)) or not args:
            return REAL_POPEN(args, *positional, **kwargs)
        if Path(args[0]).name != "pattern-buffer" or args[-1] != "dashboard":
            return REAL_POPEN(args, *positional, **kwargs)
        env = {**(kwargs.get("env") or os.environ), "PYTHONFAULTHANDLER": "1"}
        kwargs["env"] = env
        launcher = Path(args[0])
        print(f"{mode}: launcher shebang {launcher.open().readline().strip()}", flush=True)
        print(f"{mode}: python3 on PATH = {shutil.which('python3', path=env.get('PATH'))}", flush=True)
        if mode == "explicit-interpreter":
            args = [sys.executable, *args]
        started = time.monotonic()
        child = REAL_POPEN(args, *positional, **kwargs)
        terminate = child.terminate

        def terminate_with_diagnostic():
            elapsed = time.monotonic() - started
            if elapsed < 29 or child.poll() is not None:
                terminate()
                return
            print(f"{mode}: still running after {elapsed:.2f}s; requesting Python traceback", flush=True)
            child.send_signal(signal.SIGABRT)
            trace = bytearray()
            deadline = time.monotonic() + 5
            while len(trace) < TRACE_LIMIT:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                readable, _, _ = select.select([child.stdout], [], [], remaining)
                if not readable:
                    break
                chunk = os.read(child.stdout.fileno(), min(1024, TRACE_LIMIT - len(trace)))
                if not chunk:
                    break
                trace.extend(chunk)
            print(f"{mode}: bounded traceback ({len(trace)} bytes):\n"
                  f"{redacted(trace.decode('utf-8', errors='replace'))}", flush=True)
            if child.poll() is None:
                child.kill()
            child.wait(timeout=5)

        child.terminate = terminate_with_diagnostic
        return child

    print(f"=== {mode} ===", flush=True)
    suite = unittest.TestSuite([test_pattern_buffer.PatternBufferTests(TEST_NAME)])
    with mock.patch.object(subprocess, "Popen", side_effect=launch):
        return unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful()


if __name__ == "__main__":
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    print(f"Python {sys.version}; executable {sys.executable}; architecture {platform.machine()}", flush=True)
    direct = run_case("direct-launcher")
    explicit = run_case("explicit-interpreter")
    print(f"Diagnostic outcomes: direct={direct}; explicit={explicit}", flush=True)
    raise SystemExit(0 if direct and explicit else 1)
