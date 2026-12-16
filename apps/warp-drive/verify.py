#!/usr/bin/env python3
"""Isolated CLI acceptance for warp-drive; never uses default state or native sends."""

import concurrent.futures
import contextlib
import ctypes
import getpass
import hashlib
import importlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shlex
import shutil
import signal
import stat
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from unittest.mock import patch


ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
warp_drive = importlib.import_module("warp_drive")
policy = importlib.import_module("policy")
host = importlib.import_module("host")
HAILING_SOURCE = ROOT.parent / "hailing-frequencies" / "hailing_frequencies.py"
spec = importlib.util.spec_from_file_location("warp_verify_hailing", HAILING_SOURCE)
hailing = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hailing)


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def fixture_hailing_path(state):
    return Path(str(state) + "-hailing")


def enroll_fixture_owners(state, owners):
    directory = fixture_hailing_path(state)
    directory.mkdir(parents=True, exist_ok=True)
    config_path = directory / "config.json"
    if config_path.exists():
        try:
            config = json.loads(config_path.read_text())
        except (OSError, json.JSONDecodeError):
            config = {}
    else:
        config = {}
    if not isinstance(config, dict) or not isinstance(config.get("targets"), list):
        config = {"version": 1, "targets": [], "remind_after": 60,
                  "escalate_after": 120, "cooldown": 30, "interval": 10}
    known = {(item.get("harness"), item.get("session"), item.get("surface"))
             for item in config["targets"] if isinstance(item, dict)}
    for owner in owners:
        if owner.get("harness") not in ("claude", "codex"):
            continue
        try:
            session = str(uuid.UUID(str(owner["session"]))).upper()
            surface = str(uuid.UUID(str(owner["surface"]))).upper()
        except (KeyError, ValueError, TypeError, AttributeError):
            continue
        key = (owner["harness"], session, surface)
        if key in known:
            continue
        config["targets"].append({"label": "verify-fixture", "harness": key[0],
                                  "session": session, "surface": surface,
                                  "workspace": uuid_text(), "started_at": time.time(),
                                  "cutoff": time.time() + 3600})
        known.add(key)
    if owners:
        config.setdefault("version", 1)
        config.setdefault("remind_after", 60)
        config.setdefault("escalate_after", 120)
        config.setdefault("cooldown", 30)
        config.setdefault("interval", 10)
        config_path.write_text(json.dumps(config))
    return directory


def owners_in_cli_args(args):
    words = list(map(str, args))
    if not words:
        return []
    if words[0] == "batch":
        try:
            file_index = words.index("--file") + 1
            items = json.loads(Path(words[file_index]).read_text())
            return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []
        except (ValueError, IndexError, OSError, json.JSONDecodeError):
            return []
    if words[0] not in ("submit", "run"):
        return []
    boundary = words.index("--") if "--" in words else len(words)
    values = words[:boundary]
    owner = {}
    for flag in ("--harness", "--session", "--surface"):
        if flag in values:
            index = values.index(flag)
            if index + 1 < len(values):
                owner[flag[2:]] = values[index + 1]
    return [owner] if len(owner) == 3 else []


def run_cli(state, *args, cwd=None, ok=True, timeout=30, env=None):
    command = [sys.executable, str(ROOT / "warp_drive.py"), "--state-dir", str(state), *map(str, args)]
    process_env = os.environ.copy()
    if env:
        process_env.update(env)
    if not env or "WARP_DRIVE_HAILING_STATE" not in env:
        enrollment_dir = enroll_fixture_owners(state, owners_in_cli_args(args))
        process_env["WARP_DRIVE_HAILING_STATE"] = str(enrollment_dir)
    result = subprocess.run(command, cwd=cwd, text=True, capture_output=True, timeout=timeout, env=process_env)
    if ok and result.returncode != 0:
        raise AssertionError(f"CLI failed ({result.returncode}): {command}\n{result.stdout}\n{result.stderr}")
    if not ok and result.returncode == 0:
        raise AssertionError(f"CLI unexpectedly succeeded: {command}\n{result.stdout}")
    return result


def parse_json(result):
    return json.loads(result.stdout)


def uuid_text():
    return str(uuid.uuid4()).upper()


def owner_args(owner):
    return ["--harness", owner["harness"], "--session", owner["session"], "--surface", owner["surface"]]


def test_guide_and_install(temp):
    untouched = temp / "guide-state-must-not-exist"
    result = subprocess.run([sys.executable, str(ROOT / "warp_drive.py"), "--state-dir", str(untouched),
                             "guide", "--print"], text=True, capture_output=True, check=True)
    check(result.stdout == (ROOT / "guide.md").read_text(), "source guide output differs")
    check(not untouched.exists(), "guide --print created state")
    for command, expected in (("run", "status or inspect"),
                              ("status", "FIFO rank or ETA"),
                              ("inspect", "FIFO rank or ETA")):
        help_result = subprocess.run([sys.executable, str(ROOT / "warp_drive.py"), command,
                                      "--help"], text=True, capture_output=True, check=True)
        check(expected in " ".join(help_result.stdout.split()),
              f"{command} help omitted its passive diagnostic guidance")
    estimate_help = subprocess.run([sys.executable, str(ROOT / "warp_drive.py"), "submit",
                                    "--help"], text=True, capture_output=True, check=True)
    check(policy.POLICY_VERSION in estimate_help.stdout,
          "explicit CPU estimate help omitted its compatible scheduler policy")
    limit_help = subprocess.run([sys.executable, str(ROOT / "warp_drive.py"), "config",
                                 "--help"], text=True,
                                capture_output=True, check=True)
    check("maximum reserved heavy claims" in limit_help.stdout,
          "warning heavy limit help omitted its admission behavior")

    share, bin_dir, installed_state = temp / "share", temp / "bin", temp / "installed-state"
    install_command = [sys.executable, str(ROOT / "install.py"), "--share-dir", str(share),
                       "--bin-dir", str(bin_dir)]
    installed = subprocess.run(install_command, text=True, capture_output=True)
    check(installed.returncode == 0,
          f"installer CLI failed: {install_command}\n{installed.stdout}\n{installed.stderr}")
    runtimes = list((share / "runtimes").iterdir())
    check(len(runtimes) == 1, "installer did not publish one content-addressed runtime")
    runtime = runtimes[0]
    check(stat.S_IMODE(runtime.stat().st_mode) == 0o555,
          "installed runtime directory did not retain its read-only mode")
    for name in ("warp_drive.py", "host.py", "policy.py", "guide.md"):
        check(stat.S_IMODE((runtime / name).stat().st_mode) == 0o444,
              f"installed runtime file {name} did not retain its read-only mode")
    guide_command = [str(bin_dir / "warp-drive"), "--state-dir", str(installed_state),
                     "guide", "--print"]
    result = subprocess.run(guide_command, cwd=temp, text=True, capture_output=True)
    check(result.returncode == 0,
          f"installed guide CLI failed: {guide_command}\n{result.stdout}\n{result.stderr}")
    check(result.stdout == (ROOT / "guide.md").read_text(), "installed guide differs from source")
    check(not installed_state.exists(), "installed guide --print created state")


def test_install_removes_new_runtime_after_seal_failure(temp):
    spec = importlib.util.spec_from_file_location("warp_verify_install", ROOT / "install.py")
    installer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(installer)
    share, bin_dir = temp / "seal-failure-share", temp / "seal-failure-bin"
    runtime = share / "runtimes" / installer.digest_source(ROOT)
    chmod = os.chmod
    rmtree = shutil.rmtree

    def fail_runtime_seal(path, mode):
        if Path(path) == runtime and mode == 0o555:
            raise PermissionError("fixture runtime seal failure")
        chmod(path, mode)

    with patch.object(installer.os, "chmod", side_effect=fail_runtime_seal):
        try:
            installer.install(ROOT, share, bin_dir)
        except PermissionError as exc:
            check("fixture runtime seal failure" in str(exc), "unexpected runtime seal error")
        else:
            raise AssertionError("installer unexpectedly sealed the fixture runtime")
    check(not runtime.exists(), "installer left a partial runtime after sealing failed")
    check(not list(runtime.parent.glob(".warp-drive-*")), "installer left a staging runtime after sealing failed")

    def fail_runtime_cleanup(path):
        if Path(path) == runtime:
            raise PermissionError("fixture runtime cleanup failure")
        rmtree(path)

    with patch.object(installer.os, "chmod", side_effect=fail_runtime_seal), \
            patch.object(installer.shutil, "rmtree", side_effect=fail_runtime_cleanup):
        try:
            installer.install(ROOT, share, bin_dir)
        except RuntimeError as exc:
            check("cleanup also failed" in str(exc), "runtime cleanup failure was not reported")
        else:
            raise AssertionError("installer did not report cleanup failure")
    check(runtime.is_dir(), "fixture cleanup failure did not preserve its candidate for inspection")
    mode_before_retry = stat.S_IMODE(runtime.stat().st_mode)
    files_before_retry = {name: (runtime / name).read_bytes() for name in installer.FILES}
    try:
        installer.install(ROOT, share, bin_dir)
    except RuntimeError as exc:
        check("Existing runtime is not sealed" in str(exc), "unsealed runtime retry had an unexpected refusal")
    else:
        raise AssertionError("installer reused an unsealed runtime")
    check(stat.S_IMODE(runtime.stat().st_mode) == mode_before_retry,
          "refusing an unsealed runtime changed its mode")
    check({name: (runtime / name).read_bytes() for name in installer.FILES} == files_before_retry,
          "refusing an unsealed runtime changed its contents")


def test_product_command_inherits_caller_umask(temp):
    wrapper = temp / "caller-umask-exec.py"
    wrapper.write_text("import os,sys\nos.umask(int(sys.argv[1],8))\n"
                       "os.execv(sys.executable,[sys.executable,*sys.argv[2:]])\n")
    owner = {"harness": "codex", "session": uuid_text(), "surface": uuid_text()}

    def cli_command(mask, state, *args):
        return [sys.executable, str(wrapper), f"{mask:o}", str(ROOT / "warp_drive.py"),
                "--state-dir", str(state), *map(str, args)]

    def cli_environment(state):
        result = os.environ.copy()
        result["WARP_DRIVE_HAILING_STATE"] = str(enroll_fixture_owners(state, [owner]))
        return result

    def cli(mask, state, *args):
        result = subprocess.run(cli_command(mask, state, *args), text=True,
                                capture_output=True, timeout=30, env=cli_environment(state))
        check(result.returncode == 0,
              f"umask CLI failed: {args}\n{result.stdout}\n{result.stderr}")
        return result

    def json_documents(output):
        decoder = json.JSONDecoder()
        remaining = output.lstrip()
        values = []
        while remaining:
            value, end = decoder.raw_decode(remaining)
            values.append(value)
            remaining = remaining[end:].lstrip()
        return values

    def wait_for(predicate, description):
        deadline = time.time() + 15
        while time.time() < deadline:
            if predicate():
                return
            time.sleep(0.05)
        raise AssertionError(f"timed out waiting for {description}")

    for mask in (0o022, 0o027):
        for detached in (False, True):
            mode_name = "detached" if detached else "foreground"
            case = temp / f"product-umask-{mode_name}-{mask:03o}"
            state, worktree, target = case / "state", case / "repo", case / "product-directory"
            cli(mask, state, "init")
            worktree.mkdir(parents=True)
            code = ("import os,stat; from pathlib import Path; "
                    f"p=Path({str(target)!r}); os.mkdir(p,0o777); "
                    "Path(str(p/'mode.txt')).write_text(oct(stat.S_IMODE(p.stat().st_mode)))")
            key = f"umask-{mode_name}-{mask:03o}"
            request_args = ("--key", key, *owner_args(owner), "--size", "light",
                            "--family", "verify-umask", "--workers", "1",
                            "--expected-runtime", "60", "--repo", worktree,
                            "--worktree", worktree)
            log_mode = None
            if detached:
                run_result = cli(mask, state, "run", *request_args, "--detach", "--",
                                 sys.executable, "-c", code)
                documents = json_documents(run_result.stdout)
                request_id = documents[0]["request_id"]
                detached_result = documents[1]
                log_mode = stat.S_IMODE(Path(detached_result["log"]).stat().st_mode)
                helper = None
            else:
                helper = subprocess.Popen(cli_command(mask, state, "run", *request_args,
                    "--", sys.executable, "-c", code), text=True,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=cli_environment(state))

                def submitted():
                    with contextlib.closing(warp_drive.connect(state)) as db:
                        return db.execute("SELECT id FROM reservations WHERE request_key=?",
                                          (key,)).fetchone()

                wait_for(submitted, f"{mode_name} request submission")
                with contextlib.closing(warp_drive.connect(state)) as db:
                    request_id = db.execute("SELECT id FROM reservations WHERE request_key=?",
                                             (key,)).fetchone()[0]

            def attached():
                with contextlib.closing(warp_drive.connect(state)) as db:
                    return bool(warp_drive.current_request(db, request_id)["helper_id"])

            wait_for(attached, f"{mode_name} helper attachment")
            result = run_fixture_pass(state, 0.05)
            check(result["granted"] == request_id,
                  f"{mode_name} helper was not granted under caller umask {mask:03o}")
            if helper is not None:
                stdout, stderr = helper.communicate(timeout=20)
                check(helper.returncode == 0, f"foreground child failed: {stdout}\n{stderr}")
            else:
                wait_for(lambda: (target / "mode.txt").is_file(), "detached product directory")
                wait_for(lambda: parse_json(cli(mask, state, "inspect", request_id))[
                    "reservation"]["state"] == "finished", "detached completion")

            actual_mode = int((target / "mode.txt").read_text(), 8)
            expected_mode = 0o777 & ~mask
            state_mode = stat.S_IMODE(state.stat().st_mode)
            db_mode = stat.S_IMODE((state / "warp-drive.sqlite3").stat().st_mode)
            check(actual_mode == expected_mode,
                  f"{mode_name} product directory mode was {actual_mode:03o}, expected {expected_mode:03o} from caller umask {mask:03o}")
            check(state_mode == 0o700 and db_mode == 0o600 and
                  (log_mode is None or log_mode == 0o600),
                  f"private Warp-drive modes changed under caller umask {mask:03o}: "
                  f"state={state_mode:03o}, db={db_mode:03o}, log={log_mode}")


def test_policy_fixtures():
    light = policy.admission_decision({"size": "light", "workers": 1},
        target_cores=8, projected_cores=1, light_ready=True, pressure="normal",
        sample_fresh=True, now=110, last_heavy_grant=107, heavy_wait_seconds=0,
        active_heavy_cores=4)
    check(light[0] and light[1] == "light allowance admitted", "light work was blocked by heavy pacing")
    heavy = policy.admission_decision({"size": "heavy", "workers": 1},
        target_cores=8, projected_cores=1, light_ready=True, pressure="normal",
        sample_fresh=True, now=110, last_heavy_grant=107, heavy_wait_seconds=0,
        active_heavy_cores=4)
    check(not heavy[0] and heavy[1] == "heavy startup observation interval",
          "heavy pacing was not applied")
    stale = policy.admission_decision({"size": "light", "workers": 1},
        target_cores=8, projected_cores=0, light_ready=True, pressure="normal",
        sample_fresh=False, now=110, last_heavy_grant=None, heavy_wait_seconds=0,
        active_heavy_cores=0)
    check(not stale[0], "stale CPU sample admitted work")
    pressure = policy.admission_decision({"size": "light", "workers": 1},
        target_cores=8, projected_cores=0, light_ready=True, pressure="pressure",
        sample_fresh=True, now=110, last_heavy_grant=None, heavy_wait_seconds=0,
        active_heavy_cores=0)
    check(not pressure[0], "memory pressure admitted work")
    drain = policy.admission_decision({"size": "heavy", "workers": 1},
        target_cores=8, projected_cores=6, light_ready=False, pressure="normal",
        sample_fresh=True, now=250, last_heavy_grant=None, heavy_wait_seconds=120,
        active_heavy_cores=4)
    check(not drain[0] and drain[3], "aged heavy request did not request a feasible managed-heavy drain")
    smaller_drain = policy.admission_decision({"size": "heavy", "workers": 3},
        target_cores=8, projected_cores=6, light_ready=False, pressure="normal",
        sample_fresh=True, now=250, last_heavy_grant=None, heavy_wait_seconds=120,
        active_heavy_cores=4)
    check(not smaller_drain[0] and smaller_drain[3],
          "aged heavy drain stopped when managed heavy capacity fell below its estimate")
    light_only = policy.admission_decision({"size": "heavy", "workers": 3},
        target_cores=8, projected_cores=5, light_ready=False, pressure="normal",
        sample_fresh=True, now=250, last_heavy_grant=None, heavy_wait_seconds=120,
        active_heavy_cores=0)
    check(not light_only[0] and not light_only[3],
          "light-only or unmanaged load requested a heavy drain")
    active_light_drain = policy.admission_decision({"size": "heavy", "workers": 3},
        target_cores=8, projected_cores=4, light_ready=True, pressure="normal",
        sample_fresh=True, now=250, last_heavy_grant=None, heavy_wait_seconds=120,
        active_heavy_cores=0, active_managed_cores=1)
    check(not active_light_drain[0] and active_light_drain[3],
          "aged heavy work did not protect its turn while one managed light command could finish")
    unmanaged = policy.admission_decision({"size": "heavy", "workers": 1},
        target_cores=8, projected_cores=8, light_ready=False, pressure="normal",
        sample_fresh=True, now=250, last_heavy_grant=None, heavy_wait_seconds=120,
        active_heavy_cores=2)
    check(not unmanaged[0] and not unmanaged[3], "unmanaged load caused an indefinite managed drain")
    aged_escape = policy.admission_decision({"size": "heavy", "workers": 3},
        target_cores=9.5, projected_cores=0.6, light_ready=False, pressure="normal",
        sample_fresh=True, now=700, last_heavy_grant=None, heavy_wait_seconds=130,
        active_heavy_cores=0)
    check(aged_escape[0] and aged_escape[1] == "aged heavy escape with meaningful host headroom",
          "aged oversized heavy work remained permanently ineligible with no managed work to drain")
    reflected_active_escape = policy.admission_decision({"size": "heavy", "workers": 3},
        target_cores=9.5, projected_cores=4.0, light_ready=False, pressure="normal",
        sample_fresh=True, now=700, last_heavy_grant=None, heavy_wait_seconds=130,
        active_heavy_cores=4, active_managed_cores=4)
    check(reflected_active_escape[0] and
          reflected_active_escape[1] == "aged heavy escape with meaningful host headroom",
          "an active but reflected low-CPU heavy command vetoed the aged observed-headroom escape")
    active_escape = policy.admission_decision({"size": "heavy", "workers": 3},
        target_cores=9.5, projected_cores=0.6, light_ready=False, pressure="normal",
        sample_fresh=True, now=700, last_heavy_grant=None, heavy_wait_seconds=130,
        active_heavy_cores=12, active_managed_cores=12, active_aged_escape_count=1)
    check(active_escape[0] and
          active_escape[1] == "aged heavy escape with meaningful host headroom",
          "one active aged escape prevented a second escape despite all admission guards passing")
    second_escape_startup = policy.admission_decision({"size": "heavy", "workers": 3},
        target_cores=9.5, projected_cores=0.6, light_ready=False, pressure="normal",
        sample_fresh=True, now=700, last_heavy_grant=698, heavy_wait_seconds=130,
        active_heavy_cores=12, active_managed_cores=12, active_aged_escape_count=1)
    check(not second_escape_startup[0] and
          second_escape_startup[1] == "heavy startup observation interval",
          "the second escape bypassed the existing heavy startup guard")
    cap_aged_escape = policy.admission_decision({"size": "heavy", "workers": 3},
        target_cores=9.5, projected_cores=0.6, light_ready=False, pressure="normal",
        sample_fresh=True, now=700, last_heavy_grant=None, heavy_wait_seconds=130,
        active_heavy_cores=20, active_managed_cores=20,
        active_aged_escape_count=policy.MAX_ACTIVE_AGED_ESCAPES)
    check(not cap_aged_escape[0] and cap_aged_escape[1] == "aged escape limit reached" and
          not cap_aged_escape[3],
          "the oversized aged admission passed the two-escape cap or requested a drain")
    cap_without_headroom = policy.admission_decision({"size": "heavy", "workers": 3},
        target_cores=9.5, projected_cores=5.0, light_ready=False, pressure="normal",
        sample_fresh=True, now=700, last_heavy_grant=None, heavy_wait_seconds=130,
        active_heavy_cores=20, active_managed_cores=20, active_aged_escape_count=2)
    check(not cap_without_headroom[0] and cap_without_headroom[1] == "aged escape limit reached" and
          not cap_without_headroom[3],
          "an active escape count fell through to managed drain when observed headroom was low")
    fitting_at_cap = policy.admission_decision({"size": "heavy", "workers": 1},
        target_cores=9.5, projected_cores=1.0, light_ready=False, pressure="normal",
        sample_fresh=True, now=700, last_heavy_grant=None, heavy_wait_seconds=0,
        active_heavy_cores=8, active_managed_cores=8, active_aged_escape_count=2)
    light_at_cap = policy.admission_decision({"size": "light", "workers": 1},
        target_cores=9.5, projected_cores=1.0, light_ready=True, pressure="normal",
        sample_fresh=True, now=700, last_heavy_grant=699, heavy_wait_seconds=0,
        active_heavy_cores=8, active_managed_cores=8, active_aged_escape_count=2)
    check(fitting_at_cap[0] and fitting_at_cap[1] == "heavy work fits observed host headroom" and
          light_at_cap[0] and light_at_cap[1] == "light allowance admitted",
          "the escape cap blocked ordinary fitting heavy or light work")
    saturated_escape = policy.admission_decision({"size": "heavy", "workers": 3},
        target_cores=9.5, projected_cores=5.0, light_ready=False, pressure="normal",
        sample_fresh=True, now=700, last_heavy_grant=None, heavy_wait_seconds=130,
        active_heavy_cores=0)
    check(not saturated_escape[0], "aged heavy escape ignored unmanaged load without meaningful headroom")
    saturated_active_escape = policy.admission_decision({"size": "heavy", "workers": 3},
        target_cores=9.5, projected_cores=5.0, light_ready=False, pressure="normal",
        sample_fresh=True, now=700, last_heavy_grant=None, heavy_wait_seconds=130,
        active_heavy_cores=4, active_managed_cores=4)
    check(not saturated_active_escape[0] and saturated_active_escape[3],
          "high observed load bypassed the aged escape and protected drain guards")
    saturated_second_escape = policy.admission_decision({"size": "heavy", "workers": 3},
        target_cores=9.5, projected_cores=5.0, light_ready=False, pressure="normal",
        sample_fresh=True, now=700, last_heavy_grant=None, heavy_wait_seconds=130,
        active_heavy_cores=4, active_managed_cores=4, active_aged_escape_count=1)
    check(not saturated_second_escape[0] and not saturated_second_escape[3] and
          saturated_second_escape[1] == "host target leaves insufficient heavy capacity",
          "a blocked second escape started draining or assigned a causal job ID instead of host capacity")
    stale_second_escape = policy.admission_decision({"size": "heavy", "workers": 3},
        target_cores=9.5, projected_cores=0.6, light_ready=False, pressure="normal",
        sample_fresh=False, now=700, last_heavy_grant=None, heavy_wait_seconds=130,
        active_heavy_cores=4, active_managed_cores=4, active_aged_escape_count=1)
    check(not stale_second_escape[0] and stale_second_escape[1] == "host sample stale or unavailable" and
          not stale_second_escape[3],
          "a second aged escape ignored the fresh-sample guard")
    pressured_second_escape = policy.admission_decision({"size": "heavy", "workers": 3},
        target_cores=9.5, projected_cores=0.6, light_ready=False, pressure="pressure",
        sample_fresh=True, now=700, last_heavy_grant=None, heavy_wait_seconds=130,
        active_heavy_cores=4, active_managed_cores=4, active_aged_escape_count=1)
    check(not pressured_second_escape[0] and pressured_second_escape[1] == "memory severity unknown" and
          not pressured_second_escape[3],
          "a second aged escape ignored the memory-pressure guard")


def test_macos_memory_severity():
    class FakeSystemLibrary:
        def __init__(self, flag=None, result=0, size=None):
            self.flag = flag
            self.result = result
            self.size = ctypes.sizeof(ctypes.c_int) if size is None else size

        def sysctlbyname(self, _name, value_pointer, size_pointer, _new_value, _new_size):
            if self.result == 0:
                ctypes.cast(value_pointer, ctypes.POINTER(ctypes.c_int)).contents.value = self.flag
                ctypes.cast(size_pointer, ctypes.POINTER(ctypes.c_size_t)).contents.value = self.size
            return self.result

    for flag, expected in ((1, "normal"), (2, "warning"), (4, "critical")):
        with patch.object(host.sys, "platform", "darwin"), \
                patch.object(host.ctypes, "CDLL", return_value=FakeSystemLibrary(flag)):
            check(host.memory_pressure() == expected,
                  f"macOS memory flag {flag} did not map to {expected}")
    for flag in (0, 3, 8, -1, "2", None, True, [], {}):
        check(host._macos_memory_pressure_severity(flag) == "unknown",
              f"unrecognized macOS memory flag {flag!r} was treated as known")
    with patch.object(host.sys, "platform", "linux"):
        check(host.memory_pressure() == "unknown",
              "unsupported platforms inferred normal memory pressure")
    with patch.object(host.sys, "platform", "darwin"), \
            patch.object(host.ctypes, "CDLL", side_effect=OSError("fixture read failure")):
        check(host.memory_pressure() == "unknown",
              "a failed memory pressure read inferred normal pressure")
    with patch.object(host.sys, "platform", "darwin"), \
            patch.object(host.ctypes, "CDLL", return_value=FakeSystemLibrary(result=1)):
        check(host.memory_pressure() == "unknown",
              "a rejected sysctl read inferred normal pressure")
    with patch.object(host.sys, "platform", "darwin"), \
            patch.object(host.ctypes, "CDLL", return_value=FakeSystemLibrary(2, size=8)):
        check(host.memory_pressure() == "unknown",
              "a malformed sysctl result was accepted as a warning sample")


def test_memory_policy_fixtures():
    def decide(size, severity, *, projected=0, target=8, reserved_counts=None,
               sample_fresh=True, heavy_wait=0, workers=1, warning_limit=1):
        return policy.admission_decision({"size": size, "workers": workers},
            target_cores=target, projected_cores=projected,
            light_ready=size == "light", pressure=severity, sample_fresh=sample_fresh,
            now=110, last_heavy_grant=None, heavy_wait_seconds=heavy_wait,
            active_heavy_cores=0, reserved_claim_counts=reserved_counts,
            warning_heavy_limit=warning_limit)

    warning_light = decide("light", "warning")
    warning_slot = decide("light", "warning", reserved_counts={"light": 1})
    warning_heavy = decide("heavy", "warning")
    warning_heavy_slot = decide("heavy", "warning", reserved_counts={"heavy": 1},
                                 heavy_wait=130, workers=3)
    warning_light_with_heavy = decide("light", "warning", reserved_counts={"heavy": 1})
    warning_heavy_with_light = decide("heavy", "warning", reserved_counts={"light": 1})
    warning_heavy_stale = decide("heavy", "warning", sample_fresh=False)
    warning_zero = decide("heavy", "warning", warning_limit=0)
    warning_two_first = decide("heavy", "warning", reserved_counts={"heavy": 1},
                               warning_limit=2)
    warning_two_full = decide("heavy", "warning", reserved_counts={"heavy": 2},
                              warning_limit=2)
    critical_light = decide("light", "critical")
    unknown_heavy = decide("heavy", "unknown")
    legacy_pressure = decide("light", "pressure")
    missing_pressure = decide("light", None)
    cpu_limited_light = decide("light", "warning", projected=7, target=7.6)
    cpu_limited_heavy = decide("heavy", "warning", projected=5, target=6)
    normal_after_warning = decide("heavy", "normal", reserved_counts={"heavy": 1})
    check(warning_light[0] and warning_light[1] == "light allowance admitted",
          "warning pressure did not permit one fitting light request")
    check(not warning_slot[0] and warning_slot[1] == "memory warning light reservation limit reached",
          "warning pressure admitted a second managed light reservation")
    check(warning_heavy[0] and warning_heavy[1] == "heavy work fits observed host headroom",
          "warning pressure blocked the first fitting heavy reservation")
    check(not warning_heavy_slot[0] and
          warning_heavy_slot[1] == "memory warning heavy reservation limit reached",
          "an aged escape bypassed the warning heavy reservation limit")
    check(warning_light_with_heavy[0] and warning_heavy_with_light[0],
          "warning pressure did not allow one reservation of each class")
    check(not warning_zero[0] and warning_zero[1] == "memory warning heavy reservation limit reached" and
          warning_two_first[0] and not warning_two_full[0] and
          warning_two_full[1] == "memory warning heavy reservation limit reached",
          "warning heavy limits 0 or 2 did not apply to the reserved claim count")
    check(not warning_heavy_stale[0] and
          warning_heavy_stale[1] == "host sample stale or unavailable",
          "warning heavy admission bypassed the fresh-sample guard")
    check(not critical_light[0] and critical_light[1] == "critical memory pressure" and
          not unknown_heavy[0] and unknown_heavy[1] == "memory severity unknown",
          "critical or unknown memory severity admitted work")
    check(not legacy_pressure[0] and legacy_pressure[1] == "memory severity unknown" and
          not missing_pressure[0] and missing_pressure[1] == "memory severity unknown",
          "legacy or missing pressure data was inferred to be normal")
    check(not cpu_limited_light[0] and cpu_limited_light[1] == "host target has no room for light work",
          "warning pressure bypassed the ordinary CPU headroom guard")
    check(not cpu_limited_heavy[0] and
          cpu_limited_heavy[1] == "host target leaves insufficient heavy capacity",
          "warning pressure bypassed the heavy CPU headroom guard")
    check(normal_after_warning[0] and
          normal_after_warning[1] == "heavy work fits observed host headroom",
          "normal pressure did not restore ordinary heavy admission")


