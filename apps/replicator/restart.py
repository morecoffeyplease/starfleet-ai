"""Restart an existing local Claude or Codex terminal."""

from datetime import datetime
import fcntl
import json
import os
from pathlib import Path
import re
import shlex
import signal
import stat
import subprocess
import sys
import tempfile
import time
import uuid

DEFAULT_STATE = Path.home() / ".local/state/starfleet-ai/replicator"
TIMEOUT = 60


def session_uuid(value):
    return str(uuid.UUID(value))


def ensure_private_directory(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    details = path.lstat()
    if not stat.S_ISDIR(details.st_mode) or details.st_uid != os.getuid() or details.st_mode & 0o077:
        raise RuntimeError("Restart state must be a private directory owned by the current user")


def publish_record(path, record):
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.stem}-")
    temporary = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(record, stream, indent=2)
            stream.write("\n")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def process_table():
    lines = subprocess.check_output(
        ["ps", "-axo", "pid=,ppid=,stat=,lstart=,comm="], text=True, timeout=5
    ).splitlines()
    rows = {}
    for line in lines:
        fields = line.split(maxsplit=8)
        if len(fields) == 9:
            pid, parent = map(int, fields[:2])
            rows[pid] = {"pid": pid, "parent_pid": parent,
                         "state": fields[2], "started": " ".join(fields[3:8]),
                         "executable": fields[8]}
    return rows


def descendants(rows, root_pid):
    tree = {root_pid}
    while True:
        expanded = tree | {pid for pid, row in rows.items() if row["parent_pid"] in tree}
        if expanded == tree:
            return [rows[pid] for pid in sorted(tree - {root_pid})]
        tree = expanded


def json_lines(path):
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if isinstance(item, dict):
                yield item


def claude_children(session):
    project_root = Path(os.environ.get("CLAUDE_CONFIG_DIR", Path.home() / ".claude")) / "projects"
    roots = list(project_root.glob(f"*/{session}/subagents"))
    if len(roots) > 1:
        raise RuntimeError("Claude subagent transcript roots are ambiguous")
    result = []
    if not roots:
        return result
    for path in sorted(roots[0].glob("agent-*.jsonl")):
        meta_path = path.with_suffix(".meta.json")
        if not meta_path.is_file():
            continue
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        agent_ids, models = set(), set()
        for event in json_lines(path):
            if event.get("sessionId") == session:
                if event.get("agentId"):
                    agent_ids.add(event["agentId"])
                model = event.get("message", {}).get("model")
                if model and model != "<synthetic>":
                    models.add(model)
        if len(agent_ids) == 1:
            result.append({"id": agent_ids.pop(), "name": meta.get("description"),
                           "models": sorted(models)})
    return result


def codex_children(session, since):
    home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
    result = []
    for path in (home / "sessions").glob("*/*/*/*.jsonl"):
        if path.stat().st_mtime < since:
            continue
        records = json_lines(path)
        header = next(records, {}).get("payload", {})
        source = header.get("source")
        if not isinstance(source, dict):
            continue
        spawn = source.get("subagent", {}).get("thread_spawn", {})
        if spawn.get("parent_thread_id") != session:
            continue
        model_settings = {(item["payload"].get("model"), item["payload"].get("effort"))
                          for item in records if item.get("type") == "turn_context"}
        result.append({"id": header.get("id"), "name": spawn.get("agent_path"),
                       "models": sorted({model for model, _ in model_settings if model}),
                       "efforts": sorted({effort for _, effort in model_settings if effort})})
    return result


def restart_prompt(children, interrupted_pids):
    child_summary = [
        {"name": child["name"], "id": child["id"], "models": child["models"]}
        for child in children
    ]
    return (
        "You have been restarted. Check and repair your Starfleet tool enrollments "
        "through the supported exact-owner workflows for your existing registrations. "
        "Leave unenrolled tools unchanged unless already authorized. "
        f"Observed child agent records (may include completed work): {json.dumps(child_summary)}. "
        f"Tool process PIDs that exited during restart: {json.dumps(interrupted_pids)}. "
        "Resume previously interrupted work only where the harness supports it and existing holds allow it. "
        "Continue your assignment."
    )


def cmux(*args):
    result = subprocess.run(["cmux", *args], capture_output=True, text=True, timeout=10)
    if result.returncode != 0:
        raise RuntimeError(f"CMUX did not accept {args[0]} or the target changed")
    return result.stdout


def cmux_json(*args):
    return json.loads(cmux("--json", *args))


def same_id(left, right):
    return isinstance(left, str) and isinstance(right, str) and left.casefold() == right.casefold()