def test_warning_memory_scheduler_and_diagnostics(temp):
    owner = {"harness": "codex", "session": uuid_text(), "surface": uuid_text()}
    state = temp / "warning-memory-state"
    run_cli(state, "init")
    aged_path, second_heavy_path, first_light_path, second_light_path = [temp / name for name in
        ("warning-aged-heavy", "warning-second-heavy", "warning-first-light", "warning-second-light")]
    for path in (aged_path, second_heavy_path, first_light_path, second_light_path):
        path.mkdir()
    heavy = submit_and_attach(state, owner, "warning-aged-heavy", aged_path, "heavy")
    second_heavy = submit_and_attach(state, owner, "warning-second-heavy", second_heavy_path, "heavy")
    first_light = submit_and_attach(state, owner, "warning-first-light", first_light_path, "light")
    second_light = submit_and_attach(state, owner, "warning-second-light", second_light_path, "light")
    with contextlib.closing(warp_drive.connect(state)) as db:
        with warp_drive.immediate_transaction(db):
            db.execute("UPDATE reservations SET credit_seconds=180,credit_started_at=NULL WHERE id=?",
                       (heavy,))
            warp_drive.set_setting(db, "protected_turn_request_id", heavy)

    warning_pass = run_fixture_pass(state, 0.02, memory_severity="warning")
    check(warning_pass["granted"] == heavy and
          warning_pass["protected_target_id"] is None,
          "warning pressure did not grant its first heavy reservation or kept aged protection")
    with contextlib.closing(warp_drive.connect(state)) as db:
        heavy_row = warp_drive.current_request(db, heavy)
        first_light_row = warp_drive.current_request(db, first_light)
        sample = db.execute("SELECT memory_pressure,availability_json FROM host_samples ORDER BY id DESC LIMIT 1").fetchone()
        grant = db.execute("SELECT data_json FROM events WHERE reservation_id=? AND kind='granted'",
                           (heavy,)).fetchone()
        check(heavy_row["state"] == "reserved" and heavy_row["started_at"] is None and
              heavy_row["lease_active"] == 1 and first_light_row["state"] == "waiting" and
              warp_drive.get_setting(db, "protected_turn_request_id") is None,
              "warning admission changed the unstarted heavy claim or retained aged protection")
        check(json.loads(grant["data_json"])["memory_pressure"] == "warning" and
              json.loads(sample["availability_json"])["memory_pressure"] is True and
              sample["memory_pressure"] == "warning",
              "the warning severity was lost from grant telemetry or the stored host sample")

    light_pass = run_fixture_pass(state, 0.02, memory_severity="warning")
    check(light_pass["granted"] == first_light,
          "warning pressure did not allow one light reservation alongside heavy work")
    blocked_second_pass = run_fixture_pass(state, 0.02, memory_severity="warning")
    check(blocked_second_pass["granted"] is None,
          "warning pressure admitted a second heavy or light reservation")
    status, inspect = read_only_status_and_inspect(state, second_light)
    doctor = parse_json(run_cli(state, "doctor"))
    second_candidate = next(item for item in status["admission"]["candidates"]
                            if item["request_id"] == second_light)
    heavy_candidate = next(item for item in status["admission"]["candidates"]
                           if item["request_id"] == second_heavy)
    inspect_candidate = next(item for item in inspect["admission"]["candidates"]
                             if item["request_id"] == second_light)
    doctor_candidate = next(item for item in doctor["admission"]["candidates"]
                            if item["request_id"] == second_light)
    check(status["admission"]["memory_pressure"] == "warning" and
          second_candidate["policy_reason"] == "memory warning light reservation limit reached" and
          heavy_candidate["policy_reason"] == "memory warning heavy reservation limit reached" and
          second_candidate["diagnostic_blocker"] == {
              "kind": "memory_pressure", "severity": "warning", "request_ids": []} and
          heavy_candidate["diagnostic_blocker"] == {
              "kind": "memory_pressure", "severity": "warning", "request_ids": []} and
          inspect_candidate["policy_reason"] == second_candidate["policy_reason"] and
          doctor_candidate["policy_reason"] == second_candidate["policy_reason"] and
          doctor["admission"]["memory_pressure"] == "warning" and
          status["admission"]["warning_heavy_limit"] == 1 and
          status["admission"]["host_constraints"]["reserved_claims_by_size"] == {
              "heavy": 1, "light": 1} and
          status["admission"]["host_constraints"]["active_managed_heavy_reservations"] == 1 and
          status["admission"]["host_constraints"]["active_managed_light_reservations"] == 1 and
          status["admission"]["host_constraints"]["active_managed_contributors"][0]["started_at"] is None,
          "status, inspect, or doctor disagreed with the warning admission rule")

    with contextlib.closing(warp_drive.connect(state)) as db:
        with warp_drive.immediate_transaction(db):
            db.execute("UPDATE host_samples SET memory_pressure='pressure' WHERE id=(SELECT max(id) FROM host_samples)")
            old_pressure = warp_drive.admission_diagnostics(db)
            old_candidate = next(item for item in old_pressure["candidates"]
                                 if item["request_id"] == second_heavy)
            check(old_pressure["memory_pressure"] == "unknown" and
                  old_candidate["policy_reason"] == "memory severity unknown" and
                  old_candidate["diagnostic_blocker"]["severity"] == "unknown",
                  "a legacy generic pressure row was treated as a severity-aware sample")
            result = warp_drive.scheduler_pass(db, sample={"memory_pressure": "normal"})
            check(result["granted"] is None,
                  "the scheduler treated a legacy generic pressure row as normal")

    run_cli(state, "cancel", second_light)
    with contextlib.closing(warp_drive.connect(state)) as db:
        with warp_drive.immediate_transaction(db):
            db.execute("UPDATE reservations SET state='finished',outcome='succeeded',lease_active=0,ended_at=? WHERE id IN (?,?)",
                       (time.time(), heavy, first_light))
            warp_drive.set_setting(db, "last_heavy_grant", time.time() - 10)
    normal_pass = run_fixture_pass(state, 0.02, memory_severity="normal")
    check(normal_pass["granted"] == second_heavy,
          "normal pressure did not restore ordinary heavy admission")

    transition_state = temp / "warning-memory-transition-state"
    run_cli(transition_state, "init")
    transition_paths = [temp / f"warning-transition-{index}" for index in range(3)]
    for path in transition_paths:
        path.mkdir()
    existing_lights = [submit_and_attach(transition_state, owner,
        f"warning-transition-{index}", path, "light")
        for index, path in enumerate(transition_paths[:2])]
    next_light = submit_and_attach(transition_state, owner, "warning-transition-next",
                                   transition_paths[2], "light")
    with contextlib.closing(warp_drive.connect(transition_state)) as db:
        with warp_drive.immediate_transaction(db):
            active_at = time.time() - 20
            for request_id in existing_lights:
                db.execute("UPDATE reservations SET state='reserved',lease_active=1,granted_at=?,started_at=?,reservation_claim=? WHERE id=?",
                           (active_at, active_at, f"transition-{request_id}", request_id))
    transition_pass = run_fixture_pass(transition_state, 0.02, memory_severity="warning")
    with contextlib.closing(warp_drive.connect(transition_state)) as db:
        still_active = [warp_drive.current_request(db, request_id) for request_id in existing_lights]
        waiting_light = warp_drive.current_request(db, next_light)
    check(transition_pass["granted"] is None and
          all(row["state"] == "reserved" and row["lease_active"] == 1 and
              row["started_at"] == active_at for row in still_active) and
          waiting_light["state"] == "waiting",
          "warning pressure preempted existing light work or admitted another light")

    cpu_state = temp / "warning-memory-cpu-state"
    run_cli(cpu_state, "init")
    cpu_path = temp / "warning-memory-cpu-light"
    cpu_path.mkdir()
    cpu_light = submit_and_attach(cpu_state, owner, "warning-memory-cpu-light", cpu_path, "light")
    cpu_pass = run_fixture_pass(cpu_state, 0.90, memory_severity="warning")
    cpu_status = parse_json(run_cli(cpu_state, "status"))
    cpu_candidate = next(item for item in cpu_status["admission"]["candidates"]
                         if item["request_id"] == cpu_light)
    check(cpu_pass["granted"] is None and
          cpu_candidate["policy_reason"] == "host target has no room for light work" and
          cpu_candidate["diagnostic_blocker"] == {"kind": "host_capacity", "request_ids": []} and
          cpu_status["admission"]["memory_pressure"] == "warning",
          "warning pressure bypassed the CPU guard or diagnostics reported a memory blocker")

    for severity in ("critical", "unknown", None):
        blocked_state = temp / f"memory-block-{severity}"
        run_cli(blocked_state, "init")
        light_path, heavy_path = temp / f"memory-block-{severity}-light", temp / f"memory-block-{severity}-heavy"
        light_path.mkdir()
        heavy_path.mkdir()
        light_id = submit_and_attach(blocked_state, owner, f"memory-block-{severity}-light",
                                     light_path, "light")
        heavy_id = submit_and_attach(blocked_state, owner, f"memory-block-{severity}-heavy",
                                     heavy_path, "heavy")
        blocked_pass = run_fixture_pass(blocked_state, 0.02, memory_severity=severity)
        blocked_status = parse_json(run_cli(blocked_state, "status"))
        check(blocked_pass["granted"] is None and
              blocked_status["admission"]["memory_pressure"] == policy.memory_severity(severity) and
              all(item["diagnostic_blocker"] == {
                  "kind": "memory_pressure", "severity": policy.memory_severity(severity),
                  "request_ids": []} for item in blocked_status["admission"]["candidates"]
                  if item["request_id"] in (light_id, heavy_id)),
              f"{severity!r} memory pressure did not block every new reservation")


def test_warning_heavy_limit_configuration(temp):
    owner = {"harness": "codex", "session": uuid_text(), "surface": uuid_text()}
    state = temp / "warning-heavy-limit-state"
    initialized = parse_json(run_cli(state, "init"))
    operator = initialized["operator"]
    config = parse_json(run_cli(state, "config", "show"))
    check(config["warning_heavy_limit"] == 1,
          "new state did not default the warning heavy limit to one")
    unauthorized = run_cli(state, "config", "warning-heavy-limit", "2",
                           "--actor", "not-authorized", ok=False)
    check(unauthorized.returncode != 0 and
          parse_json(run_cli(state, "config", "show"))["warning_heavy_limit"] == 1,
          "an unauthorized actor changed the warning heavy limit")
    run_cli(state, "config", "delegate", "add", "warp-test-delegate", "--actor", operator)
    for limit in (0, 1, 2):
        run_cli(state, "config", "warning-heavy-limit", str(limit),
                "--actor", "warp-test-delegate")
        check(parse_json(run_cli(state, "config", "show"))["warning_heavy_limit"] == limit,
              f"authorized delegate could not set warning heavy limit {limit}")
    negative = run_cli(state, "config", "warning-heavy-limit", "-1",
                       "--actor", operator, ok=False)
    noninteger = run_cli(state, "config", "warning-heavy-limit", "two",
                         "--actor", operator, ok=False)
    check(negative.returncode != 0 and noninteger.returncode != 0 and
          parse_json(run_cli(state, "config", "show"))["warning_heavy_limit"] == 2,
          "invalid warning heavy limits changed the configured value")
    run_cli(state, "config", "warning-heavy-limit", "1", "--actor", operator)

    first_path, second_path = temp / "warning-limit-first", temp / "warning-limit-second"
    first_path.mkdir()
    second_path.mkdir()
    first = submit_and_attach(state, owner, "warning-limit-first", first_path, "heavy")
    second = submit_and_attach(state, owner, "warning-limit-second", second_path, "heavy")
    first_pass = run_fixture_pass(state, 0.02, memory_severity="warning")
    check(first_pass["granted"] == first,
          "configured warning heavy limit one did not allow its first reservation")
    run_cli(state, "config", "warning-heavy-limit", "0", "--actor", "warp-test-delegate")
    blocked_with_claim = run_fixture_pass(state, 0.02, memory_severity="warning")
    with contextlib.closing(warp_drive.connect(state)) as db:
        first_claim = warp_drive.current_request(db, first)
    check(blocked_with_claim["granted"] is None and
          first_claim["state"] == "reserved" and first_claim["lease_active"] == 1,
          "lowering the warning limit preempted a reserved heavy claim")
    with contextlib.closing(warp_drive.connect(state)) as db:
        with warp_drive.immediate_transaction(db):
            db.execute("UPDATE reservations SET state='finished',outcome='succeeded',lease_active=0,ended_at=? WHERE id=?",
                       (time.time(), first))
    zero_pass = run_fixture_pass(state, 0.02, memory_severity="warning")
    status, inspect = read_only_status_and_inspect(state, second)
    doctor = parse_json(run_cli(state, "doctor"))
    candidate = next(item for item in status["admission"]["candidates"]
                     if item["request_id"] == second)
    inspect_candidate = next(item for item in inspect["admission"]["candidates"]
                             if item["request_id"] == second)
    doctor_candidate = next(item for item in doctor["admission"]["candidates"]
                            if item["request_id"] == second)
    check(zero_pass["granted"] is None and
          status["admission"]["warning_heavy_limit"] == 0 and
          status["admission"]["host_constraints"]["reserved_claims_by_size"] == {
              "heavy": 0, "light": 0} and
          candidate["policy_reason"] == "memory warning heavy reservation limit reached" and
          inspect_candidate["policy_reason"] == candidate["policy_reason"] and
          doctor_candidate["policy_reason"] == candidate["policy_reason"] and
          doctor["admission"]["warning_heavy_limit"] == 0,
          "limit zero did not block heavy work consistently in scheduler, status, inspect, and doctor")
    run_cli(state, "config", "warning-heavy-limit", "1", "--actor", operator)
    with contextlib.closing(warp_drive.connect(state)) as db:
        with warp_drive.immediate_transaction(db):
            warp_drive.set_setting(db, "last_heavy_grant", time.time() - 10)
    restored = run_fixture_pass(state, 0.02, memory_severity="warning")
    check(restored["granted"] == second,
          "raising the warning heavy limit did not take effect on the next scheduler pass")


def test_warning_heavy_limit_two_and_reduction(temp):
    owner = {"harness": "codex", "session": uuid_text(), "surface": uuid_text()}
    state = temp / "warning-heavy-limit-two-state"
    operator = parse_json(run_cli(state, "init"))["operator"]
    run_cli(state, "config", "warning-heavy-limit", "2", "--actor", operator)
    paths = [temp / f"warning-limit-two-{index}" for index in range(3)]
    for path in paths:
        path.mkdir()
    requests = [submit_and_attach(state, owner, f"warning-limit-two-{index}", path, "heavy")
                for index, path in enumerate(paths)]
    first = run_fixture_pass(state, 0.02, memory_severity="warning")
    check(first["granted"] == requests[0],
          "warning heavy limit two did not grant its first reservation")
    with contextlib.closing(warp_drive.connect(state)) as db:
        with warp_drive.immediate_transaction(db):
            old_at = time.time() - 20
            db.execute("UPDATE reservations SET granted_at=?,started_at=? WHERE id=?",
                       (old_at, old_at, requests[0]))
            warp_drive.set_setting(db, "last_heavy_grant", time.time() - 10)
    second = run_fixture_pass(state, 0.02, memory_severity="warning")
    check(second["granted"] == requests[1],
          "warning heavy limit two did not grant a second reservation")
    run_cli(state, "config", "warning-heavy-limit", "1", "--actor", operator)
    lowered = run_fixture_pass(state, 0.02, memory_severity="warning")
    with contextlib.closing(warp_drive.connect(state)) as db:
        existing = [warp_drive.current_request(db, request_id) for request_id in requests[:2]]
        third = warp_drive.current_request(db, requests[2])
        diagnostics = warp_drive.admission_diagnostics(db)
        candidate = next(item for item in diagnostics["candidates"]
                         if item["request_id"] == requests[2])
    check(lowered["granted"] is None and
          all(row["state"] == "reserved" and row["lease_active"] == 1 for row in existing) and
          third["state"] == "waiting" and diagnostics["warning_heavy_limit"] == 1 and
          diagnostics["host_constraints"]["reserved_claims_by_size"]["heavy"] == 2 and
          candidate["policy_reason"] == "memory warning heavy reservation limit reached",
          "lowering the limit below two existing claims preempted work or admitted a third claim")
    with contextlib.closing(warp_drive.connect(state)) as db:
        with warp_drive.immediate_transaction(db):
            db.execute("UPDATE reservations SET state='finished',outcome='succeeded',lease_active=0,ended_at=? WHERE id=?",
                       (time.time(), requests[0]))
    one_remains = run_fixture_pass(state, 0.02, memory_severity="warning")
    check(one_remains["granted"] is None,
          "a reduced limit admitted work while one heavy claim remained reserved")
    with contextlib.closing(warp_drive.connect(state)) as db:
        with warp_drive.immediate_transaction(db):
            db.execute("UPDATE reservations SET state='finished',outcome='succeeded',lease_active=0,ended_at=? WHERE id=?",
                       (time.time(), requests[1]))
            warp_drive.set_setting(db, "last_heavy_grant", time.time() - 10)
    no_claims = run_fixture_pass(state, 0.02, memory_severity="warning")
    check(no_claims["granted"] == requests[2],
          "the reduced limit did not admit heavy work after all existing claims finished")


def test_warning_reserved_claims_and_inherited_multiples(temp):
    owner = {"harness": "codex", "session": uuid_text(), "surface": uuid_text()}
    uncertain_state = temp / "warning-uncertain-claim-state"
    run_cli(uncertain_state, "init")
    uncertain_path, waiting_path = temp / "warning-uncertain", temp / "warning-uncertain-waiting"
    uncertain_path.mkdir()
    waiting_path.mkdir()
    uncertain = submit_and_attach(uncertain_state, owner, "warning-uncertain", uncertain_path, "heavy")
    waiting = submit_and_attach(uncertain_state, owner, "warning-uncertain-waiting", waiting_path, "heavy")
    with contextlib.closing(warp_drive.connect(uncertain_state)) as db:
        with warp_drive.immediate_transaction(db):
            db.execute("UPDATE reservations SET state='reserved',reservation_claim='uncertain',"
                       "granted_at=?,started_at=NULL,lease_active=0 WHERE id=?",
                       (time.time(), uncertain))
    uncertain_pass = run_fixture_pass(uncertain_state, 0.02, memory_severity="warning")
    with contextlib.closing(warp_drive.connect(uncertain_state)) as db:
        status = warp_drive.status_data(db)
        candidate = next(item for item in status["admission"]["candidates"]
                         if item["request_id"] == waiting)
    check(uncertain_pass["granted"] is None and
          status["admission"]["host_constraints"]["reserved_claims_by_size"]["heavy"] == 1 and
          candidate["policy_reason"] == "memory warning heavy reservation limit reached",
          "an unstarted inactive-lease claim did not block a second warning heavy reservation")

    inherited_state = temp / "warning-inherited-heavy-state"
    run_cli(inherited_state, "init")
    paths = [temp / f"warning-inherited-heavy-{index}" for index in range(3)]
    for path in paths:
        path.mkdir()
    inherited = [submit_and_attach(inherited_state, owner, f"warning-inherited-heavy-{index}",
                                  path, "heavy") for index, path in enumerate(paths)]
    with contextlib.closing(warp_drive.connect(inherited_state)) as db:
        with warp_drive.immediate_transaction(db):
            active_at = time.time() - 20
            for request_id in inherited[:2]:
                db.execute("UPDATE reservations SET state='reserved',lease_active=1,granted_at=?,"
                           "started_at=?,reservation_claim=? WHERE id=?",
                           (active_at, active_at, f"inherited-{request_id}", request_id))
    inherited_pass = run_fixture_pass(inherited_state, 0.02, memory_severity="warning")
    with contextlib.closing(warp_drive.connect(inherited_state)) as db:
        existing = [warp_drive.current_request(db, request_id) for request_id in inherited[:2]]
    check(inherited_pass["granted"] is None and
          all(row["state"] == "reserved" and row["lease_active"] == 1 and
              row["started_at"] == active_at for row in existing),
          "warning pressure preempted inherited heavy claims or admitted another claim")
    for request_id in inherited[:2]:
        with contextlib.closing(warp_drive.connect(inherited_state)) as db:
            with warp_drive.immediate_transaction(db):
                db.execute("UPDATE reservations SET state='finished',outcome='succeeded',"
                           "lease_active=0,ended_at=? WHERE id=?", (time.time(), request_id))
        result = run_fixture_pass(inherited_state, 0.02, memory_severity="warning")
        if request_id == inherited[0]:
            check(result["granted"] is None,
                  "warning pressure admitted a replacement while one inherited heavy claim remained")
        else:
            check(result["granted"] == inherited[2],
                  "warning pressure did not resume heavy admission after all inherited claims finished")


def test_scheduler_refreshes_policy_version(temp):
    state = temp / "policy-version-upgrade-state"
    run_cli(state, "init")
    owner = {"harness": "codex", "session": uuid_text(), "surface": uuid_text()}
    worktree = temp / "policy-version-worktree"
    worktree.mkdir()
    request_id = submit_and_attach(state, owner, "policy-version-upgrade", worktree, "light")
    with contextlib.closing(warp_drive.connect(state)) as db:
        with warp_drive.immediate_transaction(db):
            warp_drive.set_setting(db, "policy_version", "warp-drive-admission-v1")
            warp_drive.event(db, "historical_grant", request_id,
                             policy_version="warp-drive-admission-v1")
        check(warp_drive.status_data(db)["policy_version"] == "warp-drive-admission-v1",
              "generic status read rewrote the persisted policy label before a scheduler pass")
    result = run_fixture_pass(state, 0.05)
    check(result["granted"] == request_id,
          "upgraded policy fixture did not admit its harmless light request")
    with contextlib.closing(warp_drive.connect(state)) as db:
        check(warp_drive.status_data(db)["policy_version"] == policy.POLICY_VERSION,
              "scheduler pass did not refresh the current policy label")
        events = [(row["kind"], json.loads(row["data_json"])) for row in db.execute(
            "SELECT kind,data_json FROM events WHERE reservation_id=? ORDER BY id", (request_id,))]
    historical = next(data for kind, data in events if kind == "historical_grant")
    latest_grant = next(data for kind, data in reversed(events) if kind == "granted")
    check(historical["policy_version"] == "warp-drive-admission-v1" and
          latest_grant["policy_version"] == policy.POLICY_VERSION,
          "policy label refresh rewrote history or emitted the wrong current event version")


def test_cpu_profile_report(temp):
    state = temp / "cpu-profile-report"
    missing = temp / "missing-cpu-profile-report"
    command = ("config", "cpu-profile", "suggest")
    result = run_cli(missing, *command, ok=False)
    check("No Warp Drive ledger" in result.stderr and not missing.exists(),
          "report initialized missing state")
    run_cli(state, "init")
    check(parse_json(run_cli(state, *command))["groups"] == [], "empty report has groups")

    owner = {"harness": "codex", "session": uuid_text(), "surface": uuid_text()}
    with contextlib.closing(warp_drive.connect(state)) as db, db:
        warp_drive.set_setting(db, "policy_version", policy.POLICY_VERSION)
        warp_drive.set_setting(db, "cpu_profiles", {"fixture": {"2": {"cores": 6, "basis": "fixture"}}})
    spec = ["--size", "heavy", "--family", "e2e", "--workers", "2", "--expected-runtime", "120",
            "--worktree", str(state)]
    cases = [(i, 120, "fixture", "succeeded", 60) for i in range(1, 11)]
    cases.extend([(1, 120, None, "succeeded", 60), (None, 120, "fixture", "succeeded", 60),
                  (1, 59, "fixture", "succeeded", 60), (1, None, "fixture", "succeeded", 60),
                  (1, 120, "fixture", "failed", 60), (1, 120, "fixture", "succeeded", 8 * 86400)])
    at = time.time()
    for i, (cores, duration, profile, outcome, age) in enumerate(cases):
        profile_args = ["--cpu-profile", profile] if profile else []
        submission = run_cli(state, "submit", "--key", f"report-{i}", *owner_args(owner), *spec,
                             *profile_args, "--", "/bin/true")
        request_id = parse_json(submission)["request_id"]
        with contextlib.closing(warp_drive.connect(state)) as db, db:
            db.execute("UPDATE reservations SET state='finished',outcome=?,ended_at=? WHERE id=?",
                       (outcome, at - age, request_id))
            if profile:
                warp_drive.event(db, "granted", request_id, estimated_cores=6)
            warp_drive.event(db, "finished", request_id, duration_seconds=duration,
                             child_cpu_seconds=cores * duration if cores and duration else None,
                             peak_memory_bytes=i + 1)

    def snapshot():
        with contextlib.closing(sqlite3.connect(state / "warp-drive.sqlite3")) as db:
            return list(db.iterdump())

    before = snapshot()
    fallback, profiled = parse_json(run_cli(state, *command))["groups"]
    check(snapshot() == before, "report changed ledger data")
    with contextlib.closing(warp_drive.connect(state)) as db:
        with db:
            warp_drive.set_setting(db, "policy_version", "warp-drive-admission-v8")
        check((state / "warp-drive.sqlite3-wal").stat().st_size > 0, "fixture has no committed WAL frames")
        live_profile = parse_json(run_cli(state, *command))["groups"][1]
        check(live_profile["current_estimate_cores_before_host_cap"] == 8 and
              live_profile["current_estimate_source"] == "fallback",
              "report missed the live WAL or did not apply the scheduler policy fallback")

        before_live = snapshot()
        check(parse_json(run_cli(state, *command))["groups"][1] == live_profile,
              "report changed while the committed ledger data stayed fixed")
        check(snapshot() == before_live, "report changed ledger data with an active writer")
    check(fallback["profile"] is None and fallback["current_estimate_cores_before_host_cap"] == 8 and
          fallback["cpu_samples"] == 1 and fallback["p90_accounted_average_cores"] is None and
          fallback["paired_core_hour_samples"] == 0,
          "fallback, sparse sample, or missing grant was misreported")
    check(profiled["profile"] == "fixture" and profiled["current_estimate_cores_before_host_cap"] == 6 and
          profiled["successful_runs"] == 13 and profiled["cpu_samples"] == 10 and
          profiled["excluded"] == {"duration_missing": 1, "short_run": 1, "cpu_missing": 1} and
          profiled["median_accounted_average_cores"] == 5.5 and profiled["p90_accounted_average_cores"] == 9 and
          profiled["p90_peak_child_rss_bytes"] == 9 and profiled["paired_core_hour_samples"] == 10 and
          profiled["estimated_core_hours"] == 2 and profiled["accounted_core_hours"] == 6600 / 3600,
          f"profile report has unexpected coverage or statistics: {profiled}")


def test_local_cpu_profiles(temp):
    state = temp / "local-cpu-profiles"
    owner = {"harness": "codex", "session": uuid_text(), "surface": uuid_text()}
    actor = parse_json(run_cli(state, "init"))["operator"]
    with contextlib.closing(warp_drive.connect(state)) as db, db:
        warp_drive.set_setting(db, "policy_version", policy.POLICY_VERSION)
    def configure(action, slots, *args):
        return run_cli(state, "config", "cpu-profile", action, "profile", slots,
                       "--actor", actor, *args)

    def submit(key, slots, *args):
        return parse_json(run_cli(state, "submit", "--key", key, *owner_args(owner),
                                  "--size", "heavy", "--family", "verify", "--workers", slots,
                                  "--expected-runtime", 30, "--cpu-profile", "profile", *args,
                                  "--", "/bin/sh", "-c", "exit 0"))

    def estimate(key):
        return parse_json(run_cli(state, "inspect", key))["reservation"]["requested_cpu_cores"]

    configure("set", 2, 6, "--basis", "local measurement")
    configure("set", 4, 13, "--basis", "local measurement")
    first = submit("two", 2)
    check(estimate("two") == 6, "Resolve the local slot estimate")
    batch_file = state / "batch.json"
    batch_file.write_text(json.dumps([{
        **owner, "key": "four", "worktree": str(ROOT), "size": "heavy", "family": "verify",
        "workers": 4, "expected_runtime": 30, "cpu_profile": "profile", "command": ["/bin/sh"],
    }]))
    run_cli(state, "batch", "--file", batch_file)
    check(estimate("four") == 13, "Resolve the batch profile")
    check(not parse_json(run_cli(state, "batch", "--file", batch_file))["requests"][0]["created"],
          "Reuse a batch profile without a duplicate")
    submit("explicit", 2, "--cpu-cores", 7, "--cpu-basis", "explicit override")
    check(estimate("explicit") == 7, "Caller estimates take precedence")
    configure("remove", 2)
    check(submit("two", 2)["request_id"] == first["request_id"] and estimate("two") == 6,
          "Stable-key retry retains the recorded estimate after removal")
    submit("fallback", 2)
    check(estimate("fallback") is None, "Use the fallback for an unconfigured slot count")


def test_attempt_metadata(temp):
    state = temp / "attempt-metadata-state"
    checkout = temp / "attempt-metadata-checkout"
    checkout.mkdir()
    owner = {"harness": "codex", "session": uuid_text(), "surface": uuid_text()}
    common = [*owner_args(owner), "--worktree", checkout, "--family", "verify",
              "--size", "light", "--workers", "1", "--expected-runtime", "30"]

    def submit(key, *extra, ok=True):
        return run_cli(state, "submit", "--key", key, *common, *extra, "--", "/bin/true", ok=ok)

    legacy = parse_json(submit("legacy"))["request_id"]
    check(not parse_json(submit("legacy"))["created"], "An untagged stable key should be reusable")
    first = parse_json(submit("first", "--intent", "required"))["request_id"]
    submit("early", "--retry-of", first, ok=False)
    run_cli(state, "cancel", first, "--reason", "candidate changed")
    run_cli(state, "cancel", first, "--reason", "duplicate call")
    first_row = parse_json(run_cli(state, "inspect", first))["reservation"]
    check(first_row["cancel_reason"] == "candidate changed", "Keep the original cancellation reason")
    retry = parse_json(submit("retry", "--intent", "required", "--retry-of", first.upper(),
                              "--retry-reason", "revised candidate"))["request_id"]
    row = parse_json(run_cli(state, "inspect", retry))["reservation"]
    check((row["intent"], row["retry_of"], row["retry_reason"]) ==
          ("required", first, "revised candidate"), "Persist and display retry metadata")
    submit("retry", "--intent", "diagnostic", "--retry-of", first, ok=False)
    submit("unlinked", "--retry-reason", "missing reference", ok=False)
    run_cli(state, "cancel", legacy)
    check(parse_json(run_cli(state, "inspect", legacy))["reservation"]["cancel_reason"] is None,
          "Keep unrecorded cancellation reasons unknown")


def test_explicit_cpu_estimates(temp):
    owner = {"harness": "codex", "session": uuid_text(), "surface": uuid_text()}
    owner_flags = owner_args(owner)
    migration_state = temp / "cpu-migration-state"
    run_cli(migration_state, "init")
    migration_path = temp / "cpu-migration-worktree"
    migration_path.mkdir()
    with contextlib.closing(warp_drive.connect(migration_state)) as db:
        with warp_drive.immediate_transaction(db):
            migration_worktree_id = warp_drive.worktree_identity(db, migration_path)
            warp_drive.set_setting(db, "policy_version", "warp-drive-admission-v6")
    migration_content = {"repo": str(migration_path.resolve()),
        "worktree_path": str(migration_path.resolve()), "size": "light",
        "family": "verify", "workers": 1, "expected_runtime": 30.0,
        "command": ["/bin/true"]}
    migration_digest = hashlib.sha256(warp_drive.json_text(migration_content).encode()).hexdigest()
    old_schema = sqlite3.connect(migration_state / "warp-drive.sqlite3")
    old_schema.executescript("""
        DROP INDEX reservations_waiting;
        DROP INDEX reservations_worktree;
        DROP TABLE reservations;
        CREATE TABLE reservations (
            id TEXT PRIMARY KEY,
            request_key TEXT NOT NULL UNIQUE,
            content_sha256 TEXT NOT NULL,
            sequence INTEGER NOT NULL UNIQUE,
            worktree_id TEXT NOT NULL REFERENCES worktrees(id),
            repo TEXT NOT NULL,
            worktree_path TEXT NOT NULL,
            owner_harness TEXT NOT NULL,
            owner_session TEXT NOT NULL,
            owner_surface TEXT NOT NULL,
            size TEXT NOT NULL CHECK(size IN ('light','heavy')),
            family TEXT NOT NULL,
            workers INTEGER NOT NULL,
            expected_runtime REAL NOT NULL,
            command_json TEXT NOT NULL,
            state TEXT NOT NULL CHECK(state IN ('waiting','reserved','finished','cancelled')),
            outcome TEXT,
            created_at REAL NOT NULL,
            eligible_at REAL,
            credit_seconds REAL NOT NULL DEFAULT 0,
            credit_started_at REAL,
            helper_id TEXT,
            helper_generation INTEGER NOT NULL DEFAULT 0,
            heartbeat_at REAL,
            reservation_claim TEXT,
            claim_helper_id TEXT,
            claim_generation INTEGER,
            granted_at REAL,
            started_at REAL,
            launch_intent_at REAL,
            ended_at REAL,
            exit_code INTEGER,
            lease_active INTEGER NOT NULL DEFAULT 0,
            wait_reason TEXT,
            priority INTEGER NOT NULL DEFAULT 0,
            priority_actor TEXT,
            priority_reason TEXT,
            wake_status TEXT,
            wake_detail TEXT
        );
        CREATE INDEX reservations_waiting ON reservations(state, eligible_at, sequence);
        CREATE INDEX reservations_worktree ON reservations(worktree_id, state, priority, sequence);
    """)
    old_schema.execute("""INSERT INTO reservations
        (id,request_key,content_sha256,sequence,worktree_id,repo,worktree_path,
         owner_harness,owner_session,owner_surface,size,family,workers,expected_runtime,
         command_json,state,created_at,eligible_at,credit_seconds,wait_reason)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        ("legacy-migration-request", "legacy-migration-key", migration_digest, 1,
         migration_worktree_id, str(migration_path.resolve()), str(migration_path.resolve()),
         owner["harness"], owner["session"], owner["surface"], "light", "verify", 1,
         30.0, warp_drive.json_text(["/bin/true"]), "waiting", warp_drive.now(),
         warp_drive.now(), 12.5, "migration fixture"))
    old_schema.commit()
    old_schema.close()
    with contextlib.closing(warp_drive.connect(migration_state)) as db:
        migrated = db.execute("SELECT * FROM reservations WHERE id='legacy-migration-request'").fetchone()
        migrated_columns = {row["name"] for row in db.execute("PRAGMA table_info(reservations)")}
        check({"requested_cpu_cores", "cpu_basis"} <= migrated_columns and
              migrated["requested_cpu_cores"] is None and migrated["cpu_basis"] is None and
              migrated["credit_seconds"] == 12.5 and migrated["content_sha256"] == migration_digest and
              warp_drive.get_setting(db, "policy_version") == "warp-drive-admission-v6",
              "v7 schema migration changed a legacy row, hash, credit, or scheduler version")
    migrated_retry = parse_json(run_cli(migration_state, "submit", "--key", "legacy-migration-key",
        *owner_flags, "--size", "light", "--family", "verify", "--workers", "1",
        "--expected-runtime", "30", "--repo", str(migration_path), "--worktree",
        str(migration_path), "--", "/bin/true"))
    check(migrated_retry["request_id"] == "legacy-migration-request" and
          not migrated_retry["created"],
          "a pre-v7 row did not retain request-key identity after nullable-column migration")

    fallback_state = temp / "cpu-fallback-state"
    run_cli(fallback_state, "init")
    with contextlib.closing(warp_drive.connect(fallback_state)) as db:
        check(warp_drive.get_setting(db, "policy_version") is None,
              "client initialization marked an unobserved scheduler as policy v9")
        with warp_drive.immediate_transaction(db):
            warp_drive.set_setting(db, "policy_version", "warp-drive-admission-v6")
    path = temp / "cpu-fallback-worktree"
    path.mkdir()
    fallback_content = ["submit", "--key", "cpu-fallback", *owner_flags,
        "--size", "heavy", "--family", "serial-gpu-inference", "--workers", "4",
        "--expected-runtime", "30", "--repo", str(path), "--worktree", str(path),
        "--", "/bin/true"]
    rejected = run_cli(fallback_state, *fallback_content[:-2],
        "--cpu-cores", "0.5", "--cpu-basis", "synthetic fixture evidence",
        *fallback_content[-2:], ok=False)
    check(policy.POLICY_VERSION in rejected.stderr and "coordinator-authorized" in rejected.stderr,
          "explicit estimate was accepted while the shared state reported old policy v6")
    with contextlib.closing(warp_drive.connect(fallback_state)) as db:
        check(warp_drive.get_setting(db, "policy_version") == "warp-drive-admission-v6",
              "client submission rewrote the persisted scheduler policy version")

    run_fixture_pass(fallback_state, 0.10, cpus=18)
    fallback = parse_json(run_cli(fallback_state, *fallback_content))
    with contextlib.closing(warp_drive.connect(fallback_state)) as db:
        with db:
            warp_drive.attach_helper(db, fallback["request_id"], owner, str(uuid.uuid4()))
    fallback_pass = run_fixture_pass(fallback_state, 0.10, cpus=18)
    check(fallback_pass["granted"] is None,
          "the four-worker heavy fallback unexpectedly fit the synthetic 18-CPU host")
    with contextlib.closing(warp_drive.connect(fallback_state)) as db:
        fallback_candidate = warp_drive.admission_diagnostics(db)["candidates"][0]
        fallback_row = db.execute("SELECT content_sha256 FROM reservations WHERE id=?",
                                  (fallback["request_id"],)).fetchone()
    legacy_content = {"repo": str(path.resolve()), "worktree_path": str(path.resolve()),
        "size": "heavy", "family": "serial-gpu-inference", "workers": 4,
        "expected_runtime": 30.0, "command": ["/bin/true"]}
    legacy_digest = hashlib.sha256(warp_drive.json_text(legacy_content).encode()).hexdigest()
    check(fallback_candidate["estimated_cores"] == 16 and
          fallback_candidate["requested_cpu_cores"] is None and
          fallback_candidate["cpu_basis"] is None and
          fallback_row["content_sha256"] == legacy_digest,
          "omitted fields changed legacy fallback estimates or request-key hashing")
    retry = parse_json(run_cli(fallback_state, *fallback_content))
    check(retry["request_id"] == fallback["request_id"] and not retry["created"],
          "an identical legacy request-key retry did not reuse its row")
    with contextlib.closing(warp_drive.connect(fallback_state)) as db:
        with warp_drive.immediate_transaction(db):
            warp_drive.set_setting(db, "policy_version", "warp-drive-admission-v6")
    old_policy_retry = parse_json(run_cli(fallback_state, *fallback_content))
    check(old_policy_retry["request_id"] == fallback["request_id"] and
          not old_policy_retry["created"],
          "legacy idempotent reuse was blocked under an older scheduler policy")
    changed_key = run_cli(fallback_state, *fallback_content[:-2],
        "--cpu-cores", "0.5", "--cpu-basis", "synthetic fixture evidence",
        *fallback_content[-2:], ok=False)
    check("already names different work" in changed_key.stderr,
          "a changed CPU estimate reused a legacy request key as identical work")

    old_policy_batch_paths = [temp / "batch-old-legacy", temp / "batch-old-explicit"]
    for batch_path in old_policy_batch_paths:
        batch_path.mkdir()
    old_policy_items = [{"key": "batch-legacy-under-v6", "harness": owner["harness"],
        "session": owner["session"], "surface": owner["surface"], "size": "light",
        "family": "verify", "workers": 1, "expected_runtime": 30,
        "worktree": str(old_policy_batch_paths[0]), "command": ["/bin/true"]},
        {"key": "batch-explicit-under-v6", "harness": owner["harness"],
         "session": owner["session"], "surface": owner["surface"], "size": "heavy",
         "family": "verify", "workers": 1, "expected_runtime": 30,
         "worktree": str(old_policy_batch_paths[1]), "command": ["/bin/true"],
         "cpu_cores": 0.5, "cpu_basis": "synthetic fixture evidence"}]
    old_policy_batch_file = temp / "old-policy-batch.json"
    old_policy_batch_file.write_text(json.dumps(old_policy_items))
    batch_rejected = run_cli(fallback_state, "batch", "--file", str(old_policy_batch_file), ok=False)
    with contextlib.closing(warp_drive.connect(fallback_state)) as db:
        inserted_batch_rows = db.execute("SELECT count(*) FROM reservations WHERE request_key LIKE 'batch-%'").fetchone()[0]
    check(policy.POLICY_VERSION in batch_rejected.stderr and inserted_batch_rows == 0,
          "old-policy batch inserted a legacy member before rejecting its explicit estimate")

    explicit_state = temp / "cpu-explicit-state"
    run_cli(explicit_state, "init")
    explicit_path = temp / "cpu-explicit-worktree"
    explicit_path.mkdir()
    run_fixture_pass(explicit_state, 0.10, cpus=18)
    invalid_batch_path = temp / "cpu-invalid-batch-worktree"
    invalid_batch_path.mkdir()
    invalid_batch_item = {"key": "cpu-invalid-batch", "harness": owner["harness"],
        "session": owner["session"], "surface": owner["surface"], "size": "heavy",
        "family": "verify", "workers": 1, "expected_runtime": 30,
        "worktree": str(invalid_batch_path), "command": ["/bin/true"],
        "cpu_cores": True, "cpu_basis": "JSON booleans are not CPU estimates"}
    invalid_batch_file = temp / "cpu-invalid-batch.json"
    invalid_batch_file.write_text(json.dumps([invalid_batch_item]))
    invalid_batch_result = run_cli(explicit_state, "batch", "--file", str(invalid_batch_file), ok=False)
    check("finite positive" in invalid_batch_result.stderr,
          "batch accepted a JSON boolean as a numeric CPU estimate")
    explicit_content = ["submit", "--key", "cpu-explicit", *owner_flags,
        "--size", "heavy", "--family", "serial-gpu-inference", "--workers", "4",
        "--cpu-cores", "0.5", "--cpu-basis", "synthetic low-demand fixture",
        "--expected-runtime", "30", "--repo", str(explicit_path), "--worktree", str(explicit_path),
        "--", "/bin/true"]
    for invalid, reason in (("0", "finite positive"), ("-1", "finite positive"),
                            ("nan", "finite positive"), ("inf", "finite positive")):
        invalid_result = run_cli(explicit_state, "submit", "--key", f"invalid-{invalid}",
            *owner_flags, "--size", "heavy", "--family", "verify", "--workers", "1",
            "--cpu-cores", invalid, "--cpu-basis", "fixture", "--expected-runtime", "30",
            "--repo", str(explicit_path), "--worktree", str(explicit_path), "--", "/bin/true",
            ok=False)
        check(reason in invalid_result.stderr,
              f"invalid CLI estimate {invalid!r} was not rejected as nonpositive or nonfinite")
    missing_basis = run_cli(explicit_state, "submit", "--key", "missing-cpu-basis",
        *owner_flags, "--size", "heavy", "--family", "verify", "--workers", "1",
        "--cpu-cores", "0.5", "--expected-runtime", "30", "--repo", str(explicit_path),
        "--worktree", str(explicit_path), "--", "/bin/true", ok=False)
    missing_estimate = run_cli(explicit_state, "submit", "--key", "missing-cpu-estimate",
        *owner_flags, "--size", "heavy", "--family", "verify", "--workers", "1",
        "--cpu-basis", "fixture", "--expected-runtime", "30", "--repo", str(explicit_path),
        "--worktree", str(explicit_path), "--", "/bin/true", ok=False)
    check("provided together" in missing_basis.stderr and
          "provided together" in missing_estimate.stderr,
          "CLI did not require cpu estimate and basis together")
    explicit = parse_json(run_cli(explicit_state, *explicit_content))
    with contextlib.closing(warp_drive.connect(explicit_state)) as db:
        with db:
            warp_drive.attach_helper(db, explicit["request_id"], owner, str(uuid.uuid4()))
        with warp_drive.immediate_transaction(db):
            warp_drive.set_setting(db, "policy_version", "warp-drive-admission-v7")
    explicit_pass = run_fixture_pass(explicit_state, 0.10, cpus=18)
    check(explicit_pass["granted"] == explicit["request_id"],
          "evidence-backed estimate did not fit the same synthetic host")
    batch_path = temp / "cpu-explicit-batch-worktree"
    legacy_batch_path = temp / "cpu-legacy-batch-worktree"
    batch_path.mkdir()
    legacy_batch_path.mkdir()
    batch_items = [{"key": "cpu-explicit-batch", "harness": owner["harness"],
        "session": owner["session"], "surface": owner["surface"], "size": "heavy",
        "family": "serial-gpu-inference", "workers": 1, "expected_runtime": 30,
        "worktree": str(batch_path), "command": ["/bin/true"],
        "cpu_cores": 0.75, "cpu_basis": "synthetic batch evidence"},
        {"key": "cpu-legacy-batch", "harness": owner["harness"],
         "session": owner["session"], "surface": owner["surface"], "size": "light",
         "family": "verify", "workers": 1, "expected_runtime": 30,
         "worktree": str(legacy_batch_path), "command": ["/bin/true"]}]
    batch_file = temp / "cpu-explicit-batch.json"
    batch_file.write_text(json.dumps(batch_items))
    batch_result = parse_json(run_cli(explicit_state, "batch", "--file", str(batch_file)))
    with contextlib.closing(warp_drive.connect(explicit_state)) as db:
        batch_rows = {row["request_key"]: row for row in db.execute(
            "SELECT request_key,requested_cpu_cores,cpu_basis FROM reservations WHERE request_key LIKE 'cpu-%-batch'")}
    check(len(batch_result["requests"]) == 2 and
          batch_rows["cpu-explicit-batch"]["requested_cpu_cores"] == 0.75 and
          batch_rows["cpu-explicit-batch"]["cpu_basis"] == "synthetic batch evidence" and
          batch_rows["cpu-legacy-batch"]["requested_cpu_cores"] is None,
          "batch did not persist optional per-item estimates alongside unchanged fallback rows")
    with contextlib.closing(warp_drive.connect(explicit_state)) as db:
        status = warp_drive.status_data(db)
        contributor = status["admission"]["host_constraints"]["active_managed_contributors"][0]
        event_row = db.execute("SELECT data_json FROM events WHERE reservation_id=? AND kind='granted'",
                               (explicit["request_id"],)).fetchone()
        grant = json.loads(event_row["data_json"])
        row = db.execute("SELECT helper_id,helper_generation FROM reservations WHERE id=?",
                         (explicit["request_id"],)).fetchone()
    check(contributor["estimated_cores"] == 0.5 and
          contributor["unreflected_cores"] == 0.5 and
          contributor["requested_cpu_cores"] == 0.5 and
          contributor["cpu_basis"] == "synthetic low-demand fixture" and
          grant["estimated_cores"] == 0.5 and grant["requested_cpu_cores"] == 0.5 and
          grant["cpu_basis"] == "synthetic low-demand fixture" and
          grant["policy_version"] == policy.POLICY_VERSION,
          "active, unreflected, or grant telemetry did not preserve the explicit estimate")
    waiting_path = temp / "cpu-explicit-diagnostic-worktree"
    waiting_path.mkdir()
    waiting = parse_json(run_cli(explicit_state, "submit", "--key", "cpu-explicit-waiting",
        *owner_flags, "--size", "heavy", "--family", "verify", "--workers", "1",
        "--cpu-cores", "0.25", "--cpu-basis", "synthetic candidate evidence",
        "--expected-runtime", "30", "--repo", str(waiting_path), "--worktree",
        str(waiting_path), "--", "/bin/true"))
    with contextlib.closing(warp_drive.connect(explicit_state)) as db:
        with db:
            warp_drive.attach_helper(db, waiting["request_id"], owner, str(uuid.uuid4()))
        candidate = warp_drive.admission_diagnostics(db)["candidates"][0]
    check(candidate["request_id"] == waiting["request_id"] and
          candidate["estimated_cores"] == 0.25 and
          candidate["requested_cpu_cores"] == 0.25 and
          candidate["cpu_basis"] == "synthetic candidate evidence",
          "candidate diagnostics did not use and expose the explicit CPU estimate")
    with contextlib.closing(warp_drive.connect(explicit_state)) as db:
        with warp_drive.immediate_transaction(db):
            warp_drive.set_setting(db, "policy_version", "warp-drive-admission-v6")
    resume = run_cli(explicit_state, "attach", explicit["request_id"], *owner_flags, ok=False)
    check(policy.POLICY_VERSION in resume.stderr,
          "an explicit request resumed under an incompatible old policy")
    with contextlib.closing(warp_drive.connect(explicit_state)) as db:
        after = db.execute("SELECT helper_id,helper_generation FROM reservations WHERE id=?",
                           (explicit["request_id"],)).fetchone()
    check(tuple(after) == tuple(row),
          "a rejected old-policy resume replaced or modified the attached helper")

    capped = policy.request_estimate({"size": "heavy", "workers": 1,
        "requested_cpu_cores": 100.0}, 8)
    light_reserve = policy.request_estimate({"size": "heavy", "workers": 1,
        "requested_cpu_cores": 100.0}, 8, light_ready=True)
    guarded = policy.admission_decision({"size": "heavy", "workers": 1,
        "requested_cpu_cores": 0.5}, target_cores=8, projected_cores=0,
        light_ready=False, pressure="pressure", sample_fresh=True, now=10,
        last_heavy_grant=None, heavy_wait_seconds=0, active_heavy_cores=0)
    reserved_admission = policy.admission_decision({"size": "heavy", "workers": 1,
        "requested_cpu_cores": 100.0}, target_cores=8, projected_cores=0,
        light_ready=True, pressure="normal", sample_fresh=True, now=10,
        last_heavy_grant=None, heavy_wait_seconds=0, active_heavy_cores=0)
    startup_guard = policy.admission_decision({"size": "heavy", "workers": 1,
        "requested_cpu_cores": 0.5}, target_cores=8, projected_cores=0,
        light_ready=False, pressure="normal", sample_fresh=True, now=10,
        last_heavy_grant=8, heavy_wait_seconds=0, active_heavy_cores=0)
    aged_cap_guard = policy.admission_decision({"size": "heavy", "workers": 1,
        "requested_cpu_cores": 100.0}, target_cores=8, projected_cores=0.5,
        light_ready=False, pressure="normal", sample_fresh=True, now=200,
        last_heavy_grant=None, heavy_wait_seconds=130, active_heavy_cores=20,
        active_managed_cores=20, active_aged_escape_count=policy.MAX_ACTIVE_AGED_ESCAPES)
    check(capped == 8 and light_reserve == 7 and not guarded[0] and
          guarded[1] == "memory severity unknown" and reserved_admission[0] and
          reserved_admission[2] == 7 and not startup_guard[0] and
          startup_guard[1] == "heavy startup observation interval" and
          startup_guard[2] == 0.5 and not aged_cap_guard[0] and
          aged_cap_guard[1] == "aged escape limit reached",
          "explicit estimate bypassed the target cap, light reserve, or pressure guard")


def test_missed_turn_ordering(temp):
    current_round = 8
    tie_rows = [
        {"id": "newer-earlier-position", "served_round": 6,
         "order_position": 1, "boosted": False, "credit": 7, "sequence": 1},
        {"id": "oldest-missed", "served_round": 3,
         "order_position": 4, "boosted": False, "credit": 7, "sequence": 2},
        {"id": "explicit-boost", "served_round": 7,
         "order_position": 99, "boosted": True, "credit": 0, "sequence": 3},
        {"id": "legacy-never-served", "served_round": 0,
         "order_position": 2, "boosted": False, "credit": 20, "sequence": 4},
        {"id": "new-join", "served_round": 7,
         "order_position": 3, "boosted": False, "credit": 20, "sequence": 5},
        {"id": "credit-breaks-tie", "served_round": 7,
         "order_position": 4, "boosted": False, "credit": 21, "sequence": 8},
        {"id": "sequence-breaks-tie", "served_round": 7,
         "order_position": 4, "boosted": False, "credit": 20, "sequence": 6},
        {"id": "id-breaks-tie-b", "served_round": 7,
         "order_position": 4, "boosted": False, "credit": 20, "sequence": 7},
        {"id": "id-breaks-tie-a", "served_round": 7,
         "order_position": 4, "boosted": False, "credit": 20, "sequence": 7},
    ]
    ordered_ids = [row["id"] for row in sorted(
        tie_rows, key=policy.request_order_key)]
    check(ordered_ids == ["explicit-boost", "legacy-never-served", "oldest-missed",
                          "newer-earlier-position", "new-join", "credit-breaks-tie",
                          "sequence-breaks-tie", "id-breaks-tie-a", "id-breaks-tie-b"],
          f"policy ordering lost boost, missed-round, manual-order or deterministic tie behavior: {ordered_ids}")
    check(policy.ordering_served_round(0) == 0,
          "a legacy never-served worktree lost its finite first-service debt")

    join_state = temp / "missed-turn-new-join-state"
    run_cli(join_state, "init")
    join_path = temp / "missed-turn-new-join-worktree"
    join_path.mkdir()
    with contextlib.closing(warp_drive.connect(join_state)) as db:
        with warp_drive.immediate_transaction(db):
            warp_drive.set_setting(db, "current_round", 4)
            joined_id = warp_drive.worktree_identity(db, join_path)
        joined = db.execute("SELECT served_round FROM worktrees WHERE id=?", (joined_id,)).fetchone()
        check(joined["served_round"] == 3,
              "a new worktree did not join immediately before the persisted current round")

    state = temp / "missed-turn-order-state"
    run_cli(state, "init")
    owner = {"harness": "codex", "session": uuid_text(), "surface": uuid_text()}
    target_path = temp / "missed-turn-oldest-waiter"
    target_path.mkdir()
    peer_paths = [temp / f"missed-turn-newer-peer-{index}" for index in range(3)]
    for path in peer_paths:
        path.mkdir()
    target_id = submit_and_attach(state, owner, "missed-turn-oldest-waiter", target_path,
                                 "heavy", 4)
    peer_ids = [submit_and_attach(state, owner, f"missed-turn-peer-{index}", path,
                                  "heavy", 4)
                for index, path in enumerate(peer_paths)]
    peer_service_rounds = [4, 5, 7]
    with contextlib.closing(warp_drive.connect(state)) as db:
        with warp_drive.immediate_transaction(db):
            warp_drive.set_setting(db, "current_round", current_round)
            db.execute("UPDATE worktrees SET order_position=4,served_round=2 "
                       "WHERE id=(SELECT worktree_id FROM reservations WHERE id=?)", (target_id,))
            for index, (request_id, served_round) in enumerate(
                    zip(peer_ids, peer_service_rounds), start=1):
                db.execute("UPDATE worktrees SET order_position=?,served_round=? "
                           "WHERE id=(SELECT worktree_id FROM reservations WHERE id=?)",
                           (index, served_round, request_id))
            db.execute("UPDATE reservations SET credit_seconds=150,credit_started_at=NULL "
                       "WHERE id IN (" + ",".join("?" for _ in [target_id, *peer_ids]) + ")",
                       [target_id, *peer_ids])
        waiting = db.execute("""SELECT r.id,r.priority,r.credit_seconds,r.sequence,
            w.order_position,w.served_round FROM reservations r JOIN worktrees w ON w.id=r.worktree_id
            WHERE r.state='waiting' ORDER BY w.order_position,r.sequence""").fetchall()
        old_order = sorted(waiting, key=lambda row: (-int(bool(row["priority"])),
            row["order_position"], -row["credit_seconds"], row["sequence"], row["id"]))
        check([row["id"] for row in old_order[:3]] == peer_ids and
              old_order[3]["id"] == target_id and
              all(row["order_position"] < 4 and row["served_round"] > 2
                  for row in waiting if row["id"] in peer_ids),
              "fixture no longer shows earlier-position peers overtaking under the prior order")
        before = warp_drive.status_data(db)["admission"]["candidates"]
        check(before[0]["request_id"] == target_id and
              before[0]["ordering_served_round"] == 2,
              "diagnostics did not put the oldest missed service first")

    result = run_fixture_pass(state, 0.20, cpus=8)
    check(result["granted"] == target_id,
          "the oldest continuously eligible worktree did not receive equivalent available headroom")
    with contextlib.closing(warp_drive.connect(state)) as db:
        granted = db.execute("SELECT served_round FROM worktrees WHERE id=(SELECT worktree_id "
                             "FROM reservations WHERE id=?)", (target_id,)).fetchone()
        grant_event = db.execute("SELECT data_json FROM events WHERE reservation_id=? "
                                 "AND kind='granted' ORDER BY id DESC LIMIT 1", (target_id,)).fetchone()
        check(granted["served_round"] == current_round and
              json.loads(grant_event["data_json"])["policy_version"] == policy.POLICY_VERSION,
              "grant did not preserve the current round or identify the revised measured policy")


def test_scheduler_startup_pacing_and_escape_limit(temp):
    owner = {"harness": "codex", "session": uuid_text(), "surface": uuid_text()}

    # A peer waiting only for the ordinary five-second heavy spacing still receives its round.
    state = temp / "startup-pacing-peer-state"
    run_cli(state, "init")
    target_path, first_path, second_path, active_one_path, active_two_path = [temp / name for name in
        ("pacing-target", "pacing-first", "pacing-second", "pacing-active-one", "pacing-active-two")]
    for path in (target_path, first_path, second_path, active_one_path, active_two_path):
        path.mkdir()
    target = submit_and_attach(state, owner, "pacing-large", target_path, "heavy", 10)
    first_peer = submit_and_attach(state, owner, "pacing-peer-first", first_path, "heavy", 1)
    second_peer = submit_and_attach(state, owner, "pacing-peer-second", second_path, "heavy", 1)
    active_one = submit_and_attach(state, owner, "pacing-active-one", active_one_path, "heavy", 1)
    active_two = submit_and_attach(state, owner, "pacing-active-two", active_two_path, "heavy", 1)
    clock = [time.time()]
    with contextlib.closing(warp_drive.connect(state)) as db:
        with warp_drive.immediate_transaction(db):
            db.execute("UPDATE reservations SET credit_seconds=300,credit_started_at=NULL,heartbeat_at=? WHERE id=?",
                       (clock[0], target))
            for identifier in (active_one, active_two):
                db.execute("""UPDATE reservations SET state='reserved',lease_active=1,
                    reservation_claim=?,granted_at=?,started_at=? WHERE id=?""",
                    (f"fixture-{identifier}", clock[0]-30, clock[0]-20, identifier))

    original_now = warp_drive.now
    warp_drive.now = lambda: clock[0]
    def pass_at(offset):
        clock[0] = clock[0] + offset
        fixture = {"at": clock[0], "logical_cpus": 18, "cpu_busy": 0.50,
                   "memory_pressure": "normal", "swap_used_mb": 0.0,
                   "thermal_state": None, "availability": {"cpu": True,
                   "memory_pressure": True, "swap": True, "thermal": False}}
        with contextlib.closing(warp_drive.connect(state)) as db:
            with warp_drive.immediate_transaction(db):
                db.execute("UPDATE reservations SET heartbeat_at=? WHERE state IN ('waiting','reserved')",
                           (clock[0],))
                warp_drive.host_sample(db, source="fixture", fixture=fixture)
                return warp_drive.scheduler_pass(db, sample=fixture)
    try:
        first = pass_at(0)
        second = pass_at(2)
        with contextlib.closing(warp_drive.connect(state)) as db:
            second_before_spacing = warp_drive.current_request(db, second_peer)
            stored_midturn = warp_drive.get_setting(db, "protected_turn_request_id")
        third = pass_at(4)
        with contextlib.closing(warp_drive.connect(state)) as db:
            second_after_spacing = warp_drive.current_request(db, second_peer)
            active_cores = sum(policy.estimated_cores(row["size"], row["workers"], 17.1)
                               for row in db.execute("SELECT * FROM reservations WHERE state='reserved' AND lease_active=1"))
        check(first["granted"] == first_peer and second["granted"] is None and
              second["protected_target_id"] is None and stored_midturn is None and
              second_before_spacing["wait_reason"] == "heavy startup observation interval",
              "an aged target protected its turn ahead of a peer blocked only by startup spacing")
        check(third["granted"] == second_peer and third["protected_target_id"] is None and
              second_after_spacing["state"] == "reserved" and active_cores >= 16,
              "a fitting unserved peer did not receive its normal turn after startup spacing")
    finally:
        warp_drive.now = original_now

    # Two aged escapes can overlap under the same observed-headroom guard, then the cap is isolated from fitting work.
    escape_state = temp / "aged-escape-limit-state"
    run_cli(escape_state, "init")
    paths = {name: temp / f"escape-cap-{name}" for name in
             ("first", "second", "third", "fit", "light")}
    for path in paths.values():
        path.mkdir()
    first_escape = submit_and_attach(escape_state, owner, "escape-first", paths["first"], "heavy", 10)
    second_escape = submit_and_attach(escape_state, owner, "escape-second", paths["second"], "heavy", 10)
    with contextlib.closing(warp_drive.connect(escape_state)) as db:
        with warp_drive.immediate_transaction(db):
            db.execute("UPDATE reservations SET credit_seconds=180,credit_started_at=NULL")
    first_pass = run_fixture_pass(escape_state, 0.02, cpus=18)
    check(first_pass["granted"] == first_escape,
          "the first aged request did not use the existing observed-headroom escape")
    with contextlib.closing(warp_drive.connect(escape_state)) as db:
        with warp_drive.immediate_transaction(db):
            old = warp_drive.current_request(db, first_escape)
            old_claim = old["reservation_claim"]
            grant_at = time.time()-11
            db.execute("UPDATE reservations SET granted_at=?,started_at=? WHERE id=?",
                       (grant_at, grant_at, first_escape))
            warp_drive.set_setting(db, "last_heavy_grant", grant_at)
            warp_drive.attach_helper(db, first_escape, owner, str(uuid.uuid4()))
            reattached = warp_drive.current_request(db, first_escape)
            active = db.execute("SELECT * FROM reservations WHERE id=?", (first_escape,)).fetchone()
            check(reattached["reservation_claim"] != old_claim and
                  warp_drive.active_aged_escape_request_ids(db, [active]) == [first_escape],
                  "prelaunch reattachment erased the active escape classification")
    one_escape_status, _ = read_only_status_and_inspect(escape_state, second_escape)
    check(one_escape_status["admission"]["active_aged_escape_count"] == 1 and
          one_escape_status["admission"]["aged_escape_limit"] == 2 and
          one_escape_status["admission"]["active_aged_escape_request_ids"] == [first_escape],
          "a fresh CLI status read lost the active escape count after claim rotation")
    second_pass = run_fixture_pass(escape_state, 0.02, cpus=18)
    with contextlib.closing(warp_drive.connect(escape_state)) as db:
        second_row = warp_drive.current_request(db, second_escape)
        check(warp_drive.current_request(db, first_escape)["state"] == "reserved" and
              second_row["state"] == "reserved" and second_pass["granted"] == second_escape,
              f"the second aged escape did not pass the existing headroom guard: {second_row=}, {second_pass=}")

    third_escape = submit_and_attach(escape_state, owner, "escape-third", paths["third"], "heavy", 10)
    fitting_heavy = submit_and_attach(escape_state, owner, "escape-cap-fit", paths["fit"], "heavy", 1)
    fitting_light = submit_and_attach(escape_state, owner, "escape-cap-light", paths["light"], "light", 1)
    with contextlib.closing(warp_drive.connect(escape_state)) as db:
        with warp_drive.immediate_transaction(db):
            db.execute("UPDATE reservations SET credit_seconds=180,credit_started_at=NULL WHERE id=?",
                       (third_escape,))
            grant_at = time.time()-11
            db.execute("UPDATE reservations SET granted_at=?,started_at=? WHERE id IN (?,?)",
                       (grant_at, grant_at, first_escape, second_escape))
            warp_drive.set_setting(db, "last_heavy_grant", grant_at)
    cap_heavy_pass = run_fixture_pass(escape_state, 0.02, cpus=18)
    cap_light_pass = run_fixture_pass(escape_state, 0.02, cpus=18)
    final_status, _ = read_only_status_and_inspect(escape_state, third_escape)
    third_candidate = next(item for item in final_status["admission"]["candidates"]
                           if item["request_id"] == third_escape)
    check(cap_heavy_pass["granted"] == fitting_heavy and
          cap_heavy_pass["protected_target_id"] is None and
          cap_light_pass["granted"] == fitting_light and
          cap_light_pass["protected_target_id"] is None,
          "the cap stopped fitting heavy or light work while two aged escapes remained active")
    check(final_status["admission"]["active_aged_escape_count"] == 2 and
          final_status["admission"]["aged_escape_limit"] == 2 and
          set(final_status["admission"]["active_aged_escape_request_ids"]) ==
              {first_escape, second_escape} and
          third_candidate["diagnostic_blocker"] == {
              "kind": "aged_escape_limit", "request_ids": sorted([first_escape, second_escape])} and
          third_candidate["policy_reason"] == "aged escape limit reached",
          "status omitted the cap, active IDs, or specific third-escape blocker")


def test_active_escape_preserves_fitting_progress(temp):
    state = temp / "active-escape-progress-state"
    run_cli(state, "init")
    owner = {"harness": "codex", "session": uuid_text(), "surface": uuid_text()}
    paths = {name: temp / f"active-escape-{name}" for name in
             ("first", "second", "peer", "light-one", "light-two")}
    for path in paths.values():
        path.mkdir()
    first = submit_and_attach(state, owner, "active-escape-first", paths["first"], "heavy", 10)
    with contextlib.closing(warp_drive.connect(state)) as db:
        with warp_drive.immediate_transaction(db):
            db.execute("UPDATE reservations SET credit_seconds=300,credit_started_at=NULL WHERE id=?",
                       (first,))
    first_pass = run_fixture_pass(state, 0.02, cpus=18)
    check(first_pass["granted"] == first,
          "the first aged reservation did not receive its oversized escape")

    second = submit_and_attach(state, owner, "active-escape-second", paths["second"], "heavy", 10)
    peer = submit_and_attach(state, owner, "active-escape-peer", paths["peer"], "heavy", 1)
    with contextlib.closing(warp_drive.connect(state)) as db:
        with warp_drive.immediate_transaction(db):
            reflected_at = time.time()-11
            db.execute("UPDATE reservations SET granted_at=?,started_at=? WHERE id=?",
                       (reflected_at, reflected_at, first))
            warp_drive.set_setting(db, "last_heavy_grant", reflected_at)
            for offset in range(15):
                warp_drive.host_sample(db, source="fixture", fixture={
                    "at": time.time()-2*offset, "logical_cpus": 18, "cpu_busy": 0.20,
                    "memory_pressure": "normal"})
    peer_pass = run_fixture_pass(state, 0.20, cpus=18)
    check(peer_pass["granted"] == peer and peer_pass["protected_target_id"] is None,
          "a fitting ordinary heavy peer did not receive a turn during the active escape")
    status, inspect = read_only_status_and_inspect(state, second)
    admission = status["admission"]
    second_candidate = next(item for item in admission["candidates"]
                            if item["request_id"] == second)
    check(first in admission["active_aged_escape_request_ids"] and
          admission["active_aged_escape_count"] == 1 and
          admission["aged_escape_limit"] == 2 and
          second_candidate["diagnostic_blocker"] == {"kind": "host_capacity", "request_ids": []} and
          inspect["admission"]["request_context"]["eligible_now"],
          "read-only diagnostics omitted the active escape count or host-capacity blocker")

    light_one = submit_and_attach(state, owner, "active-escape-light-one", paths["light-one"],
                                  "light", 1)
    light_two = submit_and_attach(state, owner, "active-escape-light-two", paths["light-two"],
                                  "light", 1)
    with contextlib.closing(warp_drive.connect(state)) as db:
        with warp_drive.immediate_transaction(db):
            reflected_at = time.time()-11
            db.execute("UPDATE reservations SET granted_at=?,started_at=? WHERE id=?",
                       (reflected_at, reflected_at, peer))
            warp_drive.set_setting(db, "last_heavy_grant", reflected_at)
            for offset in range(15):
                warp_drive.host_sample(db, source="fixture", fixture={
                    "at": time.time()-2*offset, "logical_cpus": 18, "cpu_busy": 0.20,
                    "memory_pressure": "normal"})
    first_light_pass = run_fixture_pass(state, 0.20, cpus=18)
    check(first_light_pass["granted"] == light_one and
          first_light_pass["protected_target_id"] is None,
          "a second aged escape froze fitting light work while the first escape remained active")
    with contextlib.closing(warp_drive.connect(state)) as db:
        with warp_drive.immediate_transaction(db):
            db.execute("UPDATE reservations SET state='finished',outcome='succeeded',exit_code=0,"
                       "lease_active=0,ended_at=? WHERE id=?", (time.time(), light_one))
    second_light_pass = run_fixture_pass(state, 0.20, cpus=18)
    check(second_light_pass["granted"] == light_two and
          second_light_pass["protected_target_id"] is None,
          "light progress stopped after the first active-escape light phase finished")
    with contextlib.closing(warp_drive.connect(state)) as db:
        check(warp_drive.current_request(db, second)["wait_reason"] ==
              "host target leaves insufficient heavy capacity",
              "an ordinary oversized request behind one active escape did not report host capacity")
        with warp_drive.immediate_transaction(db):
            db.execute("UPDATE reservations SET credit_seconds=300,credit_started_at=NULL WHERE id=?",
                       (second,))
            db.execute("UPDATE reservations SET state='finished',outcome='succeeded',exit_code=0,"
                       "lease_active=0,ended_at=? WHERE id IN (?,?,?)",
                       (time.time(), first, peer, light_two))
    after_escape = run_fixture_pass(state, 0.20, cpus=18)
    check(after_escape["granted"] == second and after_escape["protected_target_id"] is None,
          "the second aged request did not receive its oversized turn after the first escape ended")


def submit_and_attach(state, owner, key, path, size, workers=1):
    result = parse_json(run_cli(state, "submit", "--key", key, *owner_args(owner),
        "--size", size, "--family", "verify", "--workers", workers,
        "--expected-runtime", "60", "--repo", path, "--worktree", path, "--", "/bin/true"))
    with contextlib.closing(warp_drive.connect(state)) as db:
        with db:
            warp_drive.attach_helper(db, result["request_id"], owner, str(uuid.uuid4()))
    return result["request_id"]


def prepare_reserved_command(state, owner, key, path, marker):
    code = "from pathlib import Path; Path(%r).open('a').write('ran\\n')" % str(marker)
    command = [sys.executable, "-c", code]
    result = parse_json(run_cli(state, "submit", "--key", key, *owner_args(owner),
        "--size", "light", "--family", "verify", "--workers", "1",
        "--expected-runtime", "60", "--repo", path, "--worktree", path,
        "--", *command))
    helper_id = str(uuid.uuid4())
    with contextlib.closing(warp_drive.connect(state)) as db:
        with db:
            _request_id, generation, _status = warp_drive.attach_helper(db, result["request_id"], owner, helper_id)
            db.execute("""UPDATE reservations SET state='reserved',reservation_claim=?,
                claim_helper_id=helper_id,claim_generation=helper_generation,
                granted_at=?,lease_active=1 WHERE id=?""",
                (str(uuid.uuid4()), time.time(), result["request_id"]))
    return result["request_id"], helper_id, generation


def test_claim_and_cancel_launch_interleavings(temp):
    owner = {"harness": "codex", "session": uuid_text(), "surface": uuid_text()}
    state = temp / "claim-race-state"
    run_cli(state, "init")
    worktree = temp / "claim-race-worktree"
    worktree.mkdir()
    marker = temp / "claim-race-executions"
    request_id, helper_a, generation_a = prepare_reserved_command(
        state, owner, "claim-race", worktree, marker)

    selected = threading.Event()
    release = threading.Event()
    claims = []
    errors = []
    original_current_request = warp_drive.current_request

    def pause_first_helper(db, request):
        row = original_current_request(db, request)
        if threading.current_thread().name == "claim-helper-a" and request == request_id:
            selected.set()
            if not release.wait(5):
                raise TimeoutError("controlled launch interleaving timed out")
        return row

    def execute_claim(name, helper_id, generation):
        try:
            with contextlib.closing(warp_drive.connect(state)) as db:
                claim, command, cwd = warp_drive.claim_launch(db, request_id, helper_id, generation)
            subprocess.run(command, cwd=cwd, check=True)
            claims.append((name, claim))
        except Exception as exc:
            errors.append((name, str(exc)))

    def attach_and_execute_b():
        helper_b = str(uuid.uuid4())
        try:
            with contextlib.closing(warp_drive.connect(state)) as db:
                with db:
                    _rid, generation, attach_state = warp_drive.attach_helper(db, request_id, owner, helper_b)
            if attach_state == "monitor-only":
                return
            execute_claim("b", helper_b, generation)
        except Exception as exc:
            errors.append(("b", str(exc)))

    warp_drive.current_request = pause_first_helper
    thread_a = threading.Thread(target=execute_claim, args=("a", helper_a, generation_a),
                                name="claim-helper-a")
    thread_b = threading.Thread(target=attach_and_execute_b, name="claim-helper-b")
    try:
        thread_a.start()
        check(selected.wait(5), "first helper did not reach the controlled claim read")
        thread_b.start()
        time.sleep(0.2)
        release.set()
        thread_a.join(10)
        thread_b.join(10)
    finally:
        release.set()
        warp_drive.current_request = original_current_request
    check(not thread_a.is_alive() and not thread_b.is_alive(), "claim race threads did not finish")
    check(not errors, f"claim interleaving raised unexpected errors: {errors}")
    lines = marker.read_text().splitlines() if marker.exists() else []
    check(len(lines) == 1, f"one reservation launched {len(lines)} times under helper replacement")

    # Race CLI cancellation against a helper that has read but not committed launch intent.
    cancel_state = temp / "cancel-race-state"
    run_cli(cancel_state, "init")
    cancel_path = temp / "cancel-race-worktree"
    cancel_path.mkdir()
    cancel_marker = temp / "cancel-race-executions"
    cancel_id, cancel_helper, cancel_generation = prepare_reserved_command(
        cancel_state, owner, "cancel-race", cancel_path, cancel_marker)
    selected.clear()
    release.clear()
    canceled_errors = []

    def launch_cancellable():
        try:
            with contextlib.closing(warp_drive.connect(cancel_state)) as db:
                claim, command, cwd = warp_drive.claim_launch(db, cancel_id, cancel_helper, cancel_generation)
            subprocess.run(command, cwd=cwd, check=True)
        except Exception as exc:
            canceled_errors.append(str(exc))

    def pause_cancelled_claim(db, request):
        row = original_current_request(db, request)
        if threading.current_thread().name == "cancel-launch-helper" and request == cancel_id:
            selected.set()
            if not release.wait(5):
                raise TimeoutError("controlled cancel interleaving timed out")
        return row

    warp_drive.current_request = pause_cancelled_claim
    launcher = threading.Thread(target=launch_cancellable, name="cancel-launch-helper")
    cancel_process = None
    try:
        launcher.start()
        check(selected.wait(5), "launch helper did not reach the controlled cancel read")
        cancel_command = [sys.executable, str(ROOT / "warp_drive.py"), "--state-dir", str(cancel_state),
                          "cancel", cancel_id]
        cancel_process = subprocess.Popen(cancel_command, text=True,
                                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        time.sleep(0.2)
        release.set()
        launcher.join(10)
        cancel_out, cancel_err = cancel_process.communicate(timeout=10)
    finally:
        release.set()
        warp_drive.current_request = original_current_request
        if cancel_process is not None and cancel_process.poll() is None:
            cancel_process.kill()
            cancel_process.wait(timeout=5)
    check(not launcher.is_alive(), "cancel race helper did not finish")
    check(not canceled_errors, f"cancel race helper failed: {canceled_errors}")
    with contextlib.closing(warp_drive.connect(cancel_state)) as db:
        row = warp_drive.current_request(db, cancel_id)
    cancel_executions = cancel_marker.read_text().splitlines() if cancel_marker.exists() else []
    check(not (row["state"] == "cancelled" and cancel_executions),
          f"cancel committed before launch intent but child still ran: {cancel_out} {cancel_err}")
    check(len(cancel_executions) in (0, 1), "cancel/launch interleaving ran more than one child")

    # If cancellation wins before the launch claim starts, no child can execute.
    zero_state = temp / "cancel-wins-state"
    run_cli(zero_state, "init")
    zero_path = temp / "cancel-wins-worktree"
    zero_path.mkdir()
    zero_marker = temp / "cancel-wins-executions"
    zero_id, zero_helper, zero_generation = prepare_reserved_command(
        zero_state, owner, "cancel-wins", zero_path, zero_marker)
    run_cli(zero_state, "cancel", zero_id)
    with contextlib.closing(warp_drive.connect(zero_state)) as db:
        try:
            warp_drive.claim_launch(db, zero_id, zero_helper, zero_generation)
        except warp_drive.WarpError:
            pass
        else:
            raise AssertionError("launch claim succeeded after cancellation committed")
    check(not zero_marker.exists(), "cancellation that won before launch still ran a child")


def run_fixture_pass(state, busy, cpus=8, permit_grants=True, memory_severity="normal"):
    fixture = {"at": time.time(), "logical_cpus": cpus, "cpu_busy": busy,
               "memory_pressure": memory_severity, "swap_used_mb": 0.0,
               "thermal_state": None, "availability": {"cpu": True,
               "memory_pressure": memory_severity != "unknown", "swap": True,
               "thermal": False}}
    with contextlib.closing(warp_drive.connect(state)) as db:
        with warp_drive.immediate_transaction(db):
            sample = warp_drive.host_sample(db, source="fixture", fixture=fixture)
            result = warp_drive.scheduler_pass(db, sample=sample,
                                               permit_grants=permit_grants)
        return result


def diagnostic_state_signature(state):
    with contextlib.closing(warp_drive.connect(state)) as db:
        return {
            "reservations": [tuple(row) for row in db.execute("""SELECT id,state,eligible_at,priority,
                granted_at,started_at,launch_intent_at,helper_generation,wait_reason
                FROM reservations ORDER BY id""")],
            "settings": [tuple(row) for row in db.execute("SELECT key,value FROM settings ORDER BY key")],
            "events": [tuple(row) for row in db.execute("SELECT id,at,reservation_id,kind,data_json FROM events ORDER BY id")],
            "worktrees": [tuple(row) for row in db.execute("SELECT id,order_position,served_round FROM worktrees ORDER BY id")],
            "host_samples": [tuple(row) for row in db.execute("SELECT at,logical_cpus,cpu_busy,memory_pressure,source FROM host_samples ORDER BY id")],
        }


def read_only_status_and_inspect(state, request_id):
    before = diagnostic_state_signature(state)
    status = parse_json(run_cli(state, "status"))
    inspect = parse_json(run_cli(state, "inspect", request_id))
    after = diagnostic_state_signature(state)
    check(before == after,
          "status or inspect changed a reservation grant, eligibility, priority, setting, sample or event")
    return status, inspect


def test_startup_observation_window(temp):
    state = temp / "startup-window-state"
    run_cli(state, "init")
    owner = {"harness": "codex", "session": uuid_text(), "surface": uuid_text()}
    paths = [temp / f"startup-window-{index}" for index in range(3)]
    ids = []
    for index, path in enumerate(paths):
        path.mkdir()
        ids.append(submit_and_attach(state, owner, f"startup-window-{index}", path, "light"))

    def pass_at(at):
        sample = {"at": at, "logical_cpus": 8, "cpu_busy": 0.80,
                  "memory_pressure": "normal", "swap_used_mb": 0.0,
                  "thermal_state": None, "availability": {"cpu": True,
                  "memory_pressure": True, "swap": True, "thermal": False}}
        with contextlib.closing(warp_drive.connect(state)) as db:
            with warp_drive.immediate_transaction(db):
                warp_drive.host_sample(db, source="fixture", fixture=sample)
                return warp_drive.scheduler_pass(db, sample=sample)

    first_at = time.time()
    first = pass_at(first_at)
    check(first["granted"] == ids[0], "startup window fixture did not grant its first light request")
    second = pass_at(first_at + 2)
    check(second["granted"] is None,
          "a grant was treated as reflected by a sample taken before its startup observation window")
    third = pass_at(first_at + 11)
    check(third["granted"] == ids[1],
          "the startup observation window did not release the prior conservative grant estimate")


def test_incident_reopens_and_batch_owner_canonicalization(temp):
    state = temp / "incident-reopen-state"
    run_cli(state, "init")
    with contextlib.closing(warp_drive.connect(state)) as db:
        with warp_drive.immediate_transaction(db):
            incident_id = warp_drive.record_incident(db, "repeat-condition", {"pass": 1})
            warp_drive.resolve_incident(db, "repeat-condition")
            reopened_id = warp_drive.record_incident(db, "repeat-condition", {"pass": 2})
    check(reopened_id == incident_id, "resolved incident recurrence made a duplicate condition row")
    with contextlib.closing(warp_drive.connect(state)) as db:
        incident = db.execute("SELECT * FROM incidents WHERE condition_key='repeat-condition'").fetchone()
        events = [row["kind"] for row in db.execute("SELECT kind FROM events WHERE kind LIKE 'incident_%'")]
    check(incident["status"] == "open" and json.loads(incident["evidence_json"]) == {"pass": 2},
          "resolved incident did not reopen with the latest evidence")
    check("incident_reopened" in events, "incident recurrence was not recorded as an event")

    # A real CLI scheduler pass must survive resolve followed by the same overdue condition.
    overdue_state = temp / "overdue-recurrence-state"
    run_cli(overdue_state, "init")
    overdue_owner = {"harness": "codex", "session": uuid_text(), "surface": uuid_text()}
    overdue_path = temp / "overdue-recurrence-worktree"
    overdue_path.mkdir()
    overdue_id, overdue_helper, _generation = prepare_reserved_command(
        overdue_state, overdue_owner, "overdue-recurrence", overdue_path,
        temp / "overdue-unused-marker")
    with contextlib.closing(warp_drive.connect(overdue_state)) as db:
        with warp_drive.immediate_transaction(db):
            db.execute("UPDATE reservations SET expected_runtime=1,started_at=?,launch_intent_at=?,heartbeat_at=?,lease_active=1 WHERE id=?",
                       (time.time()-20, time.time()-21, time.time(), overdue_id))
    run_cli(overdue_state, "scheduler", "--once")
    condition = f"runtime-overdue:{overdue_id}"
    with contextlib.closing(warp_drive.connect(overdue_state)) as db:
        first_incident = db.execute("SELECT id FROM incidents WHERE condition_key=? AND status='open'",
                                    (condition,)).fetchone()[0]
    run_cli(overdue_state, "incident", condition, "--resolve")
    run_cli(overdue_state, "scheduler", "--once")
    with contextlib.closing(warp_drive.connect(overdue_state)) as db:
        reopened = db.execute("SELECT id,status FROM incidents WHERE condition_key=?",
                              (condition,)).fetchone()
    check(reopened["id"] == first_incident and reopened["status"] == "open",
          "scheduler failed to reopen a recurring overdue incident through the CLI")

    batch_state = temp / "batch-owner-state"
    run_cli(batch_state, "init")
    worktree = temp / "batch-owner-worktree"
    worktree.mkdir()
    compact_owner = {"harness": "codex", "session": uuid.uuid4().hex,
                     "surface": uuid.uuid4().hex}
    good = request_object("compact-owner", compact_owner, worktree, ["/bin/true"])
    batch_file = temp / "batch-owner.json"
    before = len(parse_json(run_cli(batch_state, "status"))["reservations"])
    bad = dict(good, key="invalid-owner", harness="not-a-harness")
    batch_file.write_text(json.dumps([good, bad]))
    run_cli(batch_state, "batch", "--file", batch_file, ok=False)
    after = len(parse_json(run_cli(batch_state, "status"))["reservations"])
    check(after == before, "invalid batch owner committed some reservations")
    batch_file.write_text(json.dumps([good]))
    created = parse_json(run_cli(batch_state, "batch", "--file", batch_file))["requests"][0]
    canonical_owner = {"harness": "codex", "session": str(uuid.UUID(compact_owner["session"])).upper(),
                       "surface": str(uuid.UUID(compact_owner["surface"])).upper()}
    attached = run_cli(batch_state, "attach", created["request_id"], *owner_args(canonical_owner),
                       "--timeout", "0.1", ok=False, timeout=5)
    check(attached.returncode == 4 and json.loads(attached.stdout)["state"] == "waiting",
          "compact UUID batch owner could not attach with its canonical CLI spelling")


def test_ready_demand_incident_tracks_meaningful_progress(temp):
    state = temp / "ready-demand-incident-state"
    run_cli(state, "init")
    owner = {"harness": "codex", "session": uuid_text(), "surface": uuid_text()}
    shared_path, unrelated_path = temp / "ready-demand-shared", temp / "ready-demand-unrelated"
    shared_path.mkdir()
    unrelated_path.mkdir()
    first_id = submit_and_attach(state, owner, "ready-demand-first", shared_path, "light")
    with contextlib.closing(warp_drive.connect(state)) as db:
        with warp_drive.immediate_transaction(db):
            warp_drive.set_setting(db, "idle_unadmitted_since", time.time()-61)
    first_pass = run_fixture_pass(state, 0.05, permit_grants=False)
    check(first_pass["granted"] is None,
          "incident fixture unexpectedly granted its diagnostic-only held request")
    with contextlib.closing(warp_drive.connect(state)) as db:
        incident = db.execute("SELECT * FROM incidents WHERE condition_key='ready-demand-unadmitted'").fetchone()
        check(incident is not None and incident["status"] == "open" and
              first_id in json.loads(incident["evidence_json"])["ready_request_ids"],
              "a ready, policy-admissible request did not create an exception after the stall window")
        incident_id = incident["id"]
        first_opened_at = incident["opened_at"]

    added_id = submit_and_attach(state, owner, "ready-demand-added", shared_path, "light")
    run_fixture_pass(state, 0.05, permit_grants=False)
    with contextlib.closing(warp_drive.connect(state)) as db:
        incident = db.execute("SELECT * FROM incidents WHERE condition_key='ready-demand-unadmitted'").fetchone()
        events = [row["kind"] for row in db.execute(
            "SELECT kind FROM events WHERE kind LIKE 'incident_%' AND data_json LIKE ?",
            (f"%{incident_id}%",))]
    evidence = json.loads(incident["evidence_json"])
    check(incident["id"] == incident_id and incident["status"] == "open" and
          incident["opened_at"] == first_opened_at and
          set(evidence["ready_request_ids"]) == {first_id, added_id} and
          "incident_observation" in events and "incident_reopened" not in events,
          "changed blocked demand reopened instead of updating its continuing incident")

    unrelated_id = submit_and_attach(state, owner, "ready-demand-unrelated", unrelated_path,
                                     "light")
    actor = os.environ.get("USER") or getpass.getuser() or "operator"
    run_cli(state, "boost", unrelated_id, "--actor", actor,
            "--reason", "verify unrelated progress keeps the stalled requests grouped")
    with contextlib.closing(warp_drive.connect(state)) as db:
        before = warp_drive.get_setting(db, "idle_unadmitted_since")
    unrelated_grant = run_fixture_pass(state, 0.05)
    check(unrelated_grant["granted"] == unrelated_id,
          "boosted unrelated work did not provide the controlled unrelated-progress turn")
    with contextlib.closing(warp_drive.connect(state)) as db:
        incident = db.execute("SELECT * FROM incidents WHERE id=?", (incident_id,)).fetchone()
        after = warp_drive.get_setting(db, "idle_unadmitted_since")
        check(incident["status"] == "open" and before == after,
              "unrelated grant resolved or reset the continuing ready-demand incident")

    first_progress = run_fixture_pass(state, 0.05)
    check(first_progress["granted"] == first_id,
          "first affected ready request did not make progress")
    with contextlib.closing(warp_drive.connect(state)) as db:
        incident = db.execute("SELECT status FROM incidents WHERE id=?", (incident_id,)).fetchone()
        check(incident["status"] == "open",
              "one affected request's progress erased a continuing incident for another blocked request")
    second_progress = run_fixture_pass(state, 0.05)
    check(second_progress["granted"] == added_id,
          "second affected ready request did not make progress")
    with contextlib.closing(warp_drive.connect(state)) as db:
        incident = db.execute("SELECT status FROM incidents WHERE id=?", (incident_id,)).fetchone()
        check(incident["status"] == "resolved",
              "ready-demand incident remained open after its affected requests made progress")


def test_ready_demand_incident_from_production_stall(temp):
    state = temp / "ready-demand-real-stall-state"
    run_cli(state, "init")
    owner = {"harness": "codex", "session": uuid_text(), "surface": uuid_text()}
    worktree = temp / "ready-demand-real-stall-worktree"
    worktree.mkdir()
    request_id = submit_and_attach(state, owner, "ready-demand-real-stall", worktree, "heavy", 1)
    with contextlib.closing(warp_drive.connect(state)) as db:
        with warp_drive.immediate_transaction(db):
            warp_drive.set_setting(db, "last_heavy_grant", time.time()+120)
            warp_drive.set_setting(db, "idle_unadmitted_since", time.time()-61)
    stalled = run_fixture_pass(state, 0.05)
    check(stalled["granted"] is None,
          "future-dated heavy pacing did not produce the controlled scheduler stall")
    with contextlib.closing(warp_drive.connect(state)) as db:
        incident = db.execute("SELECT * FROM incidents WHERE condition_key='ready-demand-unadmitted'").fetchone()
        evidence = json.loads(incident["evidence_json"]) if incident else {}
        check(incident is not None and incident["status"] == "open" and
              request_id in evidence.get("ready_request_ids", []) and
              evidence.get("waiting_reasons", {}).get(request_id) ==
                  "heavy startup observation interval",
              "a real scheduler pass with idle headroom did not report its persistent startup stall")
        with warp_drive.immediate_transaction(db):
            warp_drive.set_setting(db, "last_heavy_grant", time.time()-10)
    recovered = run_fixture_pass(state, 0.05)
    check(recovered["granted"] == request_id,
          "the real-stall fixture did not admit its request when the pacing anomaly cleared")
    with contextlib.closing(warp_drive.connect(state)) as db:
        check(db.execute("SELECT status FROM incidents WHERE condition_key='ready-demand-unadmitted'").fetchone()[0] ==
              "resolved", "real-stall incident did not resolve after its affected request progressed")


def test_transfer_credit_watcher_dedup_and_child_busy_retry(temp):
    state = temp / "transfer-credit-state"
    run_cli(state, "init")
    owner = {"harness": "codex", "session": uuid_text(), "surface": uuid_text()}
    new_owner = {"harness": "claude", "session": uuid_text(), "surface": uuid_text()}
    transfer_path = temp / "transfer-credit-worktree"
    transfer_path.mkdir()
    transfer_id = submit_and_attach(state, owner, "transfer-credit", transfer_path, "light")
    run_fixture_pass(state, 0.05)
    with contextlib.closing(warp_drive.connect(state)) as db:
        with warp_drive.immediate_transaction(db):
            old_eligibility = time.time()-50
            db.execute("UPDATE reservations SET credit_seconds=7,eligible_at=?,credit_started_at=?,heartbeat_at=? WHERE id=?",
                       (old_eligibility, old_eligibility, time.time(), transfer_id))
    run_cli(state, "transfer", transfer_id, *owner_args(new_owner),
            "--from-session", owner["session"], "--reason", "verify retained credit")
    with contextlib.closing(warp_drive.connect(state)) as db:
        row = warp_drive.current_request(db, transfer_id)
        check(row["credit_seconds"] >= 55 and row["credit_started_at"] is None,
              "transfer requeue discarded earned pre-grant waiting credit")

    # Unattached batch rows and stale waiting owners are ordinary ineligibility, not duplicate incidents.
    watcher_state = temp / "watcher-state"
    run_cli(watcher_state, "init")
    watcher_path = temp / "watcher-worktree"
    watcher_path.mkdir()
    unattached_path = temp / "unattached-worktree"
    unattached_path.mkdir()
    watcher_id = submit_and_attach(watcher_state, owner, "stale-watcher", watcher_path, "light")
    unattached_id = parse_json(run_cli(watcher_state, "submit", "--key", "unattached-batch-member",
        *owner_args(owner), "--size", "light", "--family", "verify", "--workers", "1",
        "--expected-runtime", "30", "--repo", unattached_path, "--worktree", unattached_path,
        "--", sys.executable, "-c", "pass"))["request_id"]
    with contextlib.closing(warp_drive.connect(watcher_state)) as db:
        with warp_drive.immediate_transaction(db):
            db.execute("UPDATE reservations SET heartbeat_at=? WHERE id=?", (time.time()-60, watcher_id))
            db.execute("UPDATE reservations SET created_at=? WHERE id=?", (time.time()-60, unattached_id))
            warp_drive.monitor_reservations(db)
            warp_drive.monitor_reservations(db)
        incidents = db.execute("SELECT condition_key FROM incidents").fetchall()
    check(not incidents, "ordinary stale waiting helper created duplicate watcher incidents")

    # A known child continues through transient SQLite busy errors and records its exit exactly once.
    busy_state = temp / "busy-helper-state"
    run_cli(busy_state, "init")
    busy_path = temp / "busy-helper-worktree"
    busy_path.mkdir()
    started = temp / "busy-child-started"
    code = ("from pathlib import Path; import time; "
            f"Path({str(started)!r}).touch(); time.sleep(2.5)")
    busy_id = parse_json(run_cli(busy_state, "submit", "--key", "busy-child", *owner_args(owner),
        "--size", "light", "--family", "verify", "--workers", "1", "--expected-runtime", "30",
        "--repo", busy_path, "--worktree", busy_path, "--", sys.executable, "-c", code))["request_id"]
    with contextlib.closing(warp_drive.connect(busy_state)) as db:
        with warp_drive.immediate_transaction(db):
            warp_drive.attach_helper(db, busy_id, owner, str(uuid.uuid4()))
            sample = {"at": time.time(), "logical_cpus": 8, "cpu_busy": 0.05,
                      "memory_pressure": "normal", "swap_used_mb": 0.0,
                      "thermal_state": None, "availability": {"cpu": True,
                      "memory_pressure": True, "swap": True, "thermal": False}}
            warp_drive.host_sample(db, source="fixture", fixture=sample)
            check(warp_drive.scheduler_pass(db, sample=sample)["granted"] == busy_id,
                  "busy helper fixture was not granted")

    locker = warp_drive.connect(busy_state)
    original_sqlite_connect = warp_drive.sqlite3.connect
    def short_timeout_connect(path, timeout=10, *args, **kwargs):
        kwargs.pop("timeout", None)
        return original_sqlite_connect(path, timeout=0.05, *args, **kwargs)
    warp_drive.sqlite3.connect = short_timeout_connect
    results = []
    errors = []
    def run_known_child():
        try:
            results.append(warp_drive.run_helper(busy_state, busy_id, owner, timeout=10))
        except Exception as exc:
            errors.append(str(exc))
    helper_thread = threading.Thread(target=run_known_child, name="busy-helper-child")
    try:
        helper_thread.start()
        deadline = time.time() + 10
        while time.time() < deadline and not started.exists():
            if not helper_thread.is_alive():
                break
            time.sleep(0.02)
        check(started.exists(), "known child did not reach its running state")
        locker.execute("BEGIN IMMEDIATE")
        time.sleep(0.35)
        locker.commit()
        helper_thread.join(10)
    finally:
        if locker.in_transaction:
            locker.rollback()
        locker.close()
        warp_drive.sqlite3.connect = original_sqlite_connect
    check(not helper_thread.is_alive() and not errors,
          f"helper did not retry transient database busy while child ran: {errors}")
    check(results and results[0]["state"] == "finished" and results[0]["exit_code"] == 0,
          f"helper lost child completion after transient SQLite busy: {results}")

    # Foreground attach reports the product command's actual nonzero status.
    exit_state = temp / "exit-code-state"
    run_cli(exit_state, "init")
    exit_path = temp / "exit-code-worktree"
    exit_path.mkdir()
    failed_id = parse_json(run_cli(exit_state, "submit", "--key", "failed-child", *owner_args(owner),
        "--size", "light", "--family", "verify", "--workers", "1", "--expected-runtime", "30",
        "--repo", exit_path, "--worktree", exit_path, "--", sys.executable, "-c",
        "raise SystemExit(1)"))["request_id"]
    with contextlib.closing(warp_drive.connect(exit_state)) as db:
        with warp_drive.immediate_transaction(db):
            warp_drive.attach_helper(db, failed_id, owner, str(uuid.uuid4()))
    run_fixture_pass(exit_state, 0.05)
    failed = run_cli(exit_state, "attach", failed_id, *owner_args(owner),
                     ok=False, timeout=15)
    check(failed.returncode == 1 and json.loads(failed.stdout)["exit_code"] == 1,
          "foreground attach hid the product command's failing exit status")


def test_scheduler_fair_aged_worktree_and_idle_signal(temp):
    owner = {"harness": "codex", "session": uuid_text(), "surface": uuid_text()}

    # Fitting work gets its ordinary worktree turn before the old target is protected.
    state = temp / "aged-protection-state"
    run_cli(state, "init")
    aged_path, fitting_path, light_path, managed_path = [temp / name for name in
        ("aged-protection-target", "aged-protection-peer", "aged-protection-light",
         "aged-protection-managed")]
    for path in (aged_path, fitting_path, light_path, managed_path):
        path.mkdir()
    aged_id = submit_and_attach(state, owner, "aged-protection-large", aged_path, "heavy", 10)
    fitting_one = submit_and_attach(state, owner, "aged-protection-fitting-one",
                                    fitting_path, "heavy", 1)
    fitting_two = submit_and_attach(state, owner, "aged-protection-fitting-two",
                                    fitting_path, "heavy", 1)
    light_id = submit_and_attach(state, owner, "aged-protection-light", light_path, "light")
    managed_id = submit_and_attach(state, owner, "aged-protection-managed", managed_path,
                                   "heavy", 1)
    sample_at = time.time()
    with contextlib.closing(warp_drive.connect(state)) as db:
        with warp_drive.immediate_transaction(db):
            db.execute("UPDATE reservations SET credit_seconds=300,credit_started_at=NULL WHERE id=?",
                       (aged_id,))
            db.execute("UPDATE reservations SET state='reserved',lease_active=1,granted_at=?,started_at=?,reservation_claim='managed' WHERE id=?",
                       (sample_at-30, sample_at-20, managed_id))
    first = run_fixture_pass(state, 0.50, cpus=18)
    check(first["granted"] == fitting_one and first["protected_target_id"] is None,
          "aged work blocked a fitting worktree before its ordinary turn")
    second = run_fixture_pass(state, 0.50, cpus=18)
    check(second["granted"] == light_id,
          "light allowance stopped moving while another worktree received its turn")
    with contextlib.closing(warp_drive.connect(state)) as db:
        with warp_drive.immediate_transaction(db):
            warp_drive.set_setting(db, "last_heavy_grant", time.time()-10)
            db.execute("UPDATE reservations SET started_at=?,granted_at=? WHERE id IN (?,?)",
                       (time.time()-20, time.time()-30, fitting_one, light_id))
    third = run_fixture_pass(state, 0.50, cpus=18)
    check(third["granted"] is None and third["protected_target_id"] == aged_id,
          "aged worktree was not protected after fitting peers received their turns")
    late_fitting_path = temp / "aged-protection-late-fitting"
    late_fitting_path.mkdir()
    late_fitting = submit_and_attach(state, owner, "aged-protection-late-fitting",
                                     late_fitting_path, "heavy", 1)
    with contextlib.closing(warp_drive.connect(state)) as db:
        check(warp_drive.get_setting(db, "current_round") == 1,
              "protected target lost its current turn to a capacity-skip round advance")
        check(warp_drive.current_request(db, fitting_two)["wait_reason"] ==
              f"heavy backfill held for aged request {aged_id}",
              "a fitting served heavy request did not identify the protected target")
        diagnostics = warp_drive.status_data(db)["admission"]
        target_candidate = next(item for item in diagnostics["candidates"]
                                if item["request_id"] == aged_id)
        fitting_candidate = next(item for item in diagnostics["candidates"]
                                 if item["request_id"] == fitting_two)
        late_candidate = next(item for item in diagnostics["candidates"]
                              if item["request_id"] == late_fitting)
        check(diagnostics["protected_target_id"] == aged_id and
              target_candidate["estimated_cores"] > fitting_candidate["estimated_cores"] and
              fitting_candidate["blocking_target_id"] == aged_id and
              "heavy backfill held" in fitting_candidate["blocking_reason"] and
              diagnostics["observed_cpu_cores"] >= 0 and
              diagnostics["projected_cores"] >= diagnostics["observed_cpu_cores"],
              "status omitted the measured demand, candidate size or protected blocking target")
        status, inspect = read_only_status_and_inspect(state, fitting_two)
        turns = status["admission"]["round_context"]
        fitting_turn = next(item for item in turns["worktrees"]
                            if item["worktree_id"] == fitting_candidate["worktree_id"])
        check(turns["current_round"] == 1 and
              turns["selection_round_if_scheduler_runs_now"] == 1 and
              fitting_turn["manual_order_position"] == fitting_candidate["manual_order_position"] and
              fitting_turn["served_round"] == fitting_candidate["served_round"] and
              fitting_candidate["diagnostic_blocker"] == {
                  "kind": "protected_backfill_target", "request_ids": [aged_id]} and
              late_candidate["diagnostic_blocker"] == {
                  "kind": "protected_backfill_target", "request_ids": [aged_id]} and
              not inspect["admission"]["request_context"]["eligible_this_selection_round"],
              "status used a stale wait reason instead of the live protected target or omitted turn context")
        with warp_drive.immediate_transaction(db):
            db.execute("UPDATE reservations SET state='finished',outcome='succeeded',exit_code=0,lease_active=0,ended_at=? WHERE id IN (?,?,?)",
                       (time.time(), managed_id, fitting_one, light_id))
            warp_drive.set_setting(db, "last_heavy_grant", time.time()-10)
    escape = run_fixture_pass(state, 0.20, cpus=18)
    check(escape["granted"] == aged_id,
          "protected aged heavy work did not receive its escape after active work finished")

    # An aged request that cannot use its escape must not idle the host while smaller work fits.
    unmanaged_state = temp / "aged-unmanaged-headroom-state"
    run_cli(unmanaged_state, "init")
    large_path, small_path = temp / "aged-unmanaged-large", temp / "aged-unmanaged-small"
    large_path.mkdir()
    small_path.mkdir()
    large_id = submit_and_attach(unmanaged_state, owner, "aged-unmanaged-large", large_path,
                                 "heavy", 10)
    small_id = submit_and_attach(unmanaged_state, owner, "aged-unmanaged-fitting", small_path,
                                 "heavy", 1)
    with contextlib.closing(warp_drive.connect(unmanaged_state)) as db:
        with warp_drive.immediate_transaction(db):
            db.execute("UPDATE reservations SET credit_seconds=130,credit_started_at=NULL WHERE id=?",
                       (large_id,))
    busy_but_fitting = run_fixture_pass(unmanaged_state, 0.60, cpus=18)
    check(busy_but_fitting["granted"] == small_id and
          busy_but_fitting["protected_target_id"] is None,
          "aged work with insufficient observed escape headroom idled a fitting smaller request")
    status, inspect = read_only_status_and_inspect(unmanaged_state, large_id)
    large_candidate = next(item for item in status["admission"]["candidates"]
                           if item["request_id"] == large_id)
    check(large_candidate["diagnostic_blocker"] == {"kind": "host_capacity", "request_ids": []} and
          status["admission"]["active_aged_escape_request_ids"] == [] and
          status["admission"]["host_constraints"]["active_managed_contributors"][0]["request_id"] == small_id and
          status["admission"]["host_constraints"]["attribution_note"] and
          inspect["admission"]["request_context"]["eligible_now"],
          "capacity diagnostics invented a causal job or omitted unmanaged host load context")
    with contextlib.closing(warp_drive.connect(unmanaged_state)) as db:
        with warp_drive.immediate_transaction(db):
            db.execute("UPDATE host_samples SET memory_pressure='warning'")
    pressured, pressured_inspect = read_only_status_and_inspect(unmanaged_state, large_id)
    pressured_candidate = next(item for item in pressured["admission"]["candidates"]
                               if item["request_id"] == large_id)
    check(pressured_candidate["diagnostic_blocker"] == {
              "kind": "memory_pressure", "severity": "warning", "request_ids": []} and
          pressured["admission"]["host_constraints"]["memory_pressure_restricts_admission"] and
          pressured["admission"]["memory_pressure"] == "warning" and
          pressured_inspect["admission"]["request_context"]["eligible_now"],
          "memory-pressure diagnostics did not separate the host constraint from causal jobs")
    with contextlib.closing(warp_drive.connect(unmanaged_state)) as db:
        with warp_drive.immediate_transaction(db):
            db.execute("UPDATE host_samples SET at=?", (time.time()-10,))
    stale_sample, stale_inspect = read_only_status_and_inspect(unmanaged_state, large_id)
    stale_candidate = next(item for item in stale_sample["admission"]["candidates"]
                           if item["request_id"] == large_id)
    check(stale_candidate["diagnostic_blocker"] == {"kind": "host_sample", "request_ids": []} and
          stale_sample["admission"]["host_constraints"]["sample_state"] == "stale" and
          stale_inspect["admission"]["request_context"]["eligible_now"],
          "stale-sample diagnostics did not identify the host constraint without assigning a job")

    # A reflected heavy command with low measured CPU does not veto the existing aged escape.
    reflected_state = temp / "aged-reflected-active-heavy-state"
    run_cli(reflected_state, "init")
    target_path, active_path = temp / "aged-reflected-target", temp / "aged-reflected-active"
    target_path.mkdir()
    active_path.mkdir()
    reflected_target = submit_and_attach(reflected_state, owner, "aged-reflected-target",
                                        target_path, "heavy", 10)
    reflected_active = submit_and_attach(reflected_state, owner, "aged-reflected-active",
                                         active_path, "heavy", 1)
    sample_at = time.time()
    with contextlib.closing(warp_drive.connect(reflected_state)) as db:
        with warp_drive.immediate_transaction(db):
            db.execute("UPDATE reservations SET credit_seconds=130,credit_started_at=NULL WHERE id=?",
                       (reflected_target,))
            db.execute("UPDATE reservations SET state='reserved',lease_active=1,granted_at=?,started_at=?,reservation_claim='reflected-active' WHERE id=?",
                       (sample_at-30, sample_at-20, reflected_active))
    low_load_escape = run_fixture_pass(reflected_state, 0.26, cpus=18)
    check(low_load_escape["granted"] == reflected_target,
          "a reflected active heavy command vetoed the aged escape despite low observed CPU")
    with contextlib.closing(warp_drive.connect(reflected_state)) as db:
        check(warp_drive.current_request(db, reflected_active)["state"] == "reserved",
              "aged observed-headroom escape disturbed an already-running heavy command")

    # Active service in the target worktree is not a reason to protect its next request.
    same_tree_state = temp / "aged-same-worktree-active-state"
    run_cli(same_tree_state, "init")
    same_path, other_path = temp / "aged-same-worktree", temp / "aged-same-worktree-peer"
    same_path.mkdir()
    other_path.mkdir()
    same_active = submit_and_attach(same_tree_state, owner, "aged-same-active", same_path,
                                    "heavy", 1)
    same_target = submit_and_attach(same_tree_state, owner, "aged-same-target", same_path,
                                    "heavy", 10)
    same_peer = submit_and_attach(same_tree_state, owner, "aged-same-peer", other_path,
                                  "heavy", 1)
    sample_at = time.time()
    with contextlib.closing(warp_drive.connect(same_tree_state)) as db:
        with warp_drive.immediate_transaction(db):
            db.execute("UPDATE reservations SET credit_seconds=130,credit_started_at=NULL WHERE id=?",
                       (same_target,))
            db.execute("UPDATE reservations SET state='reserved',lease_active=1,granted_at=?,started_at=?,reservation_claim='same-tree-active' WHERE id=?",
                       (sample_at-30, sample_at-20, same_active))
    same_tree_result = run_fixture_pass(same_tree_state, 0.60, cpus=18)
    check(same_tree_result["granted"] == same_peer and
          same_tree_result["protected_target_id"] is None,
          "queued work behind an active same-worktree request created an aged protection pause")

    # One active light command may finish before an aged oversized turn, without light backfill refilling its slot.
    light_drain_state = temp / "aged-light-backfill-state"
    run_cli(light_drain_state, "init")
    target_path, active_light_path, queued_light_path, late_light_path = [temp / name for name in
        ("aged-light-target", "aged-light-active", "aged-light-queued", "aged-light-late")]
    for path in (target_path, active_light_path, queued_light_path, late_light_path):
        path.mkdir()
    light_target = submit_and_attach(light_drain_state, owner, "aged-light-target", target_path,
                                     "heavy", 10)
    active_light = submit_and_attach(light_drain_state, owner, "aged-light-active",
                                     active_light_path, "light", 8)
    queued_light = submit_and_attach(light_drain_state, owner, "aged-light-queued",
                                     queued_light_path, "light")
    sample_at = time.time()
    with contextlib.closing(warp_drive.connect(light_drain_state)) as db:
        with warp_drive.immediate_transaction(db):
            db.execute("UPDATE reservations SET credit_seconds=130,credit_started_at=NULL WHERE id=?",
                       (light_target,))
            db.execute("UPDATE worktrees SET served_round=1 WHERE id=(SELECT worktree_id FROM reservations WHERE id=?)",
                       (queued_light,))
            db.execute("UPDATE reservations SET state='reserved',lease_active=1,granted_at=?,started_at=?,reservation_claim='active-light' WHERE id=?",
                       (sample_at-30, sample_at-20, active_light))
    light_protected = run_fixture_pass(light_drain_state, 0.50, cpus=18)
    check(light_protected["granted"] is None and
          light_protected["protected_target_id"] == light_target,
          "aged heavy work did not protect its escape from repeated light backfill")
    with contextlib.closing(warp_drive.connect(light_drain_state)) as db:
        check(warp_drive.current_request(db, queued_light)["wait_reason"] ==
              f"light backfill held for aged request {light_target} while light work is active",
              "light backfill was not bounded while an active light job could finish")
    status, inspect = read_only_status_and_inspect(light_drain_state, queued_light)
    queued_light_candidate = next(item for item in status["admission"]["candidates"]
                                  if item["request_id"] == queued_light)
    check(queued_light_candidate["diagnostic_blocker"] == {
              "kind": "protected_backfill_target", "request_ids": [light_target]} and
          inspect["admission"]["request_context"]["eligible_now"] and
          status["admission"]["host_constraints"]["active_managed_contributors"][0]["request_id"] == active_light,
          "status did not report the live protected target and active-light backfill guard")
    late_light = submit_and_attach(light_drain_state, owner, "aged-light-late",
                                   late_light_path, "light")
    continued = run_fixture_pass(light_drain_state, 0.60, cpus=18)
    check(continued["granted"] is None and continued["protected_target_id"] == light_target,
          "a replenished light queue erased the protected aged turn while its light job remained active")
    with contextlib.closing(warp_drive.connect(light_drain_state)) as db:
        check(warp_drive.current_request(db, late_light)["wait_reason"] ==
              f"light backfill held for aged request {light_target} while light work is active",
              "new light backfill bypassed the protected turn during active light work")
    with contextlib.closing(warp_drive.connect(light_drain_state)) as db:
        with warp_drive.immediate_transaction(db):
            db.execute("UPDATE reservations SET state='finished',outcome='succeeded',exit_code=0,lease_active=0,ended_at=? WHERE id=?",
                       (time.time(), active_light))
    light_release = run_fixture_pass(light_drain_state, 0.15, cpus=18)
    check(light_release["granted"] == light_target,
          "a finished light job did not yield its measured headroom to the aged oversized request")

    # Protected-target choice keeps its earned-credit ordering ahead of generic service-round order.
    multiple_state = temp / "multiple-aged-targets-state"
    run_cli(multiple_state, "init")
    old_path, next_path, active_path = [temp / name for name in
        ("multiple-aged-old", "multiple-aged-next", "multiple-aged-active")]
    for path in (old_path, next_path, active_path):
        path.mkdir()
    old_id = submit_and_attach(multiple_state, owner, "multiple-aged-old", old_path,
                               "heavy", 10)
    next_id = submit_and_attach(multiple_state, owner, "multiple-aged-next", next_path,
                                "heavy", 10)
    active_id = submit_and_attach(multiple_state, owner, "multiple-aged-active", active_path,
                                  "heavy", 1)
    sample_at = time.time()
    with contextlib.closing(warp_drive.connect(multiple_state)) as db:
        with warp_drive.immediate_transaction(db):
            warp_drive.set_setting(db, "current_round", 10)
            db.execute("UPDATE worktrees SET served_round=5 WHERE id=(SELECT worktree_id FROM reservations WHERE id=?)",
                       (old_id,))
            db.execute("UPDATE worktrees SET served_round=3 WHERE id=(SELECT worktree_id FROM reservations WHERE id=?)",
                       (next_id,))
            db.execute("UPDATE reservations SET credit_seconds=300,credit_started_at=NULL WHERE id=?",
                       (old_id,))
            db.execute("UPDATE reservations SET credit_seconds=180,credit_started_at=NULL WHERE id=?",
                       (next_id,))
            db.execute("UPDATE reservations SET state='reserved',lease_active=1,granted_at=?,started_at=?,reservation_claim='multiple-aged-active' WHERE id=?",
                       (sample_at-30, sample_at-20, active_id))
    blocked = run_fixture_pass(multiple_state, 0.50, cpus=18)
    check(blocked["granted"] is None and blocked["protected_target_id"] == old_id,
          "protected-target selection stopped honoring earned credit when service rounds differ")
    with contextlib.closing(warp_drive.connect(multiple_state)) as db:
        with warp_drive.immediate_transaction(db):
            db.execute("UPDATE reservations SET state='finished',outcome='succeeded',exit_code=0,lease_active=0,ended_at=? WHERE id=?",
                       (time.time(), active_id))
            warp_drive.set_setting(db, "last_heavy_grant", time.time()-10)
    first_escape = run_fixture_pass(multiple_state, 0.05, cpus=18)
    check(first_escape["granted"] == old_id,
          "oldest aged target did not escape ahead of a second oversized waiter")
    with contextlib.closing(warp_drive.connect(multiple_state)) as db:
        with warp_drive.immediate_transaction(db):
            db.execute("UPDATE reservations SET state='finished',outcome='succeeded',exit_code=0,lease_active=0,ended_at=? WHERE id=?",
                       (time.time(), old_id))
            warp_drive.set_setting(db, "last_heavy_grant", time.time()-10)
    second_escape = run_fixture_pass(multiple_state, 0.05, cpus=18)
    check(second_escape["granted"] == next_id,
          "second aged target remained blocked after the first oversized turn completed")

    # Held, cancelled and stale targets release only their computed protection.
    for mode in ("stale", "hold", "cancel"):
        release_state = temp / f"aged-target-release-{mode}"
        run_cli(release_state, "init")
        target_path, peer_path, active_path = [temp / f"aged-release-{mode}-{name}"
                                               for name in ("target", "peer", "active")]
        for path in (target_path, peer_path, active_path):
            path.mkdir()
        target_id = submit_and_attach(release_state, owner, f"aged-release-{mode}-target",
                                      target_path, "heavy", 10)
        peer_id = submit_and_attach(release_state, owner, f"aged-release-{mode}-peer",
                                    peer_path, "heavy", 1)
        active_id = submit_and_attach(release_state, owner, f"aged-release-{mode}-active",
                                      active_path, "heavy", 1)
        release_at = time.time()
        with contextlib.closing(warp_drive.connect(release_state)) as db:
            with warp_drive.immediate_transaction(db):
                db.execute("UPDATE reservations SET credit_seconds=130,credit_started_at=NULL WHERE id=?",
                           (target_id,))
                db.execute("UPDATE worktrees SET served_round=1 WHERE id=(SELECT worktree_id FROM reservations WHERE id=?)",
                           (peer_id,))
                db.execute("UPDATE reservations SET state='reserved',lease_active=1,granted_at=?,started_at=?,reservation_claim='release-active' WHERE id=?",
                           (release_at-30, release_at-20, active_id))
        protected = run_fixture_pass(release_state, 0.50, cpus=18)
        check(protected["protected_target_id"] == target_id,
              f"aged {mode} target did not establish protection before release")
        if mode == "cancel":
            run_cli(release_state, "cancel", target_id)
        elif mode == "hold":
            run_cli(release_state, "delay", target_id, "--hold")
        else:
            with contextlib.closing(warp_drive.connect(release_state)) as db:
                with warp_drive.immediate_transaction(db):
                    db.execute("UPDATE reservations SET heartbeat_at=? WHERE id=?",
                               (time.time()-60, target_id))
        resumed = run_fixture_pass(release_state, 0.05, cpus=18)
        check(resumed["granted"] == peer_id and resumed["protected_target_id"] is None,
              f"aged {mode} target kept protecting the queue after becoming ineligible")
        status, inspect = read_only_status_and_inspect(release_state, target_id)
        context = inspect["admission"]["request_context"]
        check(status["admission"]["protected_target_id"] is None and
              not context["eligible_now"] and context["not_eligible_reason"] and
              all(target_id not in (item["diagnostic_blocker"] or {}).get("request_ids", [])
                  for item in status["admission"]["candidates"]),
              f"{mode} inspect retained a stale blocker ID or claimed current eligibility")

    # Preserve the existing capacity-skip round advance for unrelated unfit work.
    round_state = temp / "round-skip-state"
    run_cli(round_state, "init")
    heavy_path, light_path = temp / "round-skip-heavy", temp / "round-skip-light"
    heavy_path.mkdir()
    light_path.mkdir()
    heavy_id = submit_and_attach(round_state, owner, "round-skip-heavy", heavy_path,
                                 "heavy", 1)
    light_one = submit_and_attach(round_state, owner, "round-skip-light-one", light_path,
                                  "light", 1)
    light_two = submit_and_attach(round_state, owner, "round-skip-light-two", light_path,
                                  "light", 1)
    first_round = run_fixture_pass(round_state, 0.80, cpus=8)
    check(first_round["granted"] == light_one,
          "first responsive light worktree turn was blocked by unfit heavy demand")
    with contextlib.closing(warp_drive.connect(round_state)) as db:
        with warp_drive.immediate_transaction(db):
            db.execute("UPDATE reservations SET state='finished',outcome='succeeded',exit_code=0,lease_active=0,ended_at=? WHERE id=?",
                       (time.time(), light_one))
            db.execute("UPDATE host_samples SET at=? WHERE source='fixture'", (time.time()-31,))
    next_round = run_fixture_pass(round_state, 0.50, cpus=8)
    check(next_round["granted"] == light_two,
          "capacity-blocked heavy work prevented the existing round skip from serving ready light work")
    with contextlib.closing(warp_drive.connect(round_state)) as db:
        check(warp_drive.get_setting(db, "current_round") == 2,
              "capacity skip stopped advancing the existing worktree round")
        check(db.execute("SELECT 1 FROM events WHERE kind='round_advanced_after_capacity_skip'").fetchone(),
              "capacity skip did not retain its existing decision event")
        check(warp_drive.current_request(db, heavy_id)["state"] == "waiting",
              "unfit heavy work changed state during the light round skip")
    status, inspect = read_only_status_and_inspect(round_state, heavy_id)
    round_context = status["admission"]["round_context"]
    heavy_candidate = next(item for item in status["admission"]["candidates"]
                           if item["request_id"] == heavy_id)
    check(round_context["current_round"] == 2 and
          heavy_candidate["served_round"] == 0 and
          heavy_candidate["manual_order_position"] == 0 and
          inspect["admission"]["request_context"]["eligible_this_selection_round"],
          "diagnostics omitted current-round eligibility or manual worktree order")
    served_peer = submit_and_attach(round_state, owner, "round-skip-light-three", light_path,
                                    "light", 1)
    status, inspect = read_only_status_and_inspect(round_state, served_peer)
    served_candidate = next(item for item in status["admission"]["candidates"]
                            if item["request_id"] == served_peer)
    check(served_candidate["blocking_reason"] == "worktree already received its turn this round" and
          served_candidate["diagnostic_blocker"] == {"kind": "worktree_round", "request_ids": []} and
          not inspect["admission"]["request_context"]["eligible_this_selection_round"],
          "diagnostic blocker reported an underlying CPU result instead of the current worktree-round gate")

    # Full CPU load remains ordinary saturation, not an idle-with-headroom incident.
    busy_state = temp / "busy-ready-state"
    run_cli(busy_state, "init")
    busy_path = temp / "busy-ready-worktree"
    busy_path.mkdir()
    busy_id = submit_and_attach(busy_state, owner, "busy-ready-light", busy_path, "light")
    with contextlib.closing(warp_drive.connect(busy_state)) as db:
        with warp_drive.immediate_transaction(db):
            warp_drive.set_setting(db, "idle_unadmitted_since", time.time()-61)
    busy_result = run_fixture_pass(busy_state, 1.0, cpus=8)
    check(busy_result["granted"] is None, "fully busy CPU unexpectedly admitted work")
    with contextlib.closing(warp_drive.connect(busy_state)) as db:
        check(db.execute("SELECT 1 FROM incidents WHERE condition_key='ready-demand-unadmitted' AND status='open'").fetchone() is None,
              f"fully busy host generated an idle incident for {busy_id}")


def test_protected_target_survives_mean_settling(temp):
    state = temp / "protected-mean-settling-state"
    run_cli(state, "init")
    owner = {"harness": "codex", "session": uuid_text(), "surface": uuid_text()}
    target_path, active_path, peer_path, first_light_path, refill_light_path = [temp / name for name in
        ("settling-target", "settling-active-heavy", "settling-heavy-peer",
         "settling-first-light", "settling-refill-light")]
    for path in (target_path, active_path, peer_path, first_light_path, refill_light_path):
        path.mkdir()
    target = submit_and_attach(state, owner, "settling-large", target_path, "heavy", 10)
    active = submit_and_attach(state, owner, "settling-active", active_path, "heavy", 3)
    peer = submit_and_attach(state, owner, "settling-peer", peer_path, "heavy", 1)
    first_light = submit_and_attach(state, owner, "settling-light-first", first_light_path, "light", 1)
    refill_light = submit_and_attach(state, owner, "settling-light-refill", refill_light_path, "light", 1)
    sample_at = time.time()
    with contextlib.closing(warp_drive.connect(state)) as db:
        with warp_drive.immediate_transaction(db):
            db.execute("UPDATE reservations SET credit_seconds=300,credit_started_at=NULL WHERE id=?",
                       (target,))
            for identifier in (peer, first_light, refill_light):
                db.execute("UPDATE worktrees SET served_round=1 WHERE id=(SELECT worktree_id FROM reservations WHERE id=?)",
                           (identifier,))
            db.execute("""UPDATE reservations SET state='reserved',lease_active=1,
                reservation_claim='settling-active',granted_at=?,started_at=? WHERE id=?""",
                (sample_at-30, sample_at-20, active))
            warp_drive.set_setting(db, "last_heavy_grant", sample_at-30)
            for offset in range(15):
                warp_drive.host_sample(db, source="fixture", fixture={
                    "at": sample_at - 2*offset, "logical_cpus": 18, "cpu_busy": 0.75,
                    "memory_pressure": "normal"})
    protected = run_fixture_pass(state, 0.75, cpus=18)
    with contextlib.closing(warp_drive.connect(state)) as db:
        protected_id = warp_drive.get_setting(db, "protected_turn_request_id")
    check(protected["protected_target_id"] == target and protected_id == target,
          "aged target did not retain one explicit protected-turn ID during managed drain")
    with contextlib.closing(warp_drive.connect(state)) as db:
        check(warp_drive.current_request(db, peer)["wait_reason"] ==
              f"heavy backfill held for aged request {target}",
              "heavy backfill did not identify the selected live protected target")
        check(warp_drive.current_request(db, first_light)["state"] == "reserved",
              "bounded light work did not progress during the protected drain")
        with warp_drive.immediate_transaction(db):
            db.execute("UPDATE reservations SET state='finished',outcome='succeeded',exit_code=0,lease_active=0,ended_at=? WHERE id IN (?,?)",
                       (time.time(), active, first_light))

    # The latest sample is below half budget, but old high samples keep the 30-second mean elevated.
    settling = run_fixture_pass(state, 8/18, cpus=18)
    check(settling["granted"] is None and settling["protected_target_id"] == target and
          settling["cpu_30s_mean"] * 18 > 8.05,
          "the protected turn was lost during the finite post-completion CPU-mean window")
    with contextlib.closing(warp_drive.connect(state)) as db:
        check(warp_drive.current_request(db, refill_light)["wait_reason"] ==
              f"light backfill held for aged request {target} while the observed CPU window settles",
              "a replacement light request refilled the slot while the existing CPU mean settled")
    still_settling = run_fixture_pass(state, 8/18, cpus=18)
    check(still_settling["granted"] is None and still_settling["protected_target_id"] == target,
          "light backfill repeatedly refilled the protected turn before the CPU window settled")
    with contextlib.closing(warp_drive.connect(state)) as db:
        with warp_drive.immediate_transaction(db):
            db.execute("UPDATE host_samples SET at=at-31 WHERE source='fixture' AND cpu_busy>=0.75")
    after_window = run_fixture_pass(state, 8/18, cpus=18)
    check(after_window["granted"] == target,
          "aged target did not escape once the existing observation mean settled")
    with contextlib.closing(warp_drive.connect(state)) as db:
        check(warp_drive.get_setting(db, "protected_turn_request_id") is None and
              warp_drive.current_request(db, refill_light)["state"] == "waiting",
              "completed target left protection stale or refilled light during the settle pass")


def request_object(key, owner, path, command):
    return {"key": key, **owner, "size": "light", "family": "verify",
            "workers": 1, "expected_runtime": 30, "worktree": str(path),
            "repo": str(path), "command": command}


def test_owner_args_anonymous_codex_feed(temp):
    root = temp / "anonymous-owner"
    root.mkdir()
    state = root / "unused-state"
    hailing = root / "hailing"
    hailing.mkdir()
    workspace, surface, session = uuid_text(), uuid_text(), uuid_text()
    owner = {"harness": "codex", "session": session, "surface": surface}
    (hailing / "config.json").write_text(json.dumps({"version": 1, "targets": [{
        **owner, "workspace": workspace, "started_at": 1.0, "cutoff": 0.0,
        "label": "anonymous-feed-fixture",
    }], "remind_after": 60, "escalate_after": 120, "cooldown": 30, "interval": 10}))
    pid = 4242
    anonymous_id = "fallback-" + hashlib.sha256(f"source=codex\npid={pid}".encode()).hexdigest()[:16]
    named = {"kind": "codex", "session_id": session.lower(), "state": "idle",
             "has_hook_lifecycle_state": True, "last_activity_at": "2026-11-25T06:29:35Z"}
    anonymous = {"kind": "codex", "session_id": anonymous_id, "state": "working",
                 "has_hook_lifecycle_state": True, "last_activity_at": "2026-11-25T03:09:11Z"}
    agents = [named, anonymous]
    record = {"agent": "codex", "session_id": session.lower(), "pid": pid, "stored_pid_exists": True,
              "surface_id": surface, "workspace_id": workspace,
              "started_at": "2026-11-24T22:12:56.089Z", "updated_at": "2026-11-25T06:29:35.279Z"}
    target = {"source": "pid", "pid_resolution": "controlling_tty", "pid": pid,
              "surface_id": surface, "workspace_id": workspace}
    snapshots = {
        "identify": {"caller": {"surface_type": "terminal", "workspace_id": workspace, "surface_id": surface}},
        "current": {"truncated": False, "owner_availability": {"agent_sessions": "available"}, "items": [{
            "placement": {"kind": "local"}, "lifecycle": "running", "freshness": {"state": "current"},
            "projections": [{"workspace_id": workspace, "panel_id": surface}], "agents": agents,
            "omitted": {"agents": 0},
        }]},
        "sessions": {"total_matches": 1, "sessions": [record]},
        "rpc": target,
        "process_start": "Tue Nov 24 22:00:19 2026",
    }
    fixture_path = root / "fixtures.json"
    cmux = root / "cmux"
    cmux.write_text("""#!/usr/bin/env python3
import json, os, sys
fixture = json.load(open(os.environ["CMUX_FIXTURE"]))
args = sys.argv[1:]
if args[:3] == ["--json", "--id-format", "uuids"] and args[3:] == ["identify"]:
    command = "identify"
elif args == ["--json", "current", "--limit", "200"]:
    command = "current"
elif args == ["--json", "sessions", "list", "--agent", "codex", "--surface",
              fixture["identify"]["caller"]["surface_id"], "--all"]:
    command = "sessions"
elif args[:3] == ["--json", "rpc", "agent.resolve_delivery_target"] and len(args) == 4 and json.loads(args[3]) == {
    "pid": fixture["sessions"]["sessions"][0]["pid"], "pid_resolution": "controlling_tty",
}:
    command = "rpc"
else:
    sys.exit(89)
print(json.dumps(fixture[command]))
""", encoding="utf-8")
    cmux.chmod(0o755)
    ps = root / "ps"
    ps.write_text("""#!/usr/bin/env python3
import json, os, sys
fixture = json.load(open(os.environ["CMUX_FIXTURE"]))
if sys.argv[1:] != ["-p", str(fixture["sessions"]["sessions"][0]["pid"]), "-o", "lstart="]:
    sys.exit(89)
assert os.environ["LC_ALL"] == "C" and os.environ["TZ"] == "UTC"
print(fixture["process_start"])
""", encoding="utf-8")
    ps.chmod(0o755)
    env = {"WARP_DRIVE_CMUX": str(cmux), "WARP_DRIVE_HAILING_STATE": str(hailing),
           "CMUX_FIXTURE": str(fixture_path), "PATH": str(root) + os.pathsep + os.environ["PATH"],
           "CMUX_AGENT_LAUNCH_KIND": "codex", "CODEX_THREAD_ID": session.lower(),
           "CLAUDE_CODE_SESSION_ID": "", "OPENCODE_SESSION_ID": ""}

    def run(ok=True):
        fixture_path.write_text(json.dumps(snapshots), encoding="utf-8")
        return run_cli(state, "owner-args", "--format", "json", ok=ok, env=env)

    check(parse_json(run())["owner"] == owner and not state.exists(),
          "owner-args did not recognize a corroborated same-process anonymous Feed row")

    def refuses(changes, replacements):
        original = {key: changes[key] for key in replacements}
        changes.update(replacements)
        result = run(ok=False)
        changes.update(original)
        check(result.returncode == 2 and not result.stdout and not state.exists(),
              f"owner-args returned an identity for contradictory evidence: {replacements!r}")

    item = snapshots["current"]["items"][0]
    refuses(item, {"omitted": {}})
    refuses(item, {"omitted": {"agents": 1}})
    refuses(anonymous, {"session_id": uuid_text()})
    refuses(anonymous, {"session_id": "fallback-0000000000000000"})
    refuses(anonymous, {"last_activity_at": named["last_activity_at"]})
    refuses(record, {"session_id": uuid_text()})
    refuses(record, {"stored_pid_exists": False})
    refuses(record, {"pid": pid + 1})
    refuses(target, {"source": "surface"})
    refuses(target, {"surface_id": uuid_text()})
    refuses(target, {"workspace_id": uuid_text()})
    refuses(snapshots, {"process_start": "Tue Nov 24 23:00:00 2026"})
    refuses(snapshots, {"process_start": "Wed Nov 25 03:11:00 2026"})
    refuses(snapshots, {"process_start": "unavailable"})
    refuses(snapshots, {"sessions": {"total_matches": 1, "sessions": []}})
    refuses(snapshots, {"rpc": {}})


def test_owner_args_cli(temp):
    state = temp / "owner-args-state"
    hailing_dir = temp / "owner-args-hailing"
    hailing_dir.mkdir()
    config_path = hailing_dir / "config.json"
    fixture_path = temp / "owner-args-cmux.json"
    workspace = uuid_text()
    surface = uuid_text()
    session = "ses_MixedCase42"
    owner = {"harness": "opencode", "session": session, "surface": surface}
    target = {**owner, "workspace": workspace, "label": "private-fixture-label",
              "started_at": 1.0, "cutoff": 0.0}
    config = {"version": 1, "targets": [target], "remind_after": 60,
              "escalate_after": 120, "cooldown": 30, "interval": 10}
    current_item = {"placement": {"kind": "local"}, "lifecycle": "unknown",
                    "freshness": {"state": "current"},
                    "projections": [{"workspace_id": workspace.lower(), "panel_id": surface.lower()}],
                    "agents": [{"session_id": session, "kind": "opencode", "state": "working"}]}
    fixture = {"identify": {"caller": {"surface_type": "terminal",
                                         "workspace_id": workspace.lower(),
                                         "surface_id": surface.lower()}},
               "current": {"truncated": False,
                           "owner_availability": {"agent_sessions": "available"},
                           "items": [current_item]}}
    cmux = temp / "fake-cmux"
    cmux.write_text("#!/usr/bin/env python3\n"
                    "import json, os, sys\n"
                    "fixture = json.load(open(os.environ['CMUX_FIXTURE'], encoding='utf-8'))\n"
                    "print(json.dumps(fixture['identify' if sys.argv[-1] == 'identify' else 'current']))\n",
                    encoding="utf-8")
    cmux.chmod(0o755)
    base_env = {"WARP_DRIVE_CMUX": str(cmux),
                "WARP_DRIVE_HAILING_STATE": str(hailing_dir),
                "CMUX_FIXTURE": str(fixture_path),
                "CMUX_AGENT_LAUNCH_KIND": "", "CLAUDE_CODE_SESSION_ID": "",
                "CODEX_THREAD_ID": "", "OPENCODE_SESSION_ID": ""}

    def runtime_hints():
        agents = [agent for item in fixture["current"]["items"]
                  for agent in item.get("agents", [])
                  if isinstance(agent, dict) and agent.get("state") != "ended"]
        if len(agents) != 1 or agents[0].get("kind") not in ("claude", "codex", "opencode"):
            return {}
        harness = agents[0]["kind"]
        session_name = {"claude": "CLAUDE_CODE_SESSION_ID", "codex": "CODEX_THREAD_ID",
                        "opencode": "OPENCODE_SESSION_ID"}[harness]
        return {"CMUX_AGENT_LAUNCH_KIND": harness, session_name: agents[0].get("session_id", "")}

    def run(fmt=None, ok=True, extra_env=None, write_config=True):
        if write_config:
            config_path.write_text(json.dumps(config), encoding="utf-8")
        fixture_path.write_text(json.dumps(fixture), encoding="utf-8")
        before_config = ((config_path.stat().st_mtime_ns, config_path.read_bytes())
                         if config_path.exists() else None)
        before_fixture = (fixture_path.stat().st_mtime_ns, fixture_path.read_bytes())
        args = ["owner-args"] + (["--format", fmt] if fmt else [])
        result = run_cli(state, *args,
                         env={**base_env, **runtime_hints(), **(extra_env or {})}, ok=ok)
        after_config = ((config_path.stat().st_mtime_ns, config_path.read_bytes())
                        if config_path.exists() else None)
        check(after_config == before_config and
              (fixture_path.stat().st_mtime_ns, fixture_path.read_bytes()) == before_fixture and
              not state.exists(),
              "owner-args modified synthetic identity state or created Warp state")
        return result

    unchanged_config = json.dumps(config).encode()
    human = run()
    check(human.returncode == 0 and owner["session"] in human.stdout and
          "one exact Hailing enrollment" in human.stdout and
          "Completion delivery is not verified" in human.stdout,
          "owner-args did not print human-readable verified current owner output")
    json_result = parse_json(run("json"))
    check(json_result["status"] == "verified" and json_result["owner"] == owner and
          json_result["verification"]["completion_delivery"] == "not verified" and
          "private-fixture-label" not in json.dumps(json_result),
          "owner-args JSON exposed enrollment labels or omitted verification status")
    shell_result = run("shell")
    expected = ["--harness", owner["harness"], "--session", owner["session"],
                "--surface", owner["surface"]]
    check(shlex.split(shell_result.stdout) == expected,
          "owner-args shell output did not preserve exact safely quoted argument boundaries")
    poisoned_env = {"CMUX_AGENT_LAUNCH_KIND": "claude", "OPENCODE_SESSION_ID": "ses_wrong",
                    "CMUX_SURFACE_ID": uuid_text()}
    poisoned = run("json", ok=False, extra_env=poisoned_env)
    check(poisoned.returncode == 2 and "runtime harness does not match" in poisoned.stderr,
          "owner-args accepted environment hints that conflict with CMUX identify/current")
    absent_hint = run("json", ok=False, extra_env={"OPENCODE_SESSION_ID": ""})
    check(absent_hint.returncode == 2 and "Exactly one native session hint" in absent_hint.stderr,
          "owner-args accepted a caller with no native session hint")
    malformed_hint = run("json", ok=False, extra_env={"OPENCODE_SESSION_ID": "not-a-session"})
    check(malformed_hint.returncode == 2 and "session hint is invalid" in malformed_hint.stderr,
          "owner-args accepted a malformed native session hint")
    check(not state.exists() and config_path.read_bytes() == unchanged_config,
          "owner-args created Warp state or modified Hailing enrollment")

    for harness in ("claude", "codex"):
        native_session = uuid_text()
        native_owner = {"harness": harness, "session": native_session, "surface": surface}
        config["targets"] = [{**native_owner, "workspace": workspace, "label": "private-fixture-label",
                              "started_at": 1.0, "cutoff": 0.0}]
        fixture["current"]["items"] = [{**current_item,
            "agents": [{"session_id": native_session, "kind": harness, "state": "idle"}]}]
        native_result = parse_json(run("json"))
        check(native_result["owner"] == native_owner,
              f"owner-args did not verify the current {harness} caller")

    parent_codex_session = uuid_text()
    child_codex_session = uuid_text()
    codex_parent = {"harness": "codex", "session": parent_codex_session, "surface": surface}
    config["targets"] = [{**codex_parent, "workspace": workspace, "label": "private-fixture-label",
                          "started_at": 1.0, "cutoff": 0.0}]
    fixture["current"]["items"] = [{**current_item,
        "agents": [{"session_id": parent_codex_session, "kind": "codex", "state": "working"}]}]
    same_harness_child = run("json", ok=False,
                             extra_env={"CMUX_AGENT_LAUNCH_KIND": "codex",
                                        "CODEX_THREAD_ID": child_codex_session})
    check(same_harness_child.returncode == 2 and "does not match the current CMUX owner" in same_harness_child.stderr,
          "owner-args accepted a headless same-harness child session on its parent's surface")

    parent_claude_session = uuid_text()
    child_codex_session = uuid_text()
    claude_parent = {"harness": "claude", "session": parent_claude_session, "surface": surface}
    config["targets"] = [{**claude_parent, "workspace": workspace, "label": "private-fixture-label",
                          "started_at": 1.0, "cutoff": 0.0}]
    fixture["current"]["items"] = [{**current_item,
        "agents": [{"session_id": parent_claude_session, "kind": "claude", "state": "working"}]}]
    cross_harness_child = run("json", ok=False,
                              extra_env={"CMUX_AGENT_LAUNCH_KIND": "claude",
                                         "CLAUDE_CODE_SESSION_ID": parent_claude_session,
                                         "CODEX_THREAD_ID": child_codex_session})
    check(cross_harness_child.returncode == 2 and "Exactly one native session hint" in cross_harness_child.stderr,
          "owner-args accepted a cross-harness child alongside its inherited parent identity")

    config["targets"] = [target]
    fixture["current"]["items"] = [current_item]
    fixture["current"]["items"][0]["agents"][0]["session_id"] = session
    fixture["current"]["items"][0]["agents"][0]["kind"] = "opencode"

    config_path.unlink()
    missing = run(ok=False, write_config=False)
    check(missing.returncode == 2 and "Hailing enrollment config is missing" in missing.stderr and
          "hailing-frequencies guide --print" in missing.stderr,
          "owner-args did not refuse absent enrollment with actionable guidance")

    wrong_surface = uuid_text()
    config["targets"] = [{**target, "surface": wrong_surface}]
    mismatch = run(ok=False)
    check(mismatch.returncode == 2 and "no exact Hailing enrollment" in mismatch.stderr,
          "owner-args accepted a Hailing tuple that mismatched the current caller")

    config["targets"] = [{**target, "workspace": uuid_text()}]
    wrong_workspace = run(ok=False)
    check(wrong_workspace.returncode == 2 and "Hailing workspace differs from CMUX" in wrong_workspace.stderr,
          "owner-args accepted an enrollment from a different current workspace")

    config["targets"] = [target]
    config["targets"].append(dict(target))
    duplicate_enrollment = run(ok=False)
    check(duplicate_enrollment.returncode == 2 and "multiple matching Hailing enrollments" in duplicate_enrollment.stderr,
          "owner-args accepted duplicate exact Hailing enrollments")

    config["targets"] = [target]
    fixture["current"]["items"] = [current_item, dict(current_item)]
    ambiguous = run(ok=False)
    check(ambiguous.returncode == 2 and "one unambiguous caller surface" in ambiguous.stderr,
          "owner-args accepted an ambiguous native surface")

    fixture["current"]["items"] = [current_item]
    fixture["current"]["items"][0]["agents"].append(
        {"session_id": uuid_text(), "kind": "codex", "state": "working"})
    ambiguous_agents = run(ok=False)
    check(ambiguous_agents.returncode == 2 and "one unambiguous active native owner" in ambiguous_agents.stderr,
          "owner-args accepted an ambiguous active agent array")

    fixture["current"]["items"][0]["agents"] = [{"session_id": session, "kind": "opencode", "state": "ended"}]
    ended = run(ok=False)
    check(ended.returncode == 2 and "one unambiguous active native owner" in ended.stderr,
          "owner-args accepted an ended native owner")

    fixture["current"]["items"][0]["agents"] = [{"session_id": session, "kind": "opencode", "state": "working"}]
    fixture["current"]["truncated"] = True
    truncated = run(ok=False)
    check(truncated.returncode == 2 and "inventory is truncated" in truncated.stderr,
          "owner-args accepted a truncated CMUX inventory")

    fixture["current"]["truncated"] = False
    fixture["current"].pop("owner_availability")
    unavailable = run(ok=False)
    check(unavailable.returncode == 2 and "does not expose agent identities" in unavailable.stderr,
          "owner-args accepted a CMUX inventory without owner availability")

    fixture["current"]["owner_availability"] = {"agent_sessions": "available"}
    fixture["current"]["items"][0]["freshness"]["state"] = "stale"
    stale = run(ok=False)
    check(stale.returncode == 2 and "stale or inactive" in stale.stderr,
          "owner-args accepted a stale native caller")

    no_cmux = run(ok=False, extra_env={"WARP_DRIVE_CMUX": str(temp / "missing-cmux"),
                                       "CMUX_AGENT_LAUNCH_KIND": "opencode",
                                       "OPENCODE_SESSION_ID": session,
                                       "CMUX_SURFACE_ID": surface})
    check(no_cmux.returncode == 2 and "CMUX identify failed" in no_cmux.stderr,
          "owner-args trusted environment identity when native CMUX was unavailable")

    fixture["current"]["items"][0]["freshness"]["state"] = "current"
    fixture["current"]["items"][0]["agents"][0]["session_id"] = "ses_$(touch owner-args-injected)"
    injection = run("shell", ok=False)
    check(injection.returncode == 2 and "session identity is invalid" in injection.stderr and
          not (temp / "owner-args-injected").exists() and not state.exists(),
          "owner-args emitted unsafe shell arguments for an invalid native session")

    fixture["current"]["items"] = [current_item]
    fixture["current"]["items"][0]["agents"][0]["session_id"] = session
    share, bin_dir, installed_state = temp / "owner-args-installed-share", temp / "owner-args-installed-bin", temp / "owner-args-installed-state"
    installed = subprocess.run([sys.executable, str(ROOT / "install.py"), "--share-dir", str(share),
                                "--bin-dir", str(bin_dir)], text=True, capture_output=True)
    check(installed.returncode == 0,
          f"owner-args installer smoke failed:\n{installed.stdout}\n{installed.stderr}")
    config_path.write_text(json.dumps(config), encoding="utf-8")
    fixture_path.write_text(json.dumps(fixture), encoding="utf-8")
    installed_env = os.environ.copy()
    installed_env.update(base_env)
    installed_env.update(runtime_hints())
    installed_result = subprocess.run([str(bin_dir / "warp-drive"), "--state-dir", str(installed_state),
                                       "owner-args", "--format", "json"], cwd=temp,
                                      env=installed_env, text=True, capture_output=True)
    installed_json = json.loads(installed_result.stdout) if installed_result.returncode == 0 else {}
    check(installed_result.returncode == 0 and installed_json.get("owner") == owner and
          not installed_state.exists(),
          f"installed owner-args failed outside the source checkout:\n{installed_result.stdout}\n{installed_result.stderr}")


def test_new_recipient_enrollment_guard(temp):
    state = temp / "recipient-guard-state"
    hailing_dir = temp / "recipient-guard-hailing"
    hailing_dir.mkdir()
    config_path = hailing_dir / "config.json"
    env = {"WARP_DRIVE_HAILING_STATE": str(hailing_dir)}
    owner = {"harness": "codex", "session": uuid_text(), "surface": uuid_text()}
    parent = {"harness": "claude", "session": uuid_text(), "surface": uuid_text()}
    worktree = temp / "recipient-guard-worktree"
    worktree.mkdir()
    marker = temp / "recipient-guard-command-ran"

    def config_for(owners):
        targets = [{"label": "verify-recipient", **item, "workspace": uuid_text(),
                    "started_at": 1.0, "cutoff": 0.0} for item in owners]
        config_path.write_text(json.dumps({"version": 1, "targets": targets,
            "remind_after": 60, "escalate_after": 120, "cooldown": 30, "interval": 10}))

    def args_for(recipient, key, command=None, command_name="submit"):
        return [command_name, "--key", key, "--harness", recipient["harness"],
                "--session", recipient["session"].lower(), "--surface", recipient["surface"].lower(),
                "--size", "light", "--family", "verify-recipient", "--workers", "1",
                "--expected-runtime", "30", "--repo", str(worktree), "--worktree", str(worktree),
                "--", *(command or ["/bin/true"])]

    run_cli(state, "init", env=env)
    missing = run_cli(state, *args_for(owner, "recipient-missing"), env=env, ok=False)
    check(missing.returncode == 2 and "config is missing" in missing.stderr and
          "hailing-frequencies guide --print" in missing.stderr,
          "missing Hailing enrollment did not fail with actionable owner guidance")
    config_path.write_text("{")
    malformed = run_cli(state, *args_for(owner, "recipient-malformed"), env=env, ok=False)
    check(malformed.returncode == 2 and "malformed JSON" in malformed.stderr,
          "malformed Hailing enrollment did not fail with a clear diagnostic")
    config_path.unlink()
    config_path.mkdir()
    unreadable = run_cli(state, *args_for(owner, "recipient-unreadable"), env=env, ok=False)
    check(unreadable.returncode == 2 and "could not be read" in unreadable.stderr,
          "unreadable Hailing enrollment did not fail with a clear diagnostic")
    config_path.rmdir()

    config_for([owner, parent])
    typo = dict(owner, session=uuid_text())
    typo_run_args = args_for(typo, "recipient-typo-run", [sys.executable, "-c",
        f"from pathlib import Path; Path({str(marker)!r}).touch()"], command_name="run")
    delimiter = typo_run_args.index("--")
    typo_run_args[delimiter:delimiter] = ["--attach-timeout", "0.1"]
    typo_run = run_cli(state, *typo_run_args, env=env, ok=False)
    check(typo_run.returncode == 2 and "No exact Hailing enrollment" in typo_run.stderr and
          "Correct the tuple" in typo_run.stderr and
          "hailing-frequencies enroll" not in typo_run.stderr and not marker.exists(),
          "run accepted an unmatched recipient or launched its product command")
    with contextlib.closing(warp_drive.connect(state)) as db:
        check(db.execute("SELECT count(*) FROM reservations").fetchone()[0] == 0 and
              db.execute("SELECT count(*) FROM worktrees").fetchone()[0] == 0,
              "rejected recipient left a reservation or worktree event behind")

    submitted = parse_json(run_cli(state, *args_for(owner, "recipient-valid"), env=env))
    check(submitted["created"] is True, "an enrolled recipient with a stale cutoff was rejected")
    retry_config = {"version": 1, "targets": [], "remind_after": 60,
                    "escalate_after": 120, "cooldown": 30, "interval": 10}
    config_path.write_text(json.dumps(retry_config))
    retry = parse_json(run_cli(state, *args_for(owner, "recipient-valid"), env=env))
    check(retry["created"] is False and retry["request_id"] == submitted["request_id"],
          "identical stable-key retry failed after its Hailing enrollment was lost")
    changed = run_cli(state, *args_for(owner, "recipient-valid", ["/bin/echo", "changed"]),
                      env=env, ok=False)
    changed_owner = run_cli(state, *args_for(parent, "recipient-valid"), env=env, ok=False)
    check(changed.returncode == changed_owner.returncode == 2 and
          "already names different work" in changed.stderr and
          "another owner" in changed_owner.stderr,
          "lost enrollment weakened stable-key content or ownership checks")

    batch_worktree = temp / "recipient-guard-batch-worktree"
    batch_worktree.mkdir()
    batch_state = temp / "recipient-guard-batch-state"
    run_cli(batch_state, "init", env=env)
    batch_file = temp / "recipient-guard-batch.json"
    accepted = request_object("recipient-batch-good", owner, batch_worktree, ["/bin/true"])
    rejected = request_object("recipient-batch-typo", dict(parent, surface=uuid_text()),
                              batch_worktree, ["/bin/true"])
    batch_file.write_text(json.dumps([accepted, rejected]))
    config_for([owner])
    batch_result = run_cli(batch_state, "batch", "--file", batch_file, env=env, ok=False)
    check(batch_result.returncode == 2 and "No exact Hailing enrollment" in batch_result.stderr,
          "batch accepted a member whose completion owner was not enrolled")
    with contextlib.closing(warp_drive.connect(batch_state)) as db:
        check(db.execute("SELECT count(*) FROM reservations").fetchone()[0] == 0 and
              db.execute("SELECT count(*) FROM worktrees").fetchone()[0] == 0,
              "batch rejection committed a reservation or worktree event")

    config_for([owner, parent])
    accepted_parent = request_object("recipient-batch-parent", parent, batch_worktree, ["/bin/true"])
    batch_file.write_text(json.dumps([accepted, accepted_parent]))
    class BatchArgs:
        file = str(batch_file)
    original_read = warp_drive.read_hailing_enrollment_snapshot
    snapshot_reads = []
    def counted_read():
        snapshot_reads.append(1)
        return original_read()
    with patch.object(warp_drive, "read_hailing_enrollment_snapshot", side_effect=counted_read), \
            patch.dict(os.environ, env), contextlib.redirect_stdout(io.StringIO()):
        warp_drive.command_batch(BatchArgs(), batch_state)
    check(len(snapshot_reads) == 1,
          "one batch command read more than one local Hailing enrollment snapshot")


def test_cli_reservations(temp):
    state = temp / "state"
    owner = {"harness": "codex", "session": uuid_text(), "surface": uuid_text()}
    run_cli(state, "init")
    actor = os.environ.get("USER") or getpass.getuser() or "operator"
    run_cli(state, "config", "notifications", "off", "--actor", actor)

    wt_a, wt_b = temp / "worktree-a", temp / "worktree-b"
    wt_a.mkdir()
    wt_b.mkdir()
    marker_one = temp / "one-ran.txt"
    marker_two = temp / "two-ran.txt"
    code_one = ("sum(i*i for i in range(250000)); from pathlib import Path; "
                "p=Path(%r); p.write_text(str(int(p.read_text())+1) if p.exists() else '1')") % str(marker_one)
    code_two = "from pathlib import Path; Path(%r).write_text('should-not-run')" % str(marker_two)
    command_one = [sys.executable, "-c", code_one]
    command_two = [sys.executable, "-c", code_two]
    items = [request_object("fair-a-heavy", owner, wt_a, command_one),
             request_object("fair-b-light", owner, wt_b, command_two),
             request_object("fair-a-second", owner, wt_a, command_two)]
    items[0]["size"] = "heavy"
    batch_file = temp / "batch.json"
    batch_file.write_text(json.dumps(items))
    batch_result = parse_json(run_cli(state, "batch", "--file", batch_file))
    ids = {item["request_key"]: item["request_id"] for item in batch_result["requests"]}
    check(len(ids) == 3, "atomic batch did not insert all requests")

    before_count = parse_json(run_cli(state, "status"))["reservations"]
    conflicting = [items[0], request_object("new-must-not-insert", owner, wt_b, command_one)]
    conflicting[0] = dict(conflicting[0], command=command_two)
    batch_file.write_text(json.dumps(conflicting))
    run_cli(state, "batch", "--file", batch_file, ok=False)
    after_count = parse_json(run_cli(state, "status"))["reservations"]
    check(len(after_count) == len(before_count), "conflicting batch inserted a partial row")

    for key, item in zip(("fair-a-heavy", "fair-b-light", "fair-a-second"), items):
        owner_fields = ["--harness", owner["harness"], "--session", owner["session"], "--surface", owner["surface"]]
        with contextlib.closing(warp_drive.connect(state)) as db:
            with db:
                helper_id = str(uuid.uuid4())
                warp_drive.attach_helper(db, ids[key], owner, helper_id)

    # Use a deterministic sample and a fixed policy pass to assert worktree turns.
    fixture = {"at": time.time(), "logical_cpus": 8, "cpu_busy": 0.10,
               "memory_pressure": "normal", "swap_used_mb": 0.0,
               "thermal_state": None, "availability": {"cpu": True, "memory_pressure": True,
               "swap": True, "thermal": False}}
    with contextlib.closing(warp_drive.connect(state)) as db:
        with warp_drive.immediate_transaction(db):
            warp_drive.host_sample(db, source="fixture", fixture=fixture)
            first = warp_drive.scheduler_pass(db, sample=fixture)
            check(first["granted"] == ids["fair-a-heavy"], "manual order did not grant the first worktree")
            # The following turn belongs to worktree B, even though worktree A has another queued item.
            fixture_second = dict(fixture, at=fixture["at"] + 11)
            warp_drive.host_sample(db, source="fixture", fixture=fixture_second)
            second = warp_drive.scheduler_pass(db, sample=fixture_second)
            check(second["granted"] == ids["fair-b-light"], "unequal batch skipped another worktree's turn")

    result = run_cli(state, "attach", ids["fair-a-heavy"], *owner_args(owner), timeout=20)
    check(marker_one.read_text() == "1", "helper did not execute the harmless command exactly once")
    inspected = parse_json(run_cli(state, "inspect", ids["fair-a-heavy"]))["reservation"]
    check(inspected["state"] == "finished" and inspected["exit_code"] == 0,
          "completion did not finish the same reservation")
    check(inspected["outcome"] == "succeeded" and inspected["wake_status"] == "pending",
          "completion outcome was not durably left pending for the scheduler sender")
    with contextlib.closing(warp_drive.connect(state)) as db:
        finished_event = db.execute("SELECT data_json FROM events WHERE reservation_id=? AND kind='finished'",
                                    (ids["fair-a-heavy"],)).fetchone()
    accounting = json.loads(finished_event["data_json"])
    if hasattr(os, "wait4") and hasattr(os, "waitstatus_to_exitcode"):
        check(accounting["child_cpu_seconds"] is not None and accounting["child_cpu_seconds"] >= 0,
              "supported POSIX child accounting omitted nonnegative CPU seconds")
        check(accounting["measurement"] == "wait4 child accounting" and
              accounting["cpu_unit"] == "seconds" and accounting["peak_memory_unit"] == "bytes" and
              "direct child plus descendants it waited for" in accounting["accounting_scope"] and
              "excludes Docker, daemons, and orphaned processes" in accounting["accounting_scope"] and
              "not an aggregate" in accounting["peak_memory_scope"],
              "child accounting omitted units or its direct-child measurement scope")
        if sys.platform == "darwin" or sys.platform.startswith("linux"):
            check(accounting["peak_memory_bytes"] is not None and accounting["peak_memory_bytes"] > 0,
                  "supported POSIX child accounting omitted peak RSS bytes")
        else:
            check(accounting["peak_memory_bytes"] is None and accounting.get("accounting_detail"),
                  "unknown ru_maxrss platform units were presented as normalized bytes")
    else:
        check(accounting["child_cpu_seconds"] is None and accounting["peak_memory_bytes"] is None and
              accounting["measurement"] == "unavailable" and accounting.get("accounting_detail"),
              "unsupported child accounting did not retain an explicit missing-data reason")

    # Reusing an identical finished key may inspect/attach, but never launches it again.
    run_cli(state, "run", "--key", "fair-a-heavy", *owner_args(owner), "--size", "heavy",
            "--family", "verify", "--workers", "1", "--expected-runtime", "30",
            "--repo", wt_a, "--worktree", wt_a, "--", *command_one, timeout=20)
    check(marker_one.read_text() == "1", "identical retry replayed a finished command")

    # A recorded launch intent is never replayed by a new helper.
    request_id = ids["fair-b-light"]
    with contextlib.closing(warp_drive.connect(state)) as db:
        row = warp_drive.current_request(db, request_id)
        claim, _command, _cwd = warp_drive.claim_launch(db, request_id,
            row["helper_id"], row["helper_generation"])
        with db:
            db.execute("UPDATE reservations SET lease_active=0,outcome='unknown' WHERE id=?", (request_id,))
    timeout_result = run_cli(state, "attach", request_id, *owner_args(owner), "--timeout", "0.1",
                             timeout=5, ok=False)
    check(timeout_result.returncode == 4 and json.loads(timeout_result.stdout)["state"] == "reserved",
          "uncertain launched work did not print its nonzero monitor-only status")
    check(not marker_two.exists(), "reattach replayed a command with launch intent")
    unknown = parse_json(run_cli(state, "inspect", request_id))["reservation"]
    check(unknown["state"] == "reserved" and unknown["outcome"] == "unknown",
          "uncertain launch was not retained as unknown")
    run_cli(state, "reconcile", request_id, *owner_args(owner), "--outcome", "unknown",
            "--evidence", "owner cannot determine child result")
    with contextlib.closing(warp_drive.connect(state)) as db:
        reconciled_event = db.execute("SELECT data_json FROM events WHERE reservation_id=? AND kind='owner_reconciled'",
                                      (request_id,)).fetchone()
    reconciled_accounting = json.loads(reconciled_event["data_json"])
    check(reconciled_accounting["measurement"] == "unavailable" and
          reconciled_accounting["child_cpu_seconds"] is None and
          reconciled_accounting["peak_memory_bytes"] is None and
          "no helper-observed wait4 sample" in reconciled_accounting["accounting_detail"],
          "unknown owner reconciliation omitted explicit missing child accounting provenance")

    # Delay and hold preserve earned credit, and priority/order reject unauthorized actors.
    waiting_id = ids["fair-a-second"]
    with contextlib.closing(warp_drive.connect(state)) as db:
        with db:
            db.execute("UPDATE reservations SET credit_seconds=12,credit_started_at=?,heartbeat_at=? WHERE id=?",
                       (time.time()-3, time.time(), waiting_id))
    run_cli(state, "delay", waiting_id, "--hold")
    held = parse_json(run_cli(state, "inspect", waiting_id))["reservation"]
    check(held["eligible_at"] is None and held["credit_seconds"] >= 12,
          f"hold did not preserve accrued waiting credit: eligible={held['eligible_at']} credit={held['credit_seconds']}")
    run_cli(state, "delay", waiting_id, "--resume")
    timeout_waiting = run_cli(state, "attach", waiting_id, *owner_args(owner), "--timeout", "0.1",
                              timeout=5, ok=False)
    check(timeout_waiting.returncode == 4 and json.loads(timeout_waiting.stdout)["state"] == "waiting",
          "attach timeout did not print JSON and return a nonzero status")
    status = parse_json(run_cli(state, "status"))
    revision = status["order_revision"]
    run_cli(state, "order", wt_b, "--before", wt_a, "--actor", actor, "--revision", revision)
    run_cli(state, "boost", waiting_id, "--actor", actor, "--reason", "verification fixture")
    run_cli(state, "boost", waiting_id, "--actor", "unlisted-agent", "--reason", "must refuse", ok=False)


def test_helper_diagnostics_cli(temp):
    state = temp / "custom warp state"
    hailing_dir = temp / "helper-diagnostics-hailing"
    hailing_dir.mkdir()
    owner = {"harness": "codex", "session": uuid_text(), "surface": uuid_text()}
    target = {"label": "helper-diagnostics-fixture", **owner, "workspace": uuid_text(),
              "started_at": 1.0, "cutoff": 0.0}
    config_path = hailing_dir / "config.json"
    config = {"version": 1, "targets": [target], "remind_after": 60,
              "escalate_after": 120, "cooldown": 30, "interval": 10}
    config_path.write_text(json.dumps(config), encoding="utf-8")
    env = {"WARP_DRIVE_HAILING_STATE": str(hailing_dir)}
    run_cli(state, "init", env=env)
    worktree = temp / "helper-diagnostics-worktree"
    worktree.mkdir()

    def submit(key, command=None):
        return parse_json(run_cli(state, "submit", "--key", key, *owner_args(owner),
            "--size", "light", "--family", "helper-diagnostics", "--workers", "1",
            "--expected-runtime", "60", "--repo", worktree, "--worktree", worktree,
            "--", *(command or ["/bin/true"]), env=env))["request_id"]

    def attach(request_id, heartbeat=None):
        helper_id = str(uuid.uuid4())
        with contextlib.closing(warp_drive.connect(state)) as db:
            _, generation, result = warp_drive.attach_helper(db, request_id, owner, helper_id)
            check(result == "attached", "synthetic prelaunch helper did not attach")
            if heartbeat is not None:
                with warp_drive.immediate_transaction(db):
                    db.execute("UPDATE reservations SET heartbeat_at=? WHERE id=?",
                               (heartbeat, request_id))
        return helper_id, generation

    def observe(request_id):
        def snapshot():
            with contextlib.closing(warp_drive.connect(state)) as db:
                row = warp_drive.current_request(db, request_id)
                event_count = db.execute("SELECT count(*) FROM events WHERE reservation_id=?",
                                          (request_id,)).fetchone()[0]
                return (row["helper_id"], row["helper_generation"], row["heartbeat_at"],
                        row["state"], row["launch_intent_at"], row["lease_active"],
                        row["outcome"], event_count)
        before = snapshot()
        status = parse_json(run_cli(state, "status", env=env))
        inspected = parse_json(run_cli(state, "inspect", request_id, env=env))
        after = snapshot()
        check(before == after, "status or inspect changed helper, launch or event state")
        status_row = next(item for item in status["reservations"] if item["id"] == request_id)
        return status_row["helper_diagnostic"], inspected["reservation"]["helper_diagnostic"]

    def inspect_only(request_id):
        with contextlib.closing(warp_drive.connect(state)) as db:
            row = warp_drive.current_request(db, request_id)
            before = (row["state"], row["outcome"], row["exit_code"], row["launch_intent_at"],
                      row["helper_generation"], db.execute(
                          "SELECT count(*) FROM events WHERE reservation_id=?", (request_id,)).fetchone()[0])
        inspected = parse_json(run_cli(state, "inspect", request_id, env=env))
        with contextlib.closing(warp_drive.connect(state)) as db:
            row = warp_drive.current_request(db, request_id)
            after = (row["state"], row["outcome"], row["exit_code"], row["launch_intent_at"],
                     row["helper_generation"], db.execute(
                         "SELECT count(*) FROM events WHERE reservation_id=?", (request_id,)).fetchone()[0])
        check(before == after, "inspect changed terminal helper or launch state")
        return inspected["reservation"]["helper_diagnostic"]

    never_marker = temp / "held-request-product-command-ran"
    never_id = submit("helper-never-attached", [sys.executable, "-c",
        f"from pathlib import Path; Path({str(never_marker)!r}).touch()"])
    run_cli(state, "delay", never_id, "--hold", env=env)
    never_status, never_inspect = observe(never_id)
    expected_command = ["warp-drive", "--state-dir", str(state.absolute()), "attach", never_id,
                        "--harness", owner["harness"], "--session", owner["session"],
                        "--surface", owner["surface"], "--detach"]
    check(never_status["classification"] == "never_attached" and
          never_inspect["classification"] == "never_attached" and
          shlex.split(never_status["recovery_command"]) == expected_command and
          never_status["evidence"]["eligibility"] == "held" and
          "hold or delay remains in force" in never_status["next_action"],
          "never-attached request lacked its exact safe recovery command or preserved hold guidance")
    launcher_dir = temp / "helper-diagnostics-bin"
    launcher_dir.mkdir()
    launcher = launcher_dir / "warp-drive"
    launcher.write_text("#!/bin/sh\nexec " + shlex.quote(sys.executable) + " " +
                        shlex.quote(str(ROOT / "warp_drive.py")) + " \"$@\"\n", encoding="utf-8")
    launcher.chmod(0o755)
    action_env = os.environ.copy()
    action_env.update(env)
    action_env["PATH"] = str(launcher_dir) + os.pathsep + action_env.get("PATH", "")
    helper_pid = None
    try:
        recovery = subprocess.run(expected_command, cwd=temp, env=action_env, text=True, capture_output=True)
        check(recovery.returncode == 0, f"printed recovery command failed:\n{recovery.stdout}\n{recovery.stderr}")
        reported_helper_pid = json.loads(recovery.stdout).get("helper_pid")
        if type(reported_helper_pid) is int and reported_helper_pid > 0:
            helper_pid = reported_helper_pid
        check(helper_pid is not None,
              "printed recovery command did not return its detached helper PID")
        deadline = time.monotonic() + 10
        attached = False
        while time.monotonic() < deadline:
            with contextlib.closing(warp_drive.connect(state)) as db:
                row = warp_drive.current_request(db, never_id)
                attached = (row["helper_generation"] == 1 and row["helper_id"] is not None)
            if attached:
                break
            time.sleep(0.05)
        with contextlib.closing(warp_drive.connect(state)) as db:
            row = warp_drive.current_request(db, never_id)
            check(attached and row["request_key"] == "helper-never-attached" and
                  row["state"] == "waiting" and row["eligible_at"] is None and
                  row["launch_intent_at"] is None and row["helper_generation"] == 1,
                  "printed recovery command did not attach the same held request without resuming or launching it")
        check(not never_marker.exists(), "printed held recovery command ran the product command")
    finally:
        primary_error = sys.exc_info()[0] is not None
        cleanup_error = None
        try:
            run_cli(state, "cancel", never_id, env=env)
        except BaseException as exc:
            cleanup_error = exc
        if helper_pid is not None:
            helper_stopped = False
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                try:
                    os.kill(helper_pid, 0)
                except ProcessLookupError:
                    helper_stopped = True
                    break
                except OSError as exc:
                    cleanup_error = cleanup_error or exc
                    break
                time.sleep(0.05)
            if not helper_stopped:
                try:
                    os.kill(helper_pid, signal.SIGTERM)
                except ProcessLookupError:
                    helper_stopped = True
                except OSError as exc:
                    cleanup_error = cleanup_error or exc
                if not helper_stopped:
                    deadline = time.monotonic() + 5
                    while time.monotonic() < deadline:
                        try:
                            os.kill(helper_pid, 0)
                        except ProcessLookupError:
                            helper_stopped = True
                            break
                        except OSError as exc:
                            cleanup_error = cleanup_error or exc
                            break
                        time.sleep(0.05)
            if not helper_stopped:
                cleanup_error = cleanup_error or AssertionError(
                    "synthetic detached recovery helper did not stop after its held request was cancelled")
        if cleanup_error is not None and not primary_error:
            raise cleanup_error

    stale_id = submit("helper-stale-before-launch")
    attach(stale_id, time.time() - warp_drive.HELPER_STALE_SECONDS - 1)
    run_cli(state, "scheduler", "--once", env=env)
    stale_status, stale_inspect = observe(stale_id)
    check(stale_status["classification"] == "stale_attached_helper" and
          stale_inspect["classification"] == "stale_attached_helper" and
          stale_status["evidence"]["helper_generation"] == 1 and
          not stale_status["evidence"]["helper_id_present"] and
          shlex.split(stale_status["recovery_command"]) ==
          ["warp-drive", "--state-dir", str(state.absolute()), "attach", stale_id,
           "--harness", owner["harness"], "--session", owner["session"],
           "--surface", owner["surface"], "--detach"],
          "stale attached helper was not distinguished after its ID was cleared")
    with contextlib.closing(warp_drive.connect(state)) as db:
        with db:
            db.execute("DELETE FROM events WHERE reservation_id=? AND kind='helper_attached'", (stale_id,))
    pruned_status, _ = observe(stale_id)
    check(pruned_status["classification"] == "stale_attached_helper" and
          pruned_status["evidence"]["history_basis"] == "generation_counter",
          "positive monotonic helper generation did not establish prior attachment after event pruning")

    healthy_id = submit("helper-healthy-waiting")
    run_cli(state, "delay", healthy_id, "--hold", env=env)
    attach(healthy_id)
    healthy_status, healthy_inspect = observe(healthy_id)
    check(healthy_status["classification"] == "healthy_helper" and
          healthy_inspect["classification"] == "healthy_helper" and
          healthy_status["recovery_command"] is None and
          healthy_status["evidence"]["eligibility"] == "held" and
          "do not replace a healthy helper" in healthy_status["next_action"],
          "healthy held helper was presented as a replacement candidate")

    unknown_history_id = submit("helper-unknown-history")
    attach(unknown_history_id)
    with contextlib.closing(warp_drive.connect(state)) as db:
        with warp_drive.immediate_transaction(db):
            db.execute("UPDATE reservations SET helper_id=NULL,heartbeat_at=NULL,helper_generation=0 WHERE id=?",
                       (unknown_history_id,))
    unknown_status, unknown_inspect = observe(unknown_history_id)
    check(unknown_status["classification"] == "unknown_history" and
          unknown_inspect["classification"] == "unknown_history" and
          unknown_status["recovery_command"] is None and
          unknown_status["evidence"]["history_basis"] == "contradictory",
          "contradictory helper history was classified as never attached or stale")

    unavailable_history_id = submit("helper-unavailable-history")
    with contextlib.closing(warp_drive.connect(state)) as db:
        with warp_drive.immediate_transaction(db):
            db.execute("UPDATE reservations SET helper_generation=-1 WHERE id=?",
                       (unavailable_history_id,))
    unavailable_status, _ = observe(unavailable_history_id)
    check(unavailable_status["classification"] == "unknown_history" and
          unavailable_status["recovery_command"] is None and
          unavailable_status["evidence"]["history_basis"] == "unknown",
          "unavailable counter without retained helper history was guessed as never or stale")

    event_only_id = submit("helper-event-only-history")
    attach(event_only_id)
    with contextlib.closing(warp_drive.connect(state)) as db:
        with warp_drive.immediate_transaction(db):
            db.execute("UPDATE reservations SET helper_generation=-1,helper_id=NULL,heartbeat_at=NULL WHERE id=?",
                       (event_only_id,))
    event_only_status, _ = observe(event_only_id)
    check(event_only_status["classification"] == "stale_attached_helper" and
          event_only_status["evidence"]["history_basis"] == "retained_attachment_event" and
          event_only_status["recovery_command"] is None and
          "helper generation counter is invalid" in event_only_status["next_action"] and
          "Inspect the reservation" in event_only_status["next_action"] and
          "hailing-frequencies" not in event_only_status["next_action"],
          "retained attachment event with an invalid counter was treated as safe to reattach")

    inconsistent_start_id = submit("helper-start-without-launch-intent")
    with contextlib.closing(warp_drive.connect(state)) as db:
        with warp_drive.immediate_transaction(db):
            db.execute("UPDATE reservations SET started_at=? WHERE id=?",
                       (time.time(), inconsistent_start_id))
    inconsistent_status, inconsistent_inspect = observe(inconsistent_start_id)
    check(inconsistent_status["classification"] == "unknown_after_launch" and
          inconsistent_inspect["classification"] == "unknown_after_launch" and
          inconsistent_status["recovery_command"] is None,
          "started_at without launch intent received a recovery command")

    malformed_owner_id = submit("helper-malformed-owner")
    with contextlib.closing(warp_drive.connect(state)) as db:
        with warp_drive.immediate_transaction(db):
            db.execute("UPDATE reservations SET owner_session='malformed-session' WHERE id=?",
                       (malformed_owner_id,))
    malformed_status, _ = observe(malformed_owner_id)
    check(malformed_status["classification"] == "never_attached" and
          malformed_status["recovery_command"] is None and
          "stored owner identity is invalid" in malformed_status["next_action"],
          "malformed stored owner received a recovery command")

    unenrolled_id = submit("helper-unenrolled-owner")
    with contextlib.closing(warp_drive.connect(state)) as db:
        with warp_drive.immediate_transaction(db):
            db.execute("UPDATE reservations SET owner_session=? WHERE id=?",
                       (uuid_text(), unenrolled_id))
    unenrolled_status, _ = observe(unenrolled_id)
    check(unenrolled_status["classification"] == "never_attached" and
          unenrolled_status["recovery_command"] is None and
          "no exact Hailing enrollment" in unenrolled_status["next_action"],
          "unenrolled stored owner received a recovery command")

    config_path.write_text("{", encoding="utf-8")
    malformed_route_status, _ = observe(stale_id)
    check(malformed_route_status["classification"] == "stale_attached_helper" and
          malformed_route_status["recovery_command"] is None and
          "snapshot is unavailable or malformed" in malformed_route_status["next_action"],
          "malformed Hailing snapshot received a recovery command")
    config_path.write_text(json.dumps(config), encoding="utf-8")

    launched_marker = temp / "launched-command-replayed"
    launched_id = submit("helper-active-launch", [sys.executable, "-c",
        f"from pathlib import Path; Path({str(launched_marker)!r}).touch()"])
    helper_id, generation = attach(launched_id)
    claim = str(uuid.uuid4())
    with contextlib.closing(warp_drive.connect(state)) as db:
        with warp_drive.immediate_transaction(db):
            db.execute("""UPDATE reservations SET state='reserved',reservation_claim=?,
                claim_helper_id=?,claim_generation=?,granted_at=?,lease_active=1 WHERE id=?""",
                (claim, helper_id, generation, time.time(), launched_id))
        claim, _, _ = warp_drive.claim_launch(db, launched_id, helper_id, generation)
        warp_drive.mark_started(db, launched_id, claim)
    active_status, active_inspect = observe(launched_id)
    check(active_status["classification"] == "active_after_launch" and
          active_inspect["classification"] == "active_after_launch" and
          active_status["evidence"]["outcome"] == "unknown" and
          active_status["recovery_command"] is None,
          "fresh launched helper with unknown outcome was misclassified as uncertain or offered attach")
    replay_attempt = run_cli(state, "attach", launched_id, *owner_args(owner), "--timeout", "0.1",
                             env=env, ok=False)
    check(replay_attempt.returncode != 0 and not launched_marker.exists(),
          "monitor attach replayed a command with a recorded launch intent")
    with contextlib.closing(warp_drive.connect(state)) as db:
        with warp_drive.immediate_transaction(db):
            db.execute("UPDATE reservations SET state='finished',outcome='succeeded',exit_code=0,ended_at=?,"
                       "lease_active=0,wake_status='pending' WHERE id=?", (time.time(), launched_id))
    finished_success = inspect_only(launched_id)
    check(finished_success["classification"] == "finished" and
          finished_success["evidence"]["outcome"] == "succeeded" and
          finished_success["recovery_command"] is None,
          "finished launched success was mislabeled uncertain or offered attach")

    uncertain_id = submit("helper-uncertain-after-launch")
    helper_id, generation = attach(uncertain_id)
    claim = str(uuid.uuid4())
    with contextlib.closing(warp_drive.connect(state)) as db:
        with warp_drive.immediate_transaction(db):
            db.execute("""UPDATE reservations SET state='reserved',reservation_claim=?,
                claim_helper_id=?,claim_generation=?,granted_at=?,lease_active=1 WHERE id=?""",
                (claim, helper_id, generation, time.time(), uncertain_id))
        claim, _, _ = warp_drive.claim_launch(db, uncertain_id, helper_id, generation)
        warp_drive.mark_started(db, uncertain_id, claim)
        with warp_drive.immediate_transaction(db):
            db.execute("UPDATE reservations SET heartbeat_at=? WHERE id=?",
                       (time.time() - warp_drive.HELPER_STALE_SECONDS - 1, uncertain_id))
    run_cli(state, "scheduler", "--once", env=env)
    uncertain_status, uncertain_inspect = observe(uncertain_id)
    check(uncertain_status["classification"] == "uncertain_after_launch" and
          uncertain_inspect["classification"] == "uncertain_after_launch" and
          uncertain_status["evidence"]["lease_active"] is False and
          uncertain_status["evidence"]["outcome"] == "unknown" and
          uncertain_status["recovery_command"] is None and
          "--outcome unknown --stopped-generation" in uncertain_status["next_action"] and
          "An inactive lease alone cannot establish a stop" in uncertain_inspect["next_action"],
          "stale post-launch helper was not kept uncertain with no replay command")
    with contextlib.closing(warp_drive.connect(state)) as db:
        with warp_drive.immediate_transaction(db):
            db.execute("UPDATE reservations SET state='finished',outcome='failed',exit_code=1,ended_at=?,"
                       "lease_active=0,wake_status='pending' WHERE id=?", (time.time(), uncertain_id))
    finished_failure = inspect_only(uncertain_id)
    check(finished_failure["classification"] == "finished" and
          finished_failure["evidence"]["outcome"] == "failed" and
          finished_failure["recovery_command"] is None,
          "finished launched failure was mislabeled uncertain or offered attach")


def test_spawn_failure_accounting_provenance(temp):
    state = temp / "spawn-failure-state"
    run_cli(state, "init")
    owner = {"harness": "codex", "session": uuid_text(), "surface": uuid_text()}
    worktree = temp / "spawn-failure-worktree"
    worktree.mkdir()
    request_id = parse_json(run_cli(state, "submit", "--key", "missing-child", *owner_args(owner),
        "--size", "light", "--family", "verify", "--workers", "1", "--expected-runtime", "30",
        "--repo", worktree, "--worktree", worktree, "--", str(temp / "not-installed-child")))["request_id"]
    with contextlib.closing(warp_drive.connect(state)) as db:
        with warp_drive.immediate_transaction(db):
            warp_drive.attach_helper(db, request_id, owner, str(uuid.uuid4()))
            sample = {"at": time.time(), "logical_cpus": 8, "cpu_busy": 0.05,
                      "memory_pressure": "normal", "swap_used_mb": 0.0,
                      "thermal_state": None, "availability": {"cpu": True,
                      "memory_pressure": True, "swap": True, "thermal": False}}
            warp_drive.host_sample(db, source="fixture", fixture=sample)
            check(warp_drive.scheduler_pass(db, sample=sample)["granted"] == request_id,
                  "spawn-failure fixture was not granted before helper launch")
    failed = run_cli(state, "attach", request_id, *owner_args(owner), ok=False)
    check(failed.returncode == 127 and json.loads(failed.stdout)["exit_code"] == 127,
          "missing executable did not produce a recorded spawn failure")
    with contextlib.closing(warp_drive.connect(state)) as db:
        finished = db.execute("SELECT data_json FROM events WHERE reservation_id=? AND kind='finished'",
                              (request_id,)).fetchone()
    accounting = json.loads(finished["data_json"])
    check(accounting["measurement"] == "unavailable" and
          accounting["child_cpu_seconds"] is None and accounting["peak_memory_bytes"] is None and
          "spawn failed" in accounting["accounting_detail"],
          "spawn failure did not retain explicit missing child accounting provenance")


def test_ignored_sigchld_preserves_child_exit(temp):
    state = temp / "ignored-sigchld-state"
    run_cli(state, "init")
    owner = {"harness": "codex", "session": uuid_text(), "surface": uuid_text()}
    worktree = temp / "ignored-sigchld-worktree"
    worktree.mkdir()
    signal_marker = temp / "child-sigchld-disposition.txt"
    child_code = ("import signal; from pathlib import Path; "
                  f"Path({str(signal_marker)!r}).write_text(str(signal.getsignal(signal.SIGCHLD))); "
                  "raise SystemExit(23)")
    request_id = parse_json(run_cli(state, "submit", "--key", "ignored-sigchld-child", *owner_args(owner),
        "--size", "light", "--family", "verify", "--workers", "1", "--expected-runtime", "30",
        "--repo", worktree, "--worktree", worktree, "--", sys.executable, "-c", child_code))["request_id"]
    with contextlib.closing(warp_drive.connect(state)) as db:
        with warp_drive.immediate_transaction(db):
            warp_drive.attach_helper(db, request_id, owner, str(uuid.uuid4()))
            sample = {"at": time.time(), "logical_cpus": 8, "cpu_busy": 0.05,
                      "memory_pressure": "normal", "swap_used_mb": 0.0,
                      "thermal_state": None, "availability": {"cpu": True,
                      "memory_pressure": True, "swap": True, "thermal": False}}
            warp_drive.host_sample(db, source="fixture", fixture=sample)
            check(warp_drive.scheduler_pass(db, sample=sample)["granted"] == request_id,
                  "ignored-SIGCHLD fixture was not granted before helper launch")

    def ignore_sigchld():
        signal.signal(signal.SIGCHLD, signal.SIG_IGN)

    command = [sys.executable, str(ROOT / "warp_drive.py"), "--state-dir", str(state),
               "attach", request_id, *owner_args(owner)]
    helper = subprocess.Popen(command, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              preexec_fn=ignore_sigchld)
    stdout, stderr = helper.communicate(timeout=15)
    check(helper.returncode == 23 and json.loads(stdout)["exit_code"] == 23 and
          json.loads(stdout)["outcome"] == "failed",
          f"helper misreported a failing child with inherited SIGCHLD=SIG_IGN: {stdout}\n{stderr}")
    check(signal_marker.read_text() == str(signal.SIG_DFL),
          "helper did not reset inherited SIGCHLD=SIG_IGN before launching its child")


def test_stopped_unknown_release(temp):
    state = temp / "stopped-unknown-state"
    worktree = temp / "stopped-unknown-worktree"
    worktree.mkdir()
    next_worktree = temp / "stopped-unknown-next-worktree"
    next_worktree.mkdir()
    owner = {"harness": "codex", "session": uuid_text(), "surface": uuid_text()}
    args = owner_args(owner)

    def submit(path, key):
        return parse_json(run_cli(state, "submit", "--key", key, *args, "--size", "light",
            "--family", "test", "--workers", "1", "--expected-runtime", "30",
            "--repo", path, "--worktree", path, "--", sys.executable, "-c", "pass"))["request_id"]

    request = submit(worktree, "stopped")
    waiting = submit(next_worktree, "next")
    evidence_args = ("--outcome", "unknown", "--evidence",
                     "fixture workload and descendants observed stopped")
    reconcile = ("reconcile", request, *args, *evidence_args)
    operator = parse_json(run_cli(state, "init"))["operator"]
    with contextlib.closing(warp_drive.connect(state)) as db:
        sample = {"at": time.time(), "logical_cpus": 8, "cpu_busy": 0.05,
                  "memory_pressure": "warning"}
        with warp_drive.immediate_transaction(db):
            _, generation, _ = warp_drive.attach_helper(db, request, owner, "old-helper")
            warp_drive.host_sample(db, source="fixture", fixture=sample)
            check(warp_drive.scheduler_pass(db, sample=sample)["granted"] == request,
                  "warning fixture did not reserve the light slot")
        release = (*reconcile, "--stopped-generation", str(generation))
        check("launched reservation" in run_cli(state, *release, ok=False).stderr,
              "unstarted claim was eligible for stopped-workload reconciliation")
        claim, _, _ = warp_drive.claim_launch(db, request, "old-helper", generation)
        warp_drive.mark_started(db, request, claim)
        check("expired unknown claim" in run_cli(state, *release, ok=False).stderr,
              "a live lease was eligible for stopped-workload reconciliation")
        with warp_drive.immediate_transaction(db):
            db.execute("UPDATE reservations SET heartbeat_at=? WHERE id=?",
                       (time.time() - warp_drive.HELPER_STALE_SECONDS - 1, request))
            warp_drive.monitor_reservations(db)
            warp_drive.attach_helper(db, waiting, owner, "next-helper")
            check(warp_drive.scheduler_pass(db, sample=sample)["granted"] is None,
                  "an uncertain launch did not retain its warning-mode slot")
        run_cli(state, *reconcile)
        candidate = parse_json(run_cli(state, "inspect", waiting))
        check(candidate["admission"]["request_context"]["wait_reason"] ==
              "memory warning light reservation limit reached",
              "an unverified unknown claim stopped consuming capacity")
        check("Helper generation changed" in run_cli(state, *reconcile, "--stopped-generation",
              str(generation + 1), ok=False).stderr, "wrong generation could release the claim")
        foreign_owner = {**owner, "session": uuid_text()}
        check("Only the current owner" in run_cli(state, "reconcile", request,
              *owner_args(foreign_owner), *evidence_args, "--stopped-generation", str(generation),
              ok=False).stderr,
              "a foreign owner could release the claim")
        check("recorded owner changed" in run_cli(state, "reconcile", request,
              *owner_args(foreign_owner), *evidence_args, "--stopped-generation", str(generation),
              "--actor", operator, ok=False).stderr, "operator could act on stale owner identity")
        check("not the configured operator" in run_cli(state, *release,
              "--actor", "unconfigured-actor", ok=False).stderr, "an unconfigured operator could release the claim")
        check("--actor requires --stopped-generation" in run_cli(state, *reconcile,
              "--actor", operator, ok=False).stderr, "operator bypassed the verified stop requirement")
        observed = warp_drive.current_request(db, request)
        released = parse_json(run_cli(state, *release, "--actor", operator))
        check(released["state"] == "finished" and released["wake_status"] == "pending",
              "verified stop did not release capacity and queue a wake")
        ended = warp_drive.current_request(db, request)
        check(ended["outcome"] == "unknown" and ended["exit_code"] is None and ended["ended_at"] is None
              and ended["launch_intent_at"] == observed["launch_intent_at"]
              and ended["reservation_claim"] == claim, "release altered the unknown result or launch history")
        run_cli(state, *release, ok=False)
        replay = run_cli(state, "attach", request, *args, ok=False)
        check(parse_json(replay)["outcome"] == "unknown", "attach did not return the existing unknown result")
        with warp_drive.immediate_transaction(db):
            sample["at"] = time.time()
            warp_drive.host_sample(db, source="fixture", fixture=sample)
            check(warp_drive.scheduler_pass(db, sample=sample)["granted"] == waiting,
                  "next light request did not receive an ordinary warning-mode grant")
        sender, route = uuid_text(), [owner]
        with patch.object(warp_drive.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as send:
            warp_drive.dispatch_pending_completions(state, route, "fake-cmux", sender)
            warp_drive.dispatch_pending_completions(state, route, "fake-cmux", sender)
        send.assert_called_once()
        command = send.call_args.args[0]
        check(command[3] == owner["surface"] and "exit result is unknown" in command[4],
              "stopped-workload wake did not preserve the exact owner and the unknown result")
        inspected = parse_json(run_cli(state, "inspect", request))
        diagnostic = inspected["reservation"]["helper_diagnostic"]
        check(diagnostic["classification"] == "finished" and
              "preserve the unknown exit result" in diagnostic["next_action"] and
              "accepted enrolled successor" in diagnostic["next_action"],
              "finished unknown claim omitted retirement guidance")
        releases = [event for event in inspected["events"] if event["kind"] == "stopped_workload_released"]
        check(len(releases) == 1 and releases[0]["data"]["actor"] == operator
              and sum(event["kind"] == "launch_intent" for event in inspected["events"]) == 1,
              "retry changed the release or launch history")


def test_cross_workspace_completion_wake(temp):
    state = temp / "cross-workspace-warp"
    hailing = temp / "cross-workspace-hailing"
    hailing.mkdir()
    worktree = temp / "cross-workspace-worktree"
    worktree.mkdir()
    owner = {"harness": "codex", "session": uuid_text(), "surface": uuid_text(),
             "workspace": uuid_text(), "started_at": 1.0}
    destination = {**owner, "surface": uuid_text(), "workspace": uuid_text(), "started_at": 2.0}
    plan = {"from_workspace": owner["workspace"], "old_owner_tuple": owner,
            "current_owner_tuple": destination}
    payload = json.dumps(plan, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(payload.encode()).hexdigest()
    with contextlib.closing(sqlite3.connect(hailing / "receipts.sqlite3")) as db, db:
        db.execute("CREATE TABLE custody_adoption_operations "
                   "(plan_json TEXT, plan_digest TEXT, apply_started_at REAL, state TEXT)")
        db.execute("INSERT INTO custody_adoption_operations VALUES (?, ?, ?, 'complete')",
                   (payload, digest, 12.0))
    worktree_id = uuid_text()
    first, second = uuid_text(), uuid_text()
    metadata = worktree.stat()
    with contextlib.closing(warp_drive.connect(state)) as db, warp_drive.immediate_transaction(db):
        db.execute("INSERT INTO worktrees(id,path,device,inode,order_position,created_at) VALUES (?,?,?,?,?,?)",
                   (worktree_id, str(worktree), metadata.st_dev, metadata.st_ino, 0, 1.0))
        for seq, request, finished_at in [(1, first, 11.0), (2, second, 13.0)]:
            db.execute("""INSERT INTO reservations
                (id,request_key,content_sha256,sequence,worktree_id,repo,worktree_path,
                 owner_harness,owner_session,owner_surface,size,family,workers,expected_runtime,
                 command_json,state,created_at,eligible_at,outcome,exit_code,ended_at,lease_active,wake_status)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (request, request, request, seq, worktree_id, str(worktree), str(worktree),
                 owner["harness"], owner["session"], owner["surface"], "light", "verify", 1, 60,
                 '["python3","-c","pass"]', "finished", 1.0, 1.0, "succeeded", 0, finished_at, 0, "pending"))
    item = {"placement": {"kind": "local"}, "freshness": {"state": "current"},
            "agents": [{"kind": "codex", "session_id": owner["session"], "state": "idle"}],
            "projections": [{"panel_id": destination["surface"], "workspace_id": destination["workspace"]}]}
    inventory = {"truncated": True, "owner_availability": {"agent_sessions": "available"}, "items": [item]}
    messages = []

    def run(args, **_kwargs):
        if args[1:3] == ["--json", "current"]:
            return subprocess.CompletedProcess(args, 0, json.dumps(inventory), "")
        messages.append(args)
        return subprocess.CompletedProcess(args, 0, "", "")

    sender = uuid_text()
    with patch.object(warp_drive, "hailing_state_dir", return_value=hailing), \
            patch.object(warp_drive.subprocess, "run", side_effect=run):
        check(not warp_drive.dispatch_pending_completions(state, [destination], "fake-cmux", sender),
              "a truncated inventory allowed a recovered completion")
        inventory["truncated"] = False
        inventory["items"].append(item)
        check(not warp_drive.dispatch_pending_completions(state, [destination], "fake-cmux", sender),
              "a competing projection allowed a recovered completion")
        inventory["items"].pop()
        warp_drive.dispatch_pending_completions(state, [destination], "fake-cmux", sender)
        warp_drive.dispatch_pending_completions(state, [destination], "fake-cmux", sender)
    check(len(messages) == 1 and messages[0][3] == destination["surface"] and second in messages[0][4],
          "only the future completion should use the recovered destination once")
    with contextlib.closing(warp_drive.connect(state)) as db:
        historical = warp_drive.current_request(db, first)
        moved = warp_drive.current_request(db, second)
        check(historical["wake_status"] == "pending" and moved["wake_status"] == "queued",
              "recovery changed historical wake state or failed to queue the future completion")
        check(moved["owner_surface"] == owner["surface"] and moved["outcome"] == "succeeded",
              "routing changed reservation ownership or completion evidence")