def live_session(session, workspace=None, surface=None):
    rows = cmux_json("sessions", "--session", session)["sessions"]
    matches = [row for row in rows if same_id(row["session_id"], session)
               and row.get("stored_pid_exists")
               and row.get("runtime_status") in {"running", "working", "idle", "needsInput"}]
    if len(matches) != 1:
        return None
    row = matches[0]
    if workspace and not same_id(row["workspace_id"], workspace):
        return None
    if surface and not same_id(row["surface_id"], surface):
        return None
    return row


def idle(session, row):
    current = cmux_json("current", "--limit", "200")
    if current.get("truncated") is not False:
        raise RuntimeError("CMUX current inventory is incomplete")
    matches = []
    for item in current["items"]:
        if not any(same_id(p.get("panel_id"), row["surface_id"])
                   and same_id(p.get("workspace_id"), row["workspace_id"])
                   for p in item.get("projections", [])):
            continue
        agents = item.get("agents", [])
        exact = [agent for agent in agents if same_id(agent.get("session_id"), session)
                 and agent.get("kind") == row["agent"]]
        others_live = any(agent.get("state") in {"working", "idle", "needsInput"}
                          for agent in agents if agent not in exact)
        if len(exact) == 1 and not others_live:
            matches.append((item, exact[0]))
    if len(matches) != 1:
        return False
    item, agent = matches[0]
    if item.get("possible_human_obligations") or item.get("attention"):
        return False
    if agent.get("state") == "idle":
        return True
    if agent.get("state") == "working" and row["agent"] == "claude":
        rendered = screen(row)
        return (bool(re.search(r"Waiting for \d+ background agents? to finish", rendered))
                and "esc to interrupt" not in rendered)
    return False


def wait_for(check, label, timeout=TIMEOUT):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = check()
        if value:
            return value
        time.sleep(0.35)
    raise RuntimeError(f"Timed out waiting for {label}")


def target_args(row):
    return ["--workspace", row["workspace_id"], "--surface", row["surface_id"]]


def screen(row):
    return cmux("read-screen", *target_args(row), "--lines", "24")


def composer_empty(row):
    prompts = [line.strip() for line in screen(row).splitlines()
               if line.strip().startswith(("❯", "›"))]
    if not prompts:
        return False
    last = prompts[-1].replace("\u00a0", " ")
    return last in {"❯", "›", "› Ask Codex to do anything"} or bool(
        re.fullmatch(r'❯\s+Try "[^"]+"', last)
    )


def paste(row, text):
    cmux("paste", *target_args(row), "--submit", "--", text)


def key(row, value):
    cmux("send-key", *target_args(row), value)


def target_directory(path):
    try:
        directory = Path(path).expanduser().resolve(strict=True)
    except (OSError, RuntimeError, ValueError) as exc:
        raise RuntimeError(f"Cannot resolve restart directory {path}: {exc}") from exc
    if not directory.is_dir() or not os.access(directory, os.R_OK | os.X_OK):
        raise RuntimeError(f"Restart directory is not an accessible directory: {directory}")
    return str(directory)


def recheck_target_directory(path):
    if path is not None and target_directory(path) != path:
        raise RuntimeError(f"Restart directory changed after validation: {path}")