def test_transferred_completion_wake(temp):
    state = temp / "transfer-state"
    old_owner = {"harness": "codex", "session": uuid_text(), "surface": uuid_text()}
    new_owner = {"harness": "claude", "session": uuid_text(), "surface": uuid_text()}
    scheduler_surface = uuid_text()
    worktree = temp / "transfer-worktree"
    same_worktree = temp / "same-owner-worktree"
    worktree.mkdir()
    same_worktree.mkdir()
    started = temp / "child-started"
    release = temp / "child-release"
    log = temp / "fake-cmux.jsonl"
    hailing_dir = temp / "fake-hailing"
    hailing_dir.mkdir()
    targets = []
    for label, owner in (("same-owner", old_owner), ("transferred-owner", new_owner)):
        targets.append({"label": label, "harness": owner["harness"],
                        "session": owner["session"], "surface": owner["surface"],
                        "workspace": uuid_text(), "started_at": 1.0, "cutoff": 1.0})
    (hailing_dir / "config.json").write_text(json.dumps({"version": 1, "targets": targets,
        "remind_after": 60, "escalate_after": 120, "cooldown": 30, "interval": 10}))
    fake_cmux = temp / "fake-cmux"
    fake_cmux.write_text("""#!/usr/bin/env python3
import json, os, sys
lock_available = None
if os.environ.get('FAKE_DB_PATH'):
    import sqlite3
    db = sqlite3.connect(os.environ['FAKE_DB_PATH'], timeout=0.1)
    try:
        db.execute('BEGIN IMMEDIATE')
        db.commit()
        lock_available = True
    except sqlite3.OperationalError:
        lock_available = False
    db.close()
with open(os.environ['FAKE_CMUX_LOG'], 'a') as stream:
    stream.write(json.dumps({'argv': sys.argv[1:], 'surface_env': os.environ.get('CMUX_SURFACE_ID'),
                             'write_lock_available': lock_available}) + '\\n')
sys.exit(int(os.environ.get('FAKE_CMUX_EXIT', '0')))
""")
    fake_cmux.chmod(0o755)
    helper_env = {"WARP_DRIVE_HAILING_STATE": str(hailing_dir),
                  "FAKE_CMUX_LOG": str(log), "CMUX_SURFACE_ID": old_owner["surface"],
                  "CODEX_THREAD_ID": old_owner["session"]}
    scheduler_env = {**helper_env, "WARP_DRIVE_CMUX": str(fake_cmux),
                     "FAKE_DB_PATH": str(state / "warp-drive.sqlite3"),
                     "CMUX_SURFACE_ID": scheduler_surface}
    run_cli(state, "init")
    command_code = ("from pathlib import Path; import time; "
                    f"Path({str(started)!r}).touch(); "
                    f"gate=Path({str(release)!r}); "
                    "deadline=time.time()+15; "
                    "exec('while not gate.exists() and time.time()<deadline: time.sleep(0.02)')")
    request_key = uuid_text().lower()
    submitted = parse_json(run_cli(state, "submit", "--key", request_key,
        *owner_args(old_owner), "--size", "light", "--family", "verify", "--workers", "1",
        "--expected-runtime", "30", "--repo", worktree, "--worktree", worktree,
        "--", sys.executable, "-c", command_code, env=helper_env))
    request_id = submitted["request_id"]
    with contextlib.closing(warp_drive.connect(state)) as db:
        with warp_drive.immediate_transaction(db):
            warp_drive.attach_helper(db, request_id, old_owner, str(uuid.uuid4()))
            fixture = {"at": time.time(), "logical_cpus": 8, "cpu_busy": 0.05,
                       "memory_pressure": "normal", "swap_used_mb": 0.0,
                       "thermal_state": None, "availability": {"cpu": True,
                       "memory_pressure": True, "swap": True, "thermal": False}}
            warp_drive.host_sample(db, source="fixture", fixture=fixture)
            grant = warp_drive.scheduler_pass(db, sample=fixture)
            check(grant["granted"] == request_id, "transfer fixture reservation was not granted")

    attach_command = [sys.executable, str(ROOT / "warp_drive.py"), "--state-dir", str(state),
                      "attach", request_id, *owner_args(old_owner)]
    helper = subprocess.Popen(attach_command, text=True, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, env={**os.environ, **helper_env})
    deadline = time.time() + 10
    while time.time() < deadline and not started.exists():
        if helper.poll() is not None:
            break
        time.sleep(0.05)
    check(started.exists(), "real helper did not start the harmless child")
    operation = uuid_text()
    transfer = ("transfer", request_id, *owner_args(new_owner), "--completion-only",
                "--from-harness", old_owner["harness"], "--from-session", old_owner["session"],
                "--from-worktree", worktree, "--operation-id", operation, "--reason", "verify routed wake")
    refusal = run_cli(state, *transfer, "--from-surface", uuid_text(), env=helper_env, ok=False)
    check("Exact predecessor no longer owns" in refusal.stderr, "wrong predecessor surface was accepted")
    transfer = (*transfer, "--from-surface", old_owner["surface"])
    alias = run_cli(state, "transfer", request_key, *transfer[2:], env=helper_env, ok=False)
    check("requires the exact reservation ID" in alias.stderr, "UUID request key was accepted as a reservation ID")
    receipt = parse_json(run_cli(state, *transfer, env=helper_env))
    check(receipt["operation_id"] == operation and receipt["idempotent"] is False,
          "new transfer did not record its stable operation")
    release.touch()
    stdout, stderr = helper.communicate(timeout=20)
    check(helper.returncode == 0, f"helper failed after transfer: {stdout}\n{stderr}")
    check(not log.exists(), "helper sent completion instead of leaving it pending for the scheduler")
    transferred = parse_json(run_cli(state, "inspect", request_id))["reservation"]
    check(transferred["wake_status"] == "pending", "helper did not durably record its pending completion")
    run_cli(state, "scheduler", "--once", "--send", env=scheduler_env)
    messages = [json.loads(line) for line in log.read_text().splitlines()]
    check(len(messages) == 1, "completion did not queue exactly one native message")
    message = messages[0]
    check(message["argv"][0:2] == ["agent", "message"] and
          message["argv"][2] == new_owner["surface"], "completion was not routed to the transferred owner")
    check(message["surface_env"] == scheduler_surface,
          "scheduler sent from a surface other than its own distinct terminal")
    check(message["write_lock_available"] is True,
          "scheduler held a SQLite write transaction across the CMUX subprocess")
    check(request_id in message["argv"][3] and "warp-drive-complete-" in message["argv"][3],
          "completion message omitted the stable event identity")
    result = parse_json(run_cli(state, "inspect", request_id))["reservation"]
    check(result["wake_status"] == "queued", "queued completion was not distinguished from receipt")
    retry = parse_json(run_cli(state, *transfer, env=helper_env))
    check(retry["idempotent"] is True and retry["operation_id"] == operation,
          "retry after wake dispatch did not recognize the recorded transfer")
    refusal = run_cli(state, "transfer", request_id, *owner_args(old_owner), "--completion-only",
                      "--from-harness", new_owner["harness"], "--from-session", new_owner["session"],
                      "--from-surface", new_owner["surface"], "--from-worktree", worktree,
                      "--operation-id", uuid_text(),
                      "--reason", "cannot move a queued completion", env=helper_env, ok=False)
    check("completion dispatch has begun" in refusal.stderr, "already queued completion was transferred")
    check(log.read_text().count("\n") == 1, "reconciliation replayed a completion")

    def assert_hailing_source(target, sender_surface, label):
        monitor = hailing.Monitor(temp / "transfer-hailing-fixture")
        message_record = {"id": str(uuid.uuid4()), "recipient_surface_id": target["surface"],
                          "recipient_workspace_id": target["workspace"],
                          "sender_surface_id": sender_surface,
                          "sender_name": "warp-drive-scheduler", "created_at": time.time()}
        sources = monitor.source_messages(target, [message_record])
        check(len(sources) == 1, f"Hailing source filter rejected {label} from a distinct scheduler surface")
        self_message = dict(message_record, sender_surface_id=target["surface"])
        check(not monitor.source_messages(target, [self_message]),
              f"Hailing self-message guard did not reject {label}")

    assert_hailing_source(targets[1], scheduler_surface, "transferred-owner completion")

    same_result = parse_json(run_cli(state, "submit", "--key", "same-owner-completion",
        *owner_args(old_owner), "--size", "light", "--family", "verify", "--workers", "1",
        "--expected-runtime", "30", "--repo", same_worktree, "--worktree", same_worktree,
        "--", sys.executable, "-c", "pass", env=helper_env))
    same_id = same_result["request_id"]
    with contextlib.closing(warp_drive.connect(state)) as db:
        with warp_drive.immediate_transaction(db):
            warp_drive.attach_helper(db, same_id, old_owner, str(uuid.uuid4()))
            sample = {"at": time.time(), "logical_cpus": 8, "cpu_busy": 0.05,
                      "memory_pressure": "normal", "swap_used_mb": 0.0,
                      "thermal_state": None, "availability": {"cpu": True,
                      "memory_pressure": True, "swap": True, "thermal": False}}
            warp_drive.host_sample(db, source="fixture", fixture=sample)
            check(warp_drive.scheduler_pass(db, sample=sample)["granted"] == same_id,
                  "same-owner completion fixture was not granted")
    run_cli(state, "attach", same_id, *owner_args(old_owner), timeout=10, env=helper_env)
    check(parse_json(run_cli(state, "inspect", same_id))["reservation"]["wake_status"] == "pending",
          "same-owner helper did not leave completion pending")
    run_cli(state, "scheduler", "--once", "--send", env=scheduler_env)
    messages = [json.loads(line) for line in log.read_text().splitlines()]
    check(len(messages) == 2 and messages[1]["argv"][2] == old_owner["surface"],
          "scheduler did not route same-owner completion through native inbox")
    assert_hailing_source(targets[0], scheduler_surface, "same-owner completion")

    def finished_pending(key, owner, path):
        request, helper_id, generation = prepare_reserved_command(state, owner, key, path,
                                                                  temp / (key + ".unused-marker"))
        with contextlib.closing(warp_drive.connect(state)) as db:
            claim, _command, _cwd = warp_drive.claim_launch(db, request, helper_id, generation)
            warp_drive.record_completion(db, request, claim, 0)
        return request

    recovery_path = temp / "recovery-worktree"
    recovery_path.mkdir()
    recovery_id = finished_pending("capability-recovery", new_owner, recovery_path)
    empty_path = temp / "empty-path"
    empty_path.mkdir()
    no_capability = {**scheduler_env, "WARP_DRIVE_CMUX": "", "PATH": str(empty_path)}
    run_cli(state, "scheduler", "--once", "--send", env=no_capability)
    check(parse_json(run_cli(state, "inspect", recovery_id))["reservation"]["wake_status"] in ("pending", "unavailable"),
          "missing CMUX capability was not retained for a later scheduler pass")
    run_cli(state, "scheduler", "--once", "--send", env=scheduler_env)
    check(parse_json(run_cli(state, "inspect", recovery_id))["reservation"]["wake_status"] == "queued",
          "scheduler restart did not deliver a previously unavailable completion")

    uncertain_path = temp / "uncertain-worktree"
    uncertain_path.mkdir()
    uncertain_id = finished_pending("uncertain-wake", new_owner, uncertain_path)
    run_cli(state, "scheduler", "--once", "--send", env={**scheduler_env, "FAKE_CMUX_EXIT": "23"})
    check(parse_json(run_cli(state, "inspect", uncertain_id))["reservation"]["wake_status"] == "uncertain",
          "failed external completion attempt was not marked uncertain")
    run_cli(state, "scheduler", "--once", "--send", env=scheduler_env)
    check(len([json.loads(line) for line in log.read_text().splitlines()]) == 4,
          "uncertain CMUX send was automatically repeated")


def test_missing_owner_completion_route_diagnostics_and_recovery(temp):
    state = temp / "missing-owner-route-state"
    run_cli(state, "init")
    owner = {"harness": "codex", "session": uuid_text(), "surface": uuid_text()}
    worktree = temp / "missing-owner-route-worktree"
    worktree.mkdir()
    request_id, helper_id, generation = prepare_reserved_command(
        state, owner, "missing-owner-route", worktree, temp / "unused-completion-marker")
    with contextlib.closing(warp_drive.connect(state)) as db:
        claim, _command, _cwd = warp_drive.claim_launch(db, request_id, helper_id, generation)
        warp_drive.record_completion(db, request_id, claim, 0)

    hailing_dir = temp / "missing-owner-route-hailing"
    hailing_dir.mkdir()
    config_path = hailing_dir / "config.json"
    config_path.write_text(json.dumps({"version": 1, "targets": [], "remind_after": 60,
                                      "escalate_after": 120, "cooldown": 30, "interval": 10}))
    send_log = temp / "missing-owner-route-cmux.jsonl"
    fake_cmux = temp / "missing-owner-route-cmux"
    fake_cmux.write_text("""#!/usr/bin/env python3
import json, os, sys
with open(os.environ['WARP_DRIVE_ROUTE_LOG'], 'a') as stream:
    stream.write(json.dumps(sys.argv[1:]) + '\\n')
""")
    fake_cmux.chmod(0o755)
    scheduler_surface = uuid_text()
    send_env = {"WARP_DRIVE_HAILING_STATE": str(hailing_dir),
                "WARP_DRIVE_CMUX": str(fake_cmux),
                "WARP_DRIVE_ROUTE_LOG": str(send_log),
                "CMUX_SURFACE_ID": scheduler_surface}

    status = parse_json(run_cli(state, "status", env=send_env))
    doctor = parse_json(run_cli(state, "doctor", env=send_env))
    inspected = parse_json(run_cli(state, "inspect", request_id, env=send_env))["reservation"]
    gap = status["completion_route_gaps"][0]
    check(gap["status"] == "missing_exact_hailing_route" and
          gap["request_ids"] == [request_id] and
          gap["owner_setup_action"] ==
          f"hailing-frequencies enroll --harness codex --surface {owner['surface']} "
          f"--session {owner['session']} --label warp-drive-owner" and
          "warp-drive transfer REQUEST_ID" in gap["handoff_action"],
          "status omitted the missing owner route, affected ID or supported recovery actions")
    check(doctor["completion_route_gaps"][0]["request_ids"] == [request_id] and
          doctor["pending_completion_wakes"] == 1 and
          inspected["completion_route"]["status"] == "missing_exact_hailing_route",
          "doctor or inspect did not expose the missing owner route")

    run_cli(state, "scheduler", "--once", "--send", env=send_env)
    check(parse_json(run_cli(state, "inspect", request_id, env=send_env))["reservation"][
          "wake_status"] == "pending",
          "completion was not retained while the exact owner route was unavailable")
    target = {**owner, "workspace": uuid_text(), "started_at": time.time(),
              "cutoff": time.time()+3600, "label": "warp-drive-owner"}
    config_path.write_text(json.dumps({"version": 1, "targets": [target], "remind_after": 60,
                                      "escalate_after": 120, "cooldown": 30, "interval": 10}))
    enrolled_status = parse_json(run_cli(state, "status", env=send_env))
    enrolled_inspect = parse_json(run_cli(state, "inspect", request_id, env=send_env))["reservation"]
    check(not enrolled_status["completion_route_gaps"] and
          enrolled_inspect["completion_route"]["status"] == "enrolled",
          "status did not recognize recovery of the exact Hailing owner route")
    run_cli(state, "scheduler", "--once", "--send", env=send_env)
    messages = [json.loads(line) for line in send_log.read_text().splitlines()]
    final = parse_json(run_cli(state, "inspect", request_id, env=send_env))["reservation"]
    check(len(messages) == 1 and messages[0][0:3] == ["agent", "message", owner["surface"]] and
          request_id in messages[0][3] and final["wake_status"] == "queued" and
          not parse_json(run_cli(state, "doctor", env=send_env))["completion_route_gaps"],
          "existing sending scheduler did not retry the durable completion after owner enrollment")