def resume_binding(row, requested_cwd=None):
    if row.get("agent") not in {"claude", "codex"} or not row.get("pid"):
        raise RuntimeError("Target must be one running Claude or Codex session")
    if not row.get("cwd") or not Path(row["cwd"]).is_dir():
        raise RuntimeError("Saved worktree is unavailable")
    caller = cmux_json("identify", *target_args(row))["caller"]
    if caller.get("surface_type") != "terminal" or not caller.get("surface_ref"):
        raise RuntimeError("Target does not have a verified native terminal")
    panels = cmux_json("list-panels", "--workspace", row["workspace_id"])["surfaces"]
    matches = [panel for panel in panels if panel["ref"] == caller["surface_ref"]]
    if len(matches) != 1:
        raise RuntimeError("Target terminal could not be bound to one CMUX pane")
    panel = matches[0]
    binding = panel.get("resume_binding")
    if not binding or binding.get("source") != "agent-hook":
        raise RuntimeError("The native harness has no recorded resume command")
    if (binding.get("execution_location") != "local" or not panel.get("pane_ref")
            or not same_id(binding.get("checkpoint_id"), row["session_id"])
            or binding.get("kind") != row["agent"]
            or Path(binding.get("cwd") or ".").resolve() != Path(row["cwd"]).resolve()
            or not binding.get("command")):
        raise RuntimeError("Saved launch identity, worktree, or locality does not match the target")
    command = binding["command"]
    if requested_cwd is not None:
        # Stock CMUX quotes the saved directory twice in its leading shell guard.
        saved_cwd = "'" + binding["cwd"].replace("'", "'\\''") + "'"
        prefix = f"cd -- {saved_cwd} 2>/dev/null || [ ! -d {saved_cwd} ] && "
        if not command.startswith(prefix) or not command[len(prefix):].strip():
            raise RuntimeError("Cannot change directories with this saved native resume command")
        command = command[len(prefix):]
        words = shlex.split(command)
        if len(words) == 3 and Path(words[0]).name == "sh" and words[1] == "-c":
            words = shlex.split(words[2])
        if any(word.split("=", 1)[0] in {"-C", "--cd", "--cwd", "--working-directory"} for word in words):
            raise RuntimeError("Saved native resume command already overrides the working directory")
    if row["agent"] == "codex":
        launch = binding.get("launch_command") or {}
        executable = launch.get("executable_path")
        if launch.get("launcher") == "codex" and executable and Path(executable).name == "codex":
            # Keep the native resume options, but let CMUX's shell launch hook wrap Codex.
            tokens = shlex.split(command)
            positions = [index for index, value in enumerate(tokens) if value == executable]
            if len(positions) != 1:
                raise RuntimeError("Cannot find the recorded Codex launcher in the resume command")
            start = positions[0]
            if tokens[start + 1:start + 3] != ["resume", binding["checkpoint_id"]]:
                raise RuntimeError("Recorded Codex resume command has an unexpected session")
            arguments = ["codex", *tokens[start + 1:]]
            if requested_cwd is not None:
                # Codex otherwise asks whether to prefer the saved session directory.
                arguments.extend(["--cd", requested_cwd])
            command = shlex.join(arguments)
        elif requested_cwd is not None:
            raise RuntimeError("Cannot change directories with this saved Codex launcher")
    return panel["pane_ref"], command


def stop_claude_agents(row, children):
    paste(row, "/tasks")
    panel = wait_for(lambda: (text if "No tasks currently running" in text
                              or "to stop all agents" in text else None)
                     if (text := screen(row)) else None, "Claude task controls")
    if "No tasks currently running" not in panel:
        active = re.search(r"(\d+) background agents?", panel, flags=re.IGNORECASE)
        labels = re.findall(r"(?m)^[ \t❯]*[⏺◯◉]\s+(.+?)[ \t]{2,}running\b", panel)
        named = {child["name"] for child in children}
        if not active or len(labels) != int(active[1]) or any(label not in named for label in labels):
            key(row, "escape")
            raise RuntimeError("Claude task inventory does not match captured subagent records")
        key(row, "ctrl+x")
        key(row, "ctrl+k")
        wait_for(lambda: "again to stop background agents" in screen(row), "Claude stop confirmation")
        key(row, "ctrl+x")
        key(row, "ctrl+k")
        wait_for(lambda: "No tasks currently running" in screen(row), "Claude agent cancellation")
    key(row, "escape")


def process_matches(current, recorded):
    return (current is not None and not current["state"].startswith("Z")
            and all(current[field] == recorded[field] for field in ("pid", "started", "executable")))


def stop_residual_processes(jobs):
    # The native exit gets the first opportunity to stop its helpers.
    current = process_table()
    for job in reversed(jobs):
        if not process_matches(current.get(job["pid"]), job):
            continue
        try:
            os.kill(job["pid"], signal.SIGTERM)
        except ProcessLookupError:
            pass

    def stopped():
        processes = process_table()
        return all(not process_matches(processes.get(job["pid"]), job) for job in jobs)

    wait_for(stopped, "owned child processes to exit", timeout=8)


def started_timestamp(row):
    value = row.get("started_at")
    if isinstance(value, str):
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    return float(value or 0)


def run_restart(session, record_path, requested_cwd=None):
    record = {"session": session, "state": "checking", "requested_cwd": requested_cwd}
    publish_record(record_path, record)
    try:
        recheck_target_directory(requested_cwd)
        row = live_session(session)
        if row is None:
            raise RuntimeError("Expected one exact running native session")
        pane, command = resume_binding(row, requested_cwd)
        destination = requested_cwd if requested_cwd is not None else row["cwd"]
        pid = row["pid"]
        workspace = row["workspace_id"]
        source = row["surface_id"]
        record.update(harness=row["agent"], cwd=row["cwd"], original_cwd=row["cwd"], workspace=workspace,
                      old_surface=source, old_pid=pid)
        wait_for(lambda: idle(session, row) and composer_empty(row),
                 "the exact owner to reach an idle turn with an empty composer")
        current = live_session(session, workspace, source)
        if current is None or current["pid"] != pid or resume_binding(current, requested_cwd) != (pane, command):
            raise RuntimeError("Target or launch evidence changed before restart")
        processes = process_table()
        owner = processes[pid]
        harness = row["agent"]
        children = claude_children(session) if harness == "claude" else codex_children(
            session, started_timestamp(row)
        )
        jobs = descendants(processes, pid)
        # A self-restart is serviced by this detached worker.
        worker_tree = {os.getpid(), *(job["pid"] for job in descendants(processes, os.getpid()))}
        jobs = [job for job in jobs if job["pid"] not in worker_tree]
        recheck_target_directory(requested_cwd)
        record.update(state="stopping", child_agents=children, owned_processes=jobs)
        publish_record(record_path, record)
        if harness == "claude":
            stop_claude_agents(row, children)
        wait_for(lambda: idle(session, row) and composer_empty(row),
                 "an idle, empty prompt before exit")
        if not process_matches(process_table().get(pid), owner):
            raise RuntimeError("Harness process identity changed before cleanup")
        recheck_target_directory(requested_cwd)
        paste(row, "/exit")
        wait_for(lambda: not process_matches(process_table().get(pid), owner), "the old harness to exit")
        record.update(state="exited")
        publish_record(record_path, record)
        stop_residual_processes(jobs)
        if live_session(session) is not None:
            raise RuntimeError("The session became live again before resume")
        recheck_target_directory(requested_cwd)
        new_tab = cmux_json("new-surface", "--workspace", workspace, "--pane", pane,
                           "--type", "terminal", "--focus", "false",
                           "--working-directory", destination, "--command", command)
        new_surface = new_tab.get("surface_id") or new_tab.get("surface_ref")
        if not new_surface:
            raise RuntimeError("New terminal creation needs native readback before retry")
        record.update(state="resuming", new_surface=new_surface)
        publish_record(record_path, record)

        def resumed_owner():
            candidate = live_session(session, workspace)
            if candidate is None or same_id(candidate["surface_id"], source):
                return None
            binding = cmux_json("identify", "--workspace", workspace, "--surface", new_surface)["caller"]
            observed = cmux_json("identify", *target_args(candidate))["caller"]
            if ((requested_cwd is not None or candidate["cwd"] == destination)
                    and candidate["agent"] == harness
                    and candidate["pid"] != pid and binding["surface_ref"] == observed["surface_ref"]):
                return candidate
            return None

        resumed = wait_for(resumed_owner, "same session in the newly created tab")
        record["observed_cwd"] = resumed.get("cwd")
        publish_record(record_path, record)
        wait_for(lambda: idle(session, resumed) and composer_empty(resumed),
                 "the resumed session's idle, empty prompt")
        if requested_cwd is not None:
            settled = live_session(session, workspace, resumed["surface_id"])
            if settled is None or settled["pid"] != resumed["pid"] or settled["agent"] != harness:
                raise RuntimeError("Native owner changed after resuming the session")
            observed = settled.get("cwd")
            record["observed_cwd"] = observed
            publish_record(record_path, record)
            if not observed or not Path(observed).is_absolute() or target_directory(observed) != destination:
                raise RuntimeError("Resumed session working directory differs from the requested directory")
            resumed = settled
        paste(resumed, restart_prompt(children, [job["pid"] for job in jobs]))
        record.update(state="prompt_submitted", new_pid=resumed["pid"])
        publish_record(record_path, record)
        return 0
    except (OSError, RuntimeError, KeyError, ValueError, subprocess.TimeoutExpired) as exc:
        record.update(state="held", error=str(exc))
        publish_record(record_path, record)
        return 1


def request_restart(session, state_dir, cwd=None):
    requested_cwd = target_directory(cwd) if cwd is not None else None
    state_dir = state_dir.expanduser().absolute()
    ensure_private_directory(state_dir)
    record_path = state_dir / f"{session}.json"
    if live_session(session) is None:
        raise RuntimeError("No exact running CMUX session is available for restart")
    command = [sys.executable, str(Path(__file__).resolve()), session, str(record_path)]
    if requested_cwd is not None:
        command.append(requested_cwd)
    subprocess.Popen(command, start_new_session=True, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print(f"Restart requested for {session}. Read the outcome in {record_path}.")
    return 0


def worker(session, record_path, requested_cwd=None):
    ensure_private_directory(DEFAULT_STATE)
    lock_path = DEFAULT_STATE / f"{session}.lock"
    fd = os.open(lock_path, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 1
        return run_restart(session, record_path, requested_cwd)


if __name__ == "__main__":
    raise SystemExit(worker(session_uuid(sys.argv[1]), Path(sys.argv[2]), *sys.argv[3:]))