def test_completion_backlog_connection_bound(temp):
    state = temp / "completion-backlog-state"
    run_cli(state, "init")
    worktree = temp.resolve()
    stat = worktree.stat()
    worktree_id = str(uuid.uuid4())
    owner_session, owner_surface = uuid_text(), uuid_text()
    inserted_at = time.time()
    with contextlib.closing(warp_drive.connect(state)) as db:
        with warp_drive.immediate_transaction(db):
            db.execute("INSERT INTO worktrees(id,path,device,inode,order_position,created_at) VALUES (?,?,?,?,?,?)",
                       (worktree_id, str(worktree), stat.st_dev, stat.st_ino, 0, inserted_at))
            rows = []
            for sequence in range(1, 2001):
                rows.append((str(uuid.uuid4()), f"unavailable-{sequence}", f"sha-{sequence}",
                    sequence, worktree_id, str(worktree), str(worktree), "codex", owner_session,
                    owner_surface, "light", "verify", 1, 60, '["python3","-c","pass"]',
                    "finished", inserted_at, inserted_at, "succeeded", 0, inserted_at, 0,
                    "unavailable", "owner is not enrolled"))
            db.executemany("""INSERT INTO reservations
                (id,request_key,content_sha256,sequence,worktree_id,repo,worktree_path,
                 owner_harness,owner_session,owner_surface,size,family,workers,expected_runtime,
                 command_json,state,created_at,eligible_at,outcome,exit_code,ended_at,lease_active,
                 wake_status,wake_detail) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", rows)

    original_connect = warp_drive.connect
    original_targets = warp_drive.read_hailing_targets
    original_cmux = warp_drive.cmux_executable
    original_sender = warp_drive.observed_sender_surface
    original_hailing_state = warp_drive.hailing_state_dir
    connect_calls = []
    target_reads = []
    cmux_reads = []
    sender_reads = []
    no_hailing = temp / "no-hailing-for-backlog"

    def counted_connect(path):
        connect_calls.append(path)
        return original_connect(path)

    def counted_targets():
        target_reads.append(1)
        return original_targets()

    def no_cmux():
        cmux_reads.append(1)
        return None

    def no_sender():
        sender_reads.append(1)
        return uuid_text()

    warp_drive.connect = counted_connect
    warp_drive.read_hailing_targets = counted_targets
    warp_drive.cmux_executable = no_cmux
    warp_drive.observed_sender_surface = no_sender
    warp_drive.hailing_state_dir = lambda: no_hailing
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            warp_drive.scheduler(state, once=True, send=True)
    finally:
        warp_drive.connect = original_connect
        warp_drive.read_hailing_targets = original_targets
        warp_drive.cmux_executable = original_cmux
        warp_drive.observed_sender_surface = original_sender
        warp_drive.hailing_state_dir = original_hailing_state
    check(len(connect_calls) <= 2,
          f"2,000 undeliverable completions opened {len(connect_calls)} database connections")
    check(len(target_reads) == len(cmux_reads) == len(sender_reads) == 1,
          "scheduler did not cache enrollment and sender capability once per pass")
    with contextlib.closing(original_connect(state)) as db:
        count = db.execute("SELECT count(*) FROM reservations WHERE state='finished' AND wake_status='unavailable'").fetchone()[0]
    check(count == 2000, "undeliverable rows were mutated while the scheduler skipped them")


def test_notification_send_pacing(temp):
    state = temp / "notification-pacing-state"
    run_cli(state, "init")
    worktree = temp.resolve()
    stat = worktree.stat()
    worktree_id = str(uuid.uuid4())
    owner = {"harness": "codex", "session": uuid_text(), "surface": uuid_text()}
    engineer = {"harness": "claude", "session": uuid_text(), "surface": uuid_text()}
    scheduler_surface = uuid_text()
    inserted_at = time.time()
    completion_ids = [str(uuid.uuid4()) for _ in range(20)]
    incident_ids = []
    with contextlib.closing(warp_drive.connect(state)) as db:
        with warp_drive.immediate_transaction(db):
            db.execute("INSERT INTO worktrees(id,path,device,inode,order_position,created_at) VALUES (?,?,?,?,?,?)",
                       (worktree_id, str(worktree), stat.st_dev, stat.st_ino, 0, inserted_at))
            rows = []
            for sequence, request_id in enumerate(completion_ids, start=1):
                rows.append((request_id, f"paced-{sequence}", f"paced-sha-{sequence}",
                    sequence, worktree_id, str(worktree), str(worktree), owner["harness"],
                    owner["session"], owner["surface"], "light", "verify", 1, 60,
                    '["python3","-c","pass"]', "finished", inserted_at, inserted_at,
                    "succeeded", 0, inserted_at + sequence, 0, "pending", None))
            db.executemany("""INSERT INTO reservations
                (id,request_key,content_sha256,sequence,worktree_id,repo,worktree_path,
                 owner_harness,owner_session,owner_surface,size,family,workers,expected_runtime,
                 command_json,state,created_at,eligible_at,outcome,exit_code,ended_at,lease_active,
                 wake_status,wake_detail) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", rows)
            for index in range(5):
                incident_ids.append(warp_drive.record_incident(
                    db, f"paced-engineer-notice-{index}", {"notice": index}))

    hailing_dir = temp / "paced-hailing"
    hailing_dir.mkdir()
    targets = [
        {**owner, "workspace": uuid_text(), "started_at": inserted_at, "cutoff": inserted_at + 3600},
        {**engineer, "workspace": uuid_text(), "started_at": inserted_at, "cutoff": inserted_at + 3600,
         "label": "warp-drive-engineer"},
    ]
    (hailing_dir / "config.json").write_text(json.dumps({"version": 1, "targets": targets,
        "remind_after": 60, "escalate_after": 120, "cooldown": 30, "interval": 10}))
    log = temp / "paced-cmux.jsonl"
    fake_cmux = temp / "paced-cmux"
    fake_cmux.write_text("""#!/usr/bin/env python3
import json, os, sys
with open(os.environ['WARP_DRIVE_PACED_LOG'], 'a') as stream:
    stream.write(json.dumps(sys.argv[1:]) + '\\n')
""")
    fake_cmux.chmod(0o755)

    variables = {"WARP_DRIVE_HAILING_STATE": str(hailing_dir), "WARP_DRIVE_CMUX": str(fake_cmux),
                 "WARP_DRIVE_PACED_LOG": str(log), "CMUX_SURFACE_ID": scheduler_surface}
    previous = {key: os.environ.get(key) for key in variables}
    try:
        os.environ.update(variables)
        for pass_number in range(20):
            before = len(log.read_text().splitlines()) if log.exists() else 0
            with contextlib.redirect_stdout(io.StringIO()):
                warp_drive.scheduler(state, once=True, send=True)
            messages = [json.loads(line) for line in log.read_text().splitlines()]
            added = messages[before:]
            check(len(added) <= 2,
                  f"scheduler pass {pass_number + 1} emitted {len(added)} notifications, above the two-category cap")
            check(sum("warp-drive-complete-" in message[-1] for message in added) <= 1,
                  "scheduler pass emitted multiple completion messages")
            check(sum("Warp-drive incident " in message[-1] for message in added) <= 1,
                  "scheduler pass emitted multiple engineer incident messages")
            if pass_number == 0:
                check(len(added) == 2, "first scheduler pass did not demonstrate both paced send categories")
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    messages = [json.loads(line)[-1] for line in log.read_text().splitlines()]
    completion_messages = [message for message in messages if "warp-drive-complete-" in message]
    incident_messages = [message for message in messages if "Warp-drive incident " in message]
    check(len(completion_messages) == len(completion_ids) and
          all(sum(request_id in message for message in completion_messages) == 1
              for request_id in completion_ids),
          "paced completion backlog did not drain once per stable event identity")
    check(len(incident_messages) == len(incident_ids) and
          all(sum(incident_id in message for message in incident_messages) == 1
              for incident_id in incident_ids),
          "paced incident backlog did not drain without duplicate sends")
    with contextlib.closing(warp_drive.connect(state)) as db:
        pending = db.execute("SELECT count(*) FROM reservations WHERE state='finished' AND wake_status IN ('pending','unavailable')").fetchone()[0]
        queued = db.execute("SELECT count(*) FROM reservations WHERE state='finished' AND wake_status='queued'").fetchone()[0]
        incident_queued = db.execute("SELECT count(*) FROM incidents WHERE notification_status='queued'").fetchone()[0]
    check(pending == 0 and queued == 20 and incident_queued == 5,
          "repeated scheduler passes did not safely drain the eligible notification backlogs")


def test_engineer_unavailable_retry_and_send_error_isolation(temp):
    state = temp / "engineer-retry-state"
    run_cli(state, "init")
    targets = [{"label": "warp-drive-engineer", "harness": "claude",
                "session": uuid_text(), "surface": uuid_text(), "workspace": uuid_text(),
                "started_at": 1.0, "cutoff": 1.0}]
    log = temp / "fake-engineer-cmux.jsonl"
    fake_cmux = temp / "fake-engineer-cmux"
    fake_cmux.write_text("""#!/usr/bin/env python3
import json, os, sys
with open(os.environ['FAKE_ENGINEER_LOG'], 'a') as stream:
    stream.write(json.dumps(sys.argv[1:]) + '\\n')
sys.exit(int(os.environ.get('FAKE_ENGINEER_EXIT', '0')))
""")
    fake_cmux.chmod(0o755)
    first_id, second_id, uncertain_id = [], [], []
    with contextlib.closing(warp_drive.connect(state)) as db:
        with warp_drive.immediate_transaction(db):
            first_id.append(warp_drive.record_incident(db, "engineer-before-enrollment", {"case": 1}))
            second_id.append(warp_drive.record_incident(db, "engineer-cli-unavailable", {"case": 2}))
            db.execute("UPDATE incidents SET notification_status='unavailable',notification_detail='no target' WHERE id=?",
                       (second_id[0],))

    no_target = warp_drive.deliver_open_incidents(state, [], str(fake_cmux))
    check(no_target == [], "engineer send ran without an enrolled target")
    hailing_dir = temp / "engineer-hailing"
    hailing_dir.mkdir()
    malformed = {"label": "bad-target", "harness": "codex", "session": None,
                 "surface": None, "workspace": None, "started_at": "bad", "cutoff": None}
    config = {"version": 1, "targets": [malformed, *targets], "remind_after": 60,
              "escalate_after": 120, "cooldown": 30, "interval": 10}
    (hailing_dir / "config.json").write_text(json.dumps(config))
    original_hailing_state = warp_drive.hailing_state_dir
    original_log = os.environ.get("FAKE_ENGINEER_LOG")
    warp_drive.hailing_state_dir = lambda: hailing_dir
    os.environ["FAKE_ENGINEER_LOG"] = str(log)
    try:
        loaded_targets = warp_drive.read_hailing_targets()
        check(loaded_targets == targets, "malformed Hailing target fields were not skipped safely")
        first_delivered = warp_drive.deliver_open_incidents(state, loaded_targets, str(fake_cmux))
        second_delivered = warp_drive.deliver_open_incidents(state, loaded_targets, str(fake_cmux))
        delivered = first_delivered + second_delivered
        check(len(first_delivered) == len(second_delivered) == 1 and
              all(item["status"] == "queued" for item in delivered),
              "previously unavailable engineer notices did not retry after enrollment and CLI recovery")
        with contextlib.closing(warp_drive.connect(state)) as db:
            with warp_drive.immediate_transaction(db):
                uncertain_id.append(warp_drive.record_incident(db, "engineer-uncertain-send", {"case": 3}))
        os.environ["FAKE_ENGINEER_EXIT"] = "23"
        uncertain_result = warp_drive.deliver_open_incidents(state, loaded_targets, str(fake_cmux))
        os.environ.pop("FAKE_ENGINEER_EXIT", None)
    finally:
        warp_drive.hailing_state_dir = original_hailing_state
        os.environ.pop("FAKE_ENGINEER_EXIT", None)
        if original_log is None:
            os.environ.pop("FAKE_ENGINEER_LOG", None)
        else:
            os.environ["FAKE_ENGINEER_LOG"] = original_log
    check(len(uncertain_result) == 1 and uncertain_result[0]["status"] == "uncertain",
          "nonzero external CMUX result was treated as safely retryable")
    with contextlib.closing(warp_drive.connect(state)) as db:
        status = db.execute("SELECT notification_status FROM incidents WHERE id=?",
                            (uncertain_id[0],)).fetchone()[0]
    check(status == "uncertain", "uncertain engineer delivery was not retained as terminal")
    messages_before = len(log.read_text().splitlines())
    warp_drive.deliver_open_incidents(state, loaded_targets, str(fake_cmux))
    check(len(log.read_text().splitlines()) == messages_before,
          "uncertain engineer CMUX attempt was blindly retried")

    error_state = temp / "send-error-state"
    run_cli(error_state, "init")
    originals = {name: getattr(warp_drive, name) for name in
                 ("read_hailing_targets", "cmux_executable", "observed_sender_surface",
                  "dispatch_pending_completions", "deliver_open_incidents", "hailing_state_dir")}
    warp_drive.read_hailing_targets = lambda: []
    warp_drive.cmux_executable = lambda: None
    warp_drive.observed_sender_surface = lambda: None
    warp_drive.hailing_state_dir = lambda: temp / "no-hailing"
    warp_drive.dispatch_pending_completions = lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("completion send fixture"))
    warp_drive.deliver_open_incidents = lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("incident send fixture"))
    stderr = io.StringIO()
    try:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(stderr):
            result = warp_drive.scheduler(error_state, once=True, send=True)
    finally:
        for name, value in originals.items():
            setattr(warp_drive, name, value)
    check(result["ready_count"] == 0 and "completion send pass failed" in stderr.getvalue() and
          "incident send pass failed" in stderr.getvalue(),
          "send-path errors stopped the scheduler pass instead of being reported and isolated")


def test_opencode_native_owner_identity(temp):
    state = temp / "opencode-owner-state"
    worktree = temp / "opencode-owner-worktree"
    worktree.mkdir()
    run_cli(state, "init")
    first = {"harness": "opencode", "session": "ses_AaZ9", "surface": uuid_text()}
    second = {"harness": "opencode", "session": "ses_NeWCase7", "surface": uuid_text()}
    canonical = warp_drive.canonical_owner(first["harness"], first["session"], first["surface"].lower())
    check(canonical["session"] == "ses_AaZ9" and canonical["surface"] == first["surface"],
          "OpenCode native session case was changed or surface UUID stopped canonicalizing")
    hailing_dir = temp / "opencode-hailing"
    hailing_dir.mkdir()
    target = {"label": "native-opencode", "harness": "opencode", "session": first["session"],
              "surface": first["surface"], "workspace": uuid_text(), "started_at": 1.0, "cutoff": 1.0}
    (hailing_dir / "config.json").write_text(json.dumps({"version": 1, "targets": [target]}))
    owner_env = {"WARP_DRIVE_HAILING_STATE": str(hailing_dir)}
    for invalid in ("ses_", "SES_AaZ9", uuid_text(), "ses_bad-value"):
        try:
            warp_drive.canonical_owner("opencode", invalid, first["surface"])
        except warp_drive.WarpError:
            pass
        else:
            raise AssertionError(f"invalid OpenCode session namespace was accepted: {invalid}")

    submitted = parse_json(run_cli(state, "submit", "--key", "opencode-exact-owner", *owner_args(first),
        "--size", "light", "--family", "verify-opencode", "--workers", "1", "--expected-runtime", "30",
        "--repo", worktree, "--worktree", worktree, "--", sys.executable, "-c", "pass", env=owner_env))
    request_id = submitted["request_id"]
    duplicate = parse_json(run_cli(state, "submit", "--key", "opencode-exact-owner", *owner_args(first),
        "--size", "light", "--family", "verify-opencode", "--workers", "1", "--expected-runtime", "30",
        "--repo", worktree, "--worktree", worktree, "--", sys.executable, "-c", "pass", env=owner_env))
    check(duplicate["request_id"] == request_id,
          "identical OpenCode request key did not deduplicate to the original reservation")
    altered_case = dict(first, session="ses_aaz9")
    changed_owner = run_cli(state, "submit", "--key", "opencode-exact-owner", *owner_args(altered_case),
        "--size", "light", "--family", "verify-opencode", "--workers", "1", "--expected-runtime", "30",
        "--repo", worktree, "--worktree", worktree, "--", sys.executable, "-c", "pass",
        env=owner_env, ok=False)
    check(changed_owner.returncode != 0,
          "case-changed OpenCode owner reused the original stable request key")
    with contextlib.closing(warp_drive.connect(state)) as db:
        with warp_drive.immediate_transaction(db):
            warp_drive.attach_helper(db, request_id, first, str(uuid.uuid4()))
    admitted = run_fixture_pass(state, 0.05)
    check(admitted["granted"] == request_id,
          "exact OpenCode owner reservation was not admitted by the existing fixture host policy")
    run_cli(state, "attach", request_id, *owner_args(first), timeout=20)
    check(parse_json(run_cli(state, "inspect", request_id))["reservation"]["state"] == "finished",
          "exact OpenCode owner could not attach and finish the harmless reserved command")
    route_log = temp / "opencode-route.jsonl"
    fake_cmux = temp / "opencode-cmux"
    fake_cmux.write_text("""#!/usr/bin/env python3
import json, os, sys
with open(os.environ['WARP_DRIVE_ROUTE_LOG'], 'a') as stream:
    stream.write(json.dumps({'argv': sys.argv[1:], 'surface': os.environ.get('CMUX_SURFACE_ID')}) + '\\n')
""")
    fake_cmux.chmod(0o755)
    scheduler_surface = uuid_text()
    scheduler_env = {"WARP_DRIVE_HAILING_STATE": str(hailing_dir), "WARP_DRIVE_CMUX": str(fake_cmux),
                     "WARP_DRIVE_ROUTE_LOG": str(route_log), "CMUX_SURFACE_ID": scheduler_surface}
    original_hailing_state = warp_drive.hailing_state_dir
    warp_drive.hailing_state_dir = lambda: hailing_dir
    try:
        targets = warp_drive.read_hailing_targets()
        check(len(targets) == 1 and warp_drive.hailing_target_for_owner(first, targets) == target,
              "native OpenCode Hailing target did not preserve exact owner correlation")
        check(warp_drive.hailing_target_for_owner(dict(first, session="ses_aaz9"), targets) is None,
              "Hailing owner correlation ignored case-sensitive OpenCode session identity")
        with contextlib.closing(warp_drive.connect(state)) as db:
            row = warp_drive.current_request(db, request_id)
            route = warp_drive.completion_route_info(row, targets)
            check(route["status"] == "enrolled" and route["owner"]["session"] == "ses_AaZ9",
                  "finished request lost exact OpenCode Hailing route")
        rejected = run_cli(state, "transfer", request_id, *owner_args(second), "--from-session", "ses_aaz9",
                           "--reason", "must preserve exact OpenCode owner", ok=False)
        check(rejected.returncode != 0, "transfer accepted a case-changed prior OpenCode owner")
        transferred = parse_json(run_cli(state, "transfer", request_id, *owner_args(second),
            "--from-session", first["session"], "--reason", "exact native OpenCode handoff"))
        check(transferred["to"]["session"] == "ses_NeWCase7",
              "transfer changed or rejected exact OpenCode native session case")
        with contextlib.closing(warp_drive.connect(state)) as db:
            row = warp_drive.current_request(db, request_id)
            route = warp_drive.completion_route_info(row, targets)
            check(route["status"] == "missing_exact_hailing_route" and
                  route["owner"]["session"] == "ses_NeWCase7",
                  "transferred owner borrowed the previous owner's exact Hailing route")
        run_cli(state, "scheduler", "--once", "--send", env=scheduler_env)
        check(not route_log.exists(), "completion was routed to the previous OpenCode owner after transfer")
        new_target = {**target, **second, "workspace": uuid_text()}
        (hailing_dir / "config.json").write_text(json.dumps({"version": 1, "targets": [new_target]}))
        run_cli(state, "scheduler", "--once", "--send", env=scheduler_env)
        run_cli(state, "scheduler", "--once", "--send", env=scheduler_env)
        messages = [json.loads(line) for line in route_log.read_text().splitlines()]
        check(len(messages) == 1 and messages[0]["argv"][0:3] == ["agent", "message", second["surface"]] and
              messages[0]["surface"] == scheduler_surface and request_id in messages[0]["argv"][3],
              "completion was not deduplicated and routed through fake native CMUX to the exact new owner")
    finally:
        warp_drive.hailing_state_dir = original_hailing_state

def test_cpu_attribution(temp):
    state = temp / "cpu-attribution"
    at = time.time()
    started = int(at) - 60

    def process(parent, cpu, command, identity=started):
        return {"parent": parent, "started": identity, "cpu_seconds": cpu, "command": command}

    observer = warp_drive.CpuAttribution()
    with contextlib.closing(warp_drive.connect(state)) as db:
        def observe(clock, processes, roots=None):
            if roots is None:
                roots = {"known": (10, started, started)}
            with warp_drive.immediate_transaction(db):
                observer.observe(db, processes, roots, at + clock, clock, 1, 60)

        def scan(managed_cpu, unmanaged_cpu):
            return {10: process(1, 0, "root"), 11: process(10, managed_cpu, "child"),
                    20: process(1, unmanaged_cpu, "independent")}

        observe(0, scan(0, 0))
        check(warp_drive.attribution_status(db, at)["state"] == "warming_up", "missing first sample state")
        observe(30, scan(15, 60))
        status = parse_json(run_cli(state, "status"))["cpu_attribution"]
        check(status["managed_cores"] == 0.5 and status["unmanaged_cores"] == 2,
              "status did not separate the descendant and unrelated process")
        check(status["top_unmanaged"][0]["pid"] == 20, "status lost the sustained process")
        check(not db.execute("SELECT id FROM incidents").fetchone(), "incident opened too early")
        reparented = scan(75, 120)
        reparented[11]["parent"] = 1
        reparented[30] = process(1, 80, "ambiguous", started + 50)
        roots = {"known": (10, started, started), "legacy": (None, None, started + 49.5)}
        observe(60, reparented, roots)
        observe(90, {**reparented, 11: process(1, 135, "child"),
                     20: process(1, 180, "independent"),
                     30: process(1, 140, "ambiguous", started + 50)}, roots)
        split = warp_drive.attribution_status(db, at + 90)
        check(split["managed_cores"] == 2 and split["unclassified_cores"] == 2 and split["unknown_launches"] == 1,
              "reparented worker or potentially managed legacy process was misclassified")
        incident = db.execute("SELECT id,status FROM incidents").fetchall()
        check(len(incident) == 1 and incident[0]["status"] == "open" and
              db.execute("SELECT condition_key FROM incidents").fetchone()[0].startswith("unmanaged-cpu:20:"),
              "unrelated CPU streak was lost or managed or ambiguous work opened an incident")
        observer = warp_drive.CpuAttribution()
        restarted = {**reparented, 11: process(1, 195, "child"), 20: process(1, 240, "independent")}
        observe(120, restarted, roots)
        observe(150, {**restarted, 11: process(1, 255, "child"), 20: process(1, 300, "independent")}, roots)
        split = warp_drive.attribution_status(db, at + 150)
        check(split["managed_cores"] == 2 and split["unmanaged_cores"] == 2,
              "scheduler restart lost the observed identity of the reparented worker")
        observe(180, None)
        check(db.execute("SELECT status FROM incidents").fetchone()[0] == "open",
              "scan failure incorrectly resolved the incident")
        observe(210, {20: process(1, 4, "reused", started + 120)}, roots={})
        check(warp_drive.get_setting(db, "cpu_attribution_ownership") == {},
              "ownership for completed reservations was retained")
        check(db.execute("SELECT status FROM incidents").fetchone()[0] == "resolved",
              "PID reuse did not resolve the departed process's incident")
        check(warp_drive.attribution_status(db, at + 210)["state"] == "warming_up",
              "observation after an unavailable scan needs a fresh baseline")
        check(warp_drive.attribution_status(db, at + 271)["state"] == "stale", "old split was not expired")


def wrong_head_diagnostics(refusal, worktree):
    lines = [f"Wrong-head preflight refusal (exit {refusal.returncode}): {refusal.stderr.strip()[:800]!r}"]
    probes = (
        (("--show-toplevel",), warp_drive.PREFLIGHT_GIT_ROOT_TIMEOUT_SECONDS),
        (("--verify", "HEAD"), warp_drive.PREFLIGHT_TIMEOUT_SECONDS),
    )
    for args, timeout in probes:
        started = time.monotonic()
        try:
            result = subprocess.run(
                ["/usr/bin/git", "rev-parse", *args], cwd=worktree,
                env={"PATH": os.defpath, "LC_ALL": "C"}, stdin=subprocess.DEVNULL,
                capture_output=True, encoding="utf-8", errors="replace",
                timeout=timeout,
            )
            detail = (f"exit {result.returncode}, stdout={result.stdout.strip()[:400]!r}, "
                      f"stderr={result.stderr.strip()[:400]!r}")
        except subprocess.TimeoutExpired:
            detail = f"timed out after {timeout}s"
        except OSError as exc:
            detail = f"could not run: {str(exc)[:400]}"
        lines.append(f"Post-failure git rev-parse {' '.join(args)} ({time.monotonic() - started:.3f}s): {detail}")
    return "\n".join(lines)


def test_builtin_preflight(temp):
    worktree = temp / "preflight-worktree"
    worktree.mkdir()
    worktree = worktree.resolve()
    subprocess.run(["git", "init", "--quiet"], cwd=worktree, check=True)

    def commit(message):
        subprocess.run(["git", "-c", "user.name=Warp Verify", "-c", "user.email=warp@example.test",
                        "-c", "commit.gpgsign=false", "commit", "--allow-empty", "-qm", message],
                       cwd=worktree, check=True)
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=worktree, text=True).strip()

    head = commit("initial")
    state = temp / "preflight-state"
    owner = {"harness": "codex", "session": uuid_text(), "surface": uuid_text()}

    def submit(key, *argv, options=(), ok=True):
        return run_cli(state, "submit", "--key", key, *owner_args(owner),
                       "--size", "light", "--family", "verify-preflight", "--workers", "1",
                       "--expected-runtime", "10", "--worktree", worktree,
                       *options, "--", *argv, ok=ok)

    checked = ("--check-paths",)
    pinned = ("--expect-head", head)
    missing_run = run_cli(state, "run", "--key", "missing-run", *owner_args(owner),
                          "--size", "light", "--family", "verify-preflight", "--workers", "1",
                          "--expected-runtime", "10", "--worktree", worktree, *checked,
                          "--", "./absent", ok=False)
    check("Executable is missing" in missing_run.stderr, "run bypassed the submission check")
    batch = temp / "preflight-batch.json"
    batch_executable = worktree / "batch-phase"
    batch_executable.write_text("#!/bin/sh\nexit 0\n")
    batch_executable.chmod(0o700)
    valid_item = {**owner, "key": "batch-valid", "size": "light", "family": "verify-preflight",
                  "workers": 1, "expected_runtime": 10, "worktree": str(worktree),
                  "command": ["./batch-phase"], "check_paths": True}
    invalid_item = {**valid_item, "key": "batch-invalid", "command": ["./absent"]}
    batch.write_text(json.dumps([valid_item, invalid_item]))
    batch_refusal = run_cli(state, "batch", "--file", batch, ok=False)
    check("Executable is missing" in batch_refusal.stderr and "batch-invalid" in batch_refusal.stderr,
          f"batch did not refuse the invalid item: {batch_refusal.stderr}")
    script = worktree / "script.sh"
    marker = worktree / "executed"
    script.write_text("if then\n")
    check("Executable is missing" in submit("missing", "./absent", options=checked, ok=False).stderr,
          "missing executable did not fail preflight")
    check("Shell syntax check failed" in submit("malformed", "/bin/sh", script.name,
                                                options=checked, ok=False).stderr,
          "invalid shell script did not produce a parse refusal")
    wrong_head = submit("wrong-head", "/bin/true", options=("--expect-head", "0" * len(head)), ok=False)
    if "Git HEAD mismatch" not in wrong_head.stderr:
        raise AssertionError(wrong_head_diagnostics(wrong_head, worktree))
    with contextlib.closing(warp_drive.connect(state)) as db:
        check(db.execute("SELECT COUNT(*) FROM reservations").fetchone()[0] == 0,
              "preflight refusals acquired a queue place")

    script.write_text("touch executed\n")
    executable = worktree / "phase"
    executable.write_text("#!/bin/sh\ntouch executed\n")
    executable.chmod(0o700)
    missing = parse_json(submit("disappears", "./phase", options=checked))["request_id"]
    drifted = parse_json(submit("drifts", "/bin/sh", script.name, options=(*checked, *pinned)))["request_id"]
    executable.unlink()
    new_head = commit("next")
    duplicate = parse_json(submit("drifts", "/bin/sh", script.name, options=(*checked, *pinned)))
    check(duplicate["request_id"] == drifted and not duplicate["created"],
          "an idempotent retry lost its original reservation after the head moved")
    check(not marker.exists(), "submission executed the shell script")

    def finish(request_id, *, stderr=None):
        def grant():
            for _ in range(200):
                with contextlib.closing(warp_drive.connect(state)) as db:
                    if warp_drive.current_request(db, request_id)["helper_id"]:
                        break
                time.sleep(0.02)
            return run_fixture_pass(state, 0.05)["granted"]

        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
            granted = executor.submit(grant)
            with contextlib.redirect_stderr(stderr) if stderr is not None else contextlib.nullcontext():
                warp_drive.run_helper(state, request_id, owner, timeout=12)
            check(granted.result() == request_id, "fixture did not grant the expected reservation")
        inspected = parse_json(run_cli(state, "inspect", request_id))
        return inspected["reservation"], {event["kind"]: event["data"] for event in inspected["events"]}

    for request_id, detail in ((missing, "Executable is missing"), (drifted, "Git HEAD mismatch")):
        row, events = finish(request_id)
        check(row["state"] == "finished" and row["exit_code"] == 126 and not row["lease_active"],
              "launch refusal did not finish and release the claim")
        check(detail in events["launch_preflight_failed"]["detail"] and "command_started" not in events,
              "launch refusal was not recorded before spawning")
        check("completion_wake_pending" in events and not marker.exists(),
              "launch refusal ran the command or missed its normal wake")

    executable.write_text("#!/bin/sh\ntouch executed\n")
    executable.chmod(0o700)
    inaccessible = parse_json(submit("inaccessible", "./phase", options=checked))["request_id"]
    original_is_file = Path.is_file

    def denied(path):
        if path == executable:
            raise PermissionError("search permission revoked")
        return original_is_file(path)

    class BrokenDiagnostic(io.StringIO):
        def write(self, text):
            raise BrokenPipeError("diagnostic stream closed")

    with patch.object(Path, "is_file", denied):
        row, events = finish(inaccessible, stderr=BrokenDiagnostic())
    check(row["state"] == "finished" and row["exit_code"] == 126 and not row["lease_active"],
          "filesystem error or broken stderr stranded the request")
    check("search permission revoked" in events["launch_preflight_failed"]["detail"] and
          "command_started" not in events and "completion_wake_pending" in events,
          "filesystem error did not produce the ordinary completion record")
    valid = parse_json(submit("valid", "/bin/sh", script.name,
                              options=(*checked, "--expect-head", new_head)))["request_id"]
    row, events = finish(valid)
    check(row["exit_code"] == 0 and "command_started" in events and marker.exists(),
          "matching head and valid script did not run normally")

    batch.write_text(json.dumps([{**valid_item, "expect_head": new_head}]))
    batch_request = parse_json(run_cli(state, "batch", "--file", batch))["requests"][0]["request_id"]
    row, events = finish(batch_request)
    check(row["preflight"] == {"check_paths": True, "expect_head": new_head} and row["exit_code"] == 0,
          "batch did not store and enforce the same options as submit")

    legacy = parse_json(submit("legacy", "./absent"))["request_id"]
    row, events = finish(legacy)
    check("preflight" not in row and row["exit_code"] == 127 and "launch_spawn_failed" in events,
          "the unchecked submission no longer follows the legacy launch path")


def main():
    with tempfile.TemporaryDirectory(prefix="warp-drive-verify-") as directory:
        temp = Path(directory)
        previous_hailing_state = os.environ.get("WARP_DRIVE_HAILING_STATE")
        os.environ["WARP_DRIVE_HAILING_STATE"] = str(temp / "unconfigured-hailing-state")
        try:
            test_guide_and_install(temp)
            test_install_removes_new_runtime_after_seal_failure(temp)
            test_product_command_inherits_caller_umask(temp)
            test_policy_fixtures()
            test_macos_memory_severity()
            test_cpu_attribution(temp)
            test_memory_policy_fixtures()
            test_warning_memory_scheduler_and_diagnostics(temp)
            test_warning_heavy_limit_configuration(temp)
            test_warning_heavy_limit_two_and_reduction(temp)
            test_warning_reserved_claims_and_inherited_multiples(temp)
            test_scheduler_refreshes_policy_version(temp)
            test_explicit_cpu_estimates(temp)
            test_attempt_metadata(temp)
            test_builtin_preflight(temp)
            test_local_cpu_profiles(temp)
            test_cpu_profile_report(temp)
            test_owner_args_cli(temp)
            test_owner_args_anonymous_codex_feed(temp)
            test_new_recipient_enrollment_guard(temp)
            test_missed_turn_ordering(temp)
            test_scheduler_startup_pacing_and_escape_limit(temp)
            test_active_escape_preserves_fitting_progress(temp)
            test_claim_and_cancel_launch_interleavings(temp)
            test_startup_observation_window(temp)
            test_incident_reopens_and_batch_owner_canonicalization(temp)
            test_ready_demand_incident_tracks_meaningful_progress(temp)
            test_ready_demand_incident_from_production_stall(temp)
            test_transfer_credit_watcher_dedup_and_child_busy_retry(temp)
            test_scheduler_fair_aged_worktree_and_idle_signal(temp)
            test_protected_target_survives_mean_settling(temp)
            test_cli_reservations(temp)
            test_helper_diagnostics_cli(temp)
            test_spawn_failure_accounting_provenance(temp)
            test_ignored_sigchld_preserves_child_exit(temp)
            test_stopped_unknown_release(temp)
            test_transferred_completion_wake(temp)
            test_cross_workspace_completion_wake(temp)
            test_missing_owner_completion_route_diagnostics_and_recovery(temp)
            test_completion_backlog_connection_bound(temp)
            test_notification_send_pacing(temp)
            test_engineer_unavailable_retry_and_send_error_isolation(temp)
            test_opencode_native_owner_identity(temp)
        finally:
            if previous_hailing_state is None:
                os.environ.pop("WARP_DRIVE_HAILING_STATE", None)
            else:
                os.environ["WARP_DRIVE_HAILING_STATE"] = previous_hailing_state
    print("warp-drive verification passed (temporary state, harmless command, no native sends)")


if __name__ == "__main__":
    main()
