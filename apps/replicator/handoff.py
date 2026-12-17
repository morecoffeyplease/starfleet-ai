"""Record a reviewed handoff of an exact checkout between live CMUX owners."""

import contextlib
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
import uuid


MAX_RESOURCES = 24
OWNER_FIELDS = {"harness", "session", "surface", "workspace"}
RESOURCE_TOOLS = {"discord-watch", "temporal-beacon", "warp-drive", "model-review"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def exact_uuid(value):
    try:
        return str(uuid.UUID(value))
    except (ValueError, TypeError, AttributeError) as error:
        raise ValueError("Expected an exact UUID") from error


def normalize_owner(value):
    require(isinstance(value, dict) and value.keys() == OWNER_FIELDS,
            "Owner must name harness, session, surface and workspace")
    require(value["harness"] in ("claude", "codex"), "Handoff requires a live Claude or Codex owner")
    return {"harness": value["harness"], **{field: exact_uuid(value[field])
            for field in ("session", "surface", "workspace")}}


def scope_resources(value):
    require(isinstance(value, list) and len(value) <= MAX_RESOURCES, "Resource list is invalid or too large")
    selected = set()
    for resource in value:
        require(isinstance(resource, dict) and resource.keys() == {"tool", "id"}
                and resource["tool"] in RESOURCE_TOOLS and isinstance(resource["id"], str),
                "Resource must name one supported tool and exact ID")
        tool, key = resource["tool"], resource["id"]
        if tool == "discord-watch":
            require(re.fullmatch(r"[1-9][0-9]{0,19}", key), "Expected an exact Discord thread ID")
        elif tool == "model-review":
            require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", key), "Invalid review route ID")
        else:
            key = exact_uuid(key)
        require((tool, key) not in selected, "A resource was selected more than once")
        selected.add((tool, key))
    return [{"tool": tool, "id": key} for tool, key in sorted(selected)]


def sha256(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def private_json(path, limit):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077,
                "Handoff records must be regular owner-only files")
        content = stream.read(limit + 1)
    require(len(content) <= limit, "Handoff record exceeds its maximum size")
    value = json.loads(content)
    require(isinstance(value, dict), "Handoff record must be a JSON object")
    return value


def command_json(api, arguments, *, timeout=30):
    status, output = api.run_bounded(arguments, timeout=timeout)
    require(status == "ready", f"{arguments[0]} did not return complete handoff evidence")
    return json.loads(output)


def owner_snapshot(api, cmux, inventory, owner, root):
    session, surface, workspace = (owner[key] for key in ("session", "surface", "workspace"))
    matches = []
    for item in inventory["items"]:
        for agent in item["agents"]:
            if agent["kind"] == owner["harness"] and str(agent.get("session_id", "")).lower() == session:
                if agent.get("state") != "ended":
                    matches.append((item, agent))
    require(len(matches) == 1, "Exact owner is missing or ambiguous in CMUX")
    item, agent = matches[0]
    projections = [(str(row.get("panel_id", "")).lower(), str(row.get("workspace_id", "")).lower())
                   for row in item["projections"]]
    require(item.get("placement", {}).get("kind") == "local"
            and item.get("freshness", {}).get("state") == "current"
            and item.get("omitted", {}).get("agents", 0) == 0
            and projections == [(surface, workspace)]
            and sum(other.get("state") != "ended" for other in item["agents"]) == 1,
            "Owner requires one current local CMUX pane without competing active owners")
    require(agent.get("state") in api.ACTIVE_CMUX_STATES, "Owner is held or inactive")
    require(not item.get("possible_human_obligations"), "Owner has a native human-input hold")
    cwd = Path(item["cwd"]).resolve(strict=True)
    require(api.git_value("git", cwd, "rev-parse", "--show-toplevel") == ("ready", str(root)),
            "Owner is outside the exact checkout")
    saved = command_json(api, [cmux, "sessions", "list", "--agent", owner["harness"],
                               "--session", session, "--all", "--json"])
    records = saved.get("sessions")
    require(saved.get("total_matches") == 1 and isinstance(records, list) and len(records) == 1,
            "CMUX cannot identify one saved native owner")
    row = records[0]
    require(str(row.get("surface_id", "")).lower() == surface
            and str(row.get("workspace_id", "")).lower() == workspace
            and str(row.get("session_id", "")).lower() == session
            and row.get("stored_pid_exists") is True and type(row.get("pid")) is int and row["pid"] > 0
            and row.get("started_at"), "Saved native owner is stale or differs from the live pane")
    return {"pid": row["pid"], "started_at": row["started_at"]}, agent["state"]


def component_pins(api, scope):
    if "pattern_buffer" not in scope:
        return {}
    commands = {
        "pattern-buffer": (["enrollment-release"], "--return-to-predecessor"),
        "hailing-frequencies": (["enroll"], "--label"),
        "away-mode": (["enroll"], "--expect-owner"),
        "model-preferences": (["enroll-self"], "--expect-owner"),
    }
    selected = {resource["tool"] for resource in scope["resources"]}
    if "discord-watch" in selected:
        commands["discord-watch"] = (["transfer"], "--from-generation")
    if "warp-drive" in selected:
        commands["warp-drive"] = (["transfer"], "--completion-only")
    if "temporal-beacon" in selected:
        commands["temporal-beacon"] = (["transfer"], "--operation-id")
    pins = {}
    for name, (command, marker) in commands.items():
        launcher = shutil.which(name)
        require(launcher is not None, f"Missing required handoff component {name}")
        launcher = Path(launcher).resolve(strict=True)
        with launcher.open("rb") as stream:
            payload = stream.read(api.MAX_INPUT_BYTES + 1)
        require(0 < len(payload) <= api.MAX_INPUT_BYTES, f"Unsupported launcher size for {name}")
        status, help_text = api.run_bounded([str(launcher), *command, "--help"])
        require(status == "ready" and marker in help_text, f"Installed {name} lacks the scoped handoff command")
        pins[name] = {"path": str(launcher), "sha256": hashlib.sha256(payload).hexdigest()}
    return pins


def native_inventory(api):
    cmux = shutil.which("cmux")
    require(cmux, "CMUX must be installed")
    inventory = command_json(api, [cmux, "current", "--json", "--limit", "200"])
    require(inventory.get("truncated") is False
            and inventory.get("owner_availability", {}).get("agent_sessions") == "available",
            "Complete current CMUX inventory is required")
    return cmux, inventory


def verify_actor(api, cmux, owner, role):
    native_cwd, caller, check = api.caller_identity(os.environ)
    require(check.status == "ready" and api.worktree_check(native_cwd).status == "ready",
            "Run from the exact native owner in this checkout")
    observed = normalize_owner({"harness": caller["harness"], "session": caller["session_id"],
                                "surface": caller["panel_id"], "workspace": caller["workspace_id"]})
    require(observed == owner, f"Only the exact {role} owner may perform this step")
    projection = command_json(api, [cmux, "--json", "--id-format", "uuids", "identify"]).get("caller") or {}
    require(projection.get("surface_type") == "terminal"
            and str(projection.get("surface_id", "")).lower() == observed["surface"]
            and str(projection.get("workspace_id", "")).lower() == observed["workspace"],
            "CMUX caller identity differs from the selected native owner")


def snapshot(api, scope, actor=None):
    root = Path.cwd().resolve(strict=True)
    require(api.git_value("git", root, "rev-parse", "--show-toplevel") == ("ready", str(root)),
            "Run from the exact checkout root")
    directory_status, directories = api.git_directories("git", root)
    head_status, head = api.git_value("git", root, "rev-parse", "HEAD")
    branch_status, branch = api.git_value("git", root, "symbolic-ref", "--short", "HEAD")
    require(directory_status == head_status == branch_status == "ready", "Checkout Git identity is unavailable")
    cmux, inventory = native_inventory(api)
    checkout = {"root": str(root), "gitdir": str(directories[0]), "branch": branch, "head": head}
    owners, activity = {}, {}
    for role in ("outgoing", "incoming"):
        owners[role], activity[role] = owner_snapshot(api, cmux, inventory, scope[role], root)
    if actor is not None:
        verify_actor(api, cmux, scope[actor], actor)
        other = "incoming" if actor == "outgoing" else "outgoing"
        require(activity[other] == "idle", f"The {other} owner must be idle at the handoff boundary")
    return {"checkout": checkout, "native": owners, "component_pins": component_pins(api, scope)}


def reviewed_bytes(value):
    require(isinstance(value, str) and Path(value).is_absolute(), "Reviewed input path must be absolute")
    fd = os.open(value, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077,
                "Reviewed inputs must be regular owner-only files")
        data = stream.read(1024 * 1024 + 1)
    require(0 < len(data) <= 1024 * 1024, "Reviewed input is empty or too large")
    return data


def reviewed_file(value):
    return {"path": value, "sha256": hashlib.sha256(reviewed_bytes(value)).hexdigest()}


def explicit_scope(value):
    fields = {"operation_id", "outgoing", "incoming", "resources", "approval_reference"}
    require(fields <= value.keys() <= fields | {"pattern_buffer", "lane", "policy_guard"},
            "Scope must name the exact operation, owner pair, resources and approval reference")
    outgoing, incoming = normalize_owner(value["outgoing"]), normalize_owner(value["incoming"])
    require(outgoing["session"] != incoming["session"] and outgoing["surface"] != incoming["surface"],
            "Handoff needs two distinct sessions on separate panes")
    reference = value["approval_reference"]
    require(isinstance(reference, str) and 0 < len(reference.strip()) <= 256 and "\n" not in reference,
            "An exact private approval reference is required")
    scope = {"operation_id": exact_uuid(value["operation_id"]), "outgoing": outgoing,
             "incoming": incoming, "resources": scope_resources(value["resources"]),
             "approval_reference": reference.strip()}
    require("pattern_buffer" in value and "lane" in value,
            "Component custody requires the exact Pattern Buffer enrollment and notification lane")
    context = value["pattern_buffer"]
    require(isinstance(context, dict)
            and context.keys() == {"enrollment_id", "standing", "checkpoint", "returning"}
            and isinstance(context["returning"], bool), "Pattern Buffer scope is invalid")
    scope["pattern_buffer"] = {"enrollment_id": exact_uuid(context["enrollment_id"]),
                               "returning": context["returning"],
                               **{name: reviewed_file(context[name]) for name in ("standing", "checkpoint")}}
    lane = value["lane"]
    require(isinstance(lane, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", lane),
            "Expected an exact notification lane name")
    scope["lane"] = lane
    if "policy_guard" in value:
        policy = value["policy_guard"]
        require(isinstance(policy, dict) and policy.keys() == {"runtime_cli", "seat_id", "pr_url", "target"}
                and re.fullmatch(r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/pull/[1-9][0-9]*", policy["pr_url"])
                and re.fullmatch(r"[a-f0-9]{40}", policy["target"])
                and re.fullmatch(r"[a-f0-9]{32}", policy["seat_id"]), "Expected an exact Policy Guard PR scope")
        cli = Path(policy["runtime_cli"])
        require(cli.is_absolute() and cli.name == "lane.py" and cli.resolve(strict=True) == cli,
                "Policy Guard requires its exact recorded runtime CLI")
        payload = cli.read_bytes()
        require(0 < len(payload) <= 4 * 1024 * 1024 and not cli.stat().st_mode & 0o022,
                "Policy Guard runtime is unbounded or writable by other users")
        scope["policy_guard"] = {**policy, "runtime_sha256": hashlib.sha256(payload).hexdigest()}
    return scope


def write_record(path, value):
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".handoff-")
    temporary = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


@contextlib.contextmanager
def locked_journal(gitdir):
    folder = gitdir / "replicator-handoff"
    folder.mkdir(mode=0o700, exist_ok=True)
    info = folder.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077,
            "Handoff journal directory must be private")
    fd = os.open(folder / "lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    with os.fdopen(fd, "r+") as lock:
        info = os.fstat(lock.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077,
                "Handoff journal lock must be private")
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield folder / "current.json"


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def actor_args(owner):
    return ["--harness", owner["harness"], "--session", owner["session"]]


def operation_evidence(scope):
    return f"replicator:{scope['operation_id']} {scope['approval_reference']}"


def pb_status(api, owner, enrollment_id):
    value = command_json(api, ["pattern-buffer", "enrollment-status", *actor_args(owner)])
    require(value.get("enrollment_id") == enrollment_id, "Pattern Buffer enrollment changed")
    return value


def release_command(scope):
    context = scope["pattern_buffer"]
    outgoing, incoming = scope["outgoing"], scope["incoming"]
    command = ["pattern-buffer", "enrollment-release", *actor_args(outgoing),
               "--enrollment-id", context["enrollment_id"], "--next-harness", incoming["harness"],
               "--next-session", incoming["session"], "--evidence", operation_evidence(scope)]
    if context["returning"]:
        command.append("--return-to-predecessor")
    return command


def release_context(api, scope):
    incoming = scope["incoming"]
    state = command_json(api, release_command(scope))
    latest = state["history"][-1]
    require(state["state"] == "released" and latest["action"] == "released"
            and latest["evidence"] == operation_evidence(scope)
            and latest["next_identity"]["session_id"] == incoming["session"]
            and latest["next_identity"]["harness"] == incoming["harness"],
            "Could not confirm Pattern Buffer release for this operation")


def prepared_checkpoint(scope):
    approved = scope["pattern_buffer"]["checkpoint"]
    source = Path(approved["path"])
    target = source.with_name(f".replicator-{scope['operation_id']}-checkpoint.md")
    data = reviewed_bytes(str(source))
    require(hashlib.sha256(data).hexdigest() == approved["sha256"], "Reviewed checkpoint source changed")
    with tempfile.NamedTemporaryFile(dir=target.parent) as staging:
        staging.write(data)
        staging.flush()
        os.fsync(staging.fileno())
        try:
            os.link(staging.name, target)
        except FileExistsError:
            copy = reviewed_file(str(target))
            require(copy["sha256"] == approved["sha256"], "Unpublished checkpoint staging bytes differ")
    return str(target)


def checkpoint_body(text):
    if not isinstance(text, str):
        return None
    header = "---\n# context-injector publication metadata\nkind: working-checkpoint\n"
    if not text.startswith(header):
        return text
    lines = text[len(header):].split("\n", 4)
    require(len(lines) == 5 and lines[3] == "---", "Pattern Buffer checkpoint has an invalid publication envelope")
    return lines[4]


def checkpoint_matches(report, approved):
    source = reviewed_bytes(approved["path"])
    require(hashlib.sha256(source).hexdigest() == approved["sha256"], "Reviewed checkpoint source changed")
    return (report.get("initialized") is True and report.get("published_at")
            and not report.get("revision_mismatch") and not report.get("draft_pending")
            and checkpoint_body(report.get("note")) == checkpoint_body(source.decode()))


def verify_context(api, scope, checkpoint=True):
    context, incoming = scope["pattern_buffer"], scope["incoming"]
    binding = pb_status(api, incoming, context["enrollment_id"])
    require(binding["state"] == "active" and binding["file_status"] == "valid"
            and binding["source_sha256"] == context["standing"]["sha256"],
            "Incoming standing context is missing or no longer matches the handoff")
    if checkpoint and binding["role"] in ("orchestrator", "fleet-coordinator", "designer"):
        report = command_json(api, ["pattern-buffer", "checkpoint-read", *actor_args(incoming)])
        require(checkpoint_matches(report, context["checkpoint"]),
                "Incoming checkpoint publication is missing, changed or stale")
    return True


def apply_context(api, scope):
    context, incoming = scope["pattern_buffer"], scope["incoming"]
    exact = actor_args(incoming)
    state = pb_status(api, incoming, context["enrollment_id"])
    require(state["state"] in ("pending", "active"), "Incoming Pattern Buffer enrollment is no longer pending or active")
    result = command_json(api, ["pattern-buffer", "enrollment-adopt", *exact,
                                "--enrollment-id", context["enrollment_id"],
                                "--context-file", context["standing"]["path"],
                                "--checkpoint-file", context["checkpoint"]["path"],
                                "--evidence", operation_evidence(scope)])
    verify_context(api, scope, checkpoint=False)
    if result["checkpoint_setup_required"]:
        if not result["existing_checkpoint"]:
            checkpoint_file = prepared_checkpoint(scope)
            command_json(api, ["pattern-buffer", "checkpoint-enroll", *exact, "--file", checkpoint_file])
        else:
            checkpoint = command_json(api, ["pattern-buffer", "checkpoint-read", *exact])
            if not checkpoint_matches(checkpoint, context["checkpoint"]):
                require(not checkpoint.get("draft_pending"),
                        "Incoming checkpoint has an unpublished draft; inspect it before applying")
                command_json(api, ["pattern-buffer", "checkpoint-save", *exact, "--file", context["checkpoint"]["path"]])
        checkpoint = command_json(api, ["pattern-buffer", "checkpoint-read", *exact])
        require(checkpoint_matches(checkpoint, context["checkpoint"]),
                "Incoming checkpoint publication is missing, changed or stale")
        if checkpoint.get("enabled") is False or checkpoint.get("reminders") is False:
            return "Successor adopted the enrollment and published its checkpoint with reminders still held"
    return "Exact successor adopted the enrollment and published its reviewed checkpoint"


def owner_fields(value):
    return {field: value.get(field) for field in OWNER_FIELDS}


def matches_owner(value, owner):
    return (isinstance(value, dict) and all(isinstance(value.get(field), str)
            and value[field].lower() == owner[field] for field in OWNER_FIELDS))


def verify_hailing_generation(api, incoming):
    report = command_json(api, ["hailing-frequencies", "generation-check", "--session", incoming["session"]])
    require(report.get("result") == "same_process" and report.get("changed") is False,
            "Incoming Hailing enrollment does not match the exact live process generation")


def ensure_hailing(api, scope):
    outgoing, incoming = scope["outgoing"], scope["incoming"]

    def targets():
        return command_json(api, ["hailing-frequencies", "status"])["config"]["targets"]

    enrolled = targets()
    if any(matches_owner(target, incoming) for target in enrolled):
        verify_hailing_generation(api, incoming)
        return "Exact successor already enrolled; predecessor receipts remain available"
    previous = next((target for target in enrolled if matches_owner(target, outgoing)), None)
    require(previous is not None, "Exact Hailing predecessor enrollment is unavailable")
    require(not any(str(target.get("session")).lower() == incoming["session"] for target in enrolled),
            "Successor Hailing registration names a different pane")
    command_json(api, ["hailing-frequencies", "enroll", *actor_args(incoming), "--surface",
                       incoming["surface"], "--label", previous["label"]])
    require(any(matches_owner(target, incoming) for target in targets()), "Hailing enrollment was not confirmed")
    verify_hailing_generation(api, incoming)
    return "Exact successor enrolled; predecessor registration and receipts retained for its own obligations"


def apply_lane(api, scope, tool, root):
    outgoing, incoming, name = scope["outgoing"], scope["incoming"], scope["lane"]
    away = tool == "away-mode"
    field = "lanes" if away else "orchestrators"

    def owner():
        return command_json(api, [tool, "status"])[field].get(name)

    previous = owner()
    if matches_owner(previous, incoming):
        require(not away or previous.get("worktree") == root, "Away Mode successor checkout changed")
        return "Exact successor binding confirmed"
    require(matches_owner(previous, outgoing), "Notification lane has a different recorded owner")
    if away:
        command = [tool, "enroll", name, *actor_args(incoming), "--workspace", incoming["workspace"],
                   "--surface", incoming["surface"], "--worktree", root]
    else:
        command = [tool, "enroll-self", name, "--replace"]
    command_json(api, [*command, "--expect-owner", json.dumps(owner_fields(previous))])
    require(matches_owner(owner(), incoming), "Notification lane replacement was not confirmed")
    return "Exact successor notification binding confirmed"


def apply_warp(api, scope, key, root):
    outgoing, incoming = scope["outgoing"], scope["incoming"]
    inspected = command_json(api, ["warp-drive", "inspect", key])["reservation"]
    require(str(inspected.get("id", "")).lower() == key, "Enter the exact Warp reservation ID, without substituting a request key")
    require(inspected.get("worktree_path") == root, "Warp reservation is outside the handoff checkout")
    dispatch = inspected.get("wake_status")
    if all(str(inspected["owner"].get(field, "")).lower() == outgoing[field]
           for field in ("harness", "surface", "session")):
        if (dispatch in ("attempting", "uncertain", "queued")
                or not (inspected["state"] == "finished" or (inspected["state"] == "reserved"
                       and inspected.get("launch_intent_at") is not None))):
            return "retained", "Work or completion stays with its recorded owner; reconcile its exact reservation"
    receipt = command_json(api, ["warp-drive", "transfer", key, "--completion-only", *actor_args(incoming),
                                 "--surface", incoming["surface"], "--from-harness", outgoing["harness"],
                                 "--from-session", outgoing["session"], "--from-surface", outgoing["surface"],
                                 "--from-worktree", root, "--operation-id", scope["operation_id"],
                                 "--reason", operation_evidence(scope)])
    require(str(receipt.get("request_id")).lower() == key
            and str(receipt.get("operation_id")).lower() == scope["operation_id"],
            "Warp operation receipt does not match the selected reservation")
    return "moved", "Exact reservation and completion route transferred without resubmitting"


def apply_discord(api, scope, key):
    def thread():
        rows = command_json(api, ["discord-watch", "status"])["threads"]
        matches = [row for row in rows if row["thread"] == key]
        require(len(matches) == 1, "Discord thread is not uniquely registered")
        return matches[0]

    row = thread()
    outgoing, incoming = scope["outgoing"], scope["incoming"]
    if matches_owner(row["owner"], outgoing):
        if not row["open"] or row["remote_closed"]:
            return "retained", "Selected Discord thread closed; original owner retains history and receipts"
        command_json(api, ["discord-watch", "transfer", key, "--from-session", outgoing["session"],
                           "--from-generation", str(row["owner_generation"])])
    managed = command_json(api, ["discord-watch", "managed", key])
    require(managed.get("managed") is True and managed.get("owner_session", "").lower() == incoming["session"],
            "Exact successor Discord registration was not verified")
    return "moved", "Thread custody verified; frozen delivery attempts remain with their recorded target"


def apply_policy(api, scope, checkout):
    policy, outgoing = scope["policy_guard"], scope["outgoing"]
    args = [sys.executable, policy["runtime_cli"], "--cwd", checkout["root"], "--seat-id",
            policy["seat_id"], "transfer-pr", "--pr-url", policy["pr_url"], "--candidate", checkout["head"],
            "--target", policy["target"], "--from-harness", outgoing["harness"],
            "--from-session", outgoing["session"], "--operation-id", scope["operation_id"],
            "--evidence", operation_evidence(scope)]
    preview = command_json(api, args, timeout=90)
    receipt = preview if preview.get("state") == "applied" else command_json(
        api, [*args, "--apply", "--plan-sha256", preview["plan_sha256"]], timeout=90)
    require(receipt.get("state") == "applied", "Policy Guard scoped transfer was not confirmed")
    return "Exact PR checkout transferred; fresh successor evidence remains required"


def verify_completed_resource(api, scope, checkout, name):
    incoming = scope["incoming"]
    if name == "pattern-buffer":
        return verify_context(api, scope)
    if name == "hailing-frequencies":
        targets = command_json(api, [name, "status"])["config"]["targets"]
        verify_hailing_generation(api, incoming)
        return any(matches_owner(target, incoming) for target in targets)
    if name in ("away-mode", "model-preferences"):
        field = "lanes" if name == "away-mode" else "orchestrators"
        row = command_json(api, [name, "status"])[field].get(scope["lane"])
        return matches_owner(row, incoming) and (name != "away-mode" or row["worktree"] == checkout["root"])
    if name == "policy-guard":
        policy = scope["policy_guard"]
        status = command_json(api, [sys.executable, policy["runtime_cli"], "--cwd", checkout["root"],
                                    "status"], timeout=90)
        transfers = status.get("scoped_pr_transfers", [])
        owner = status.get("current_owner") or {}
        latest = transfers[-1] if transfers else {}
        request = latest.get("request", {})
        expected = {"harness": incoming["harness"], "session_id": incoming["session"]}
        return (latest.get("operation_id") == scope["operation_id"] and latest.get("state") == "applied"
                and request.get("to") == expected and request.get("pr_url") == policy["pr_url"]
                and status.get("product_root") == checkout["root"]
                and owner.get("state") == "matches" and owner.get("actual") == expected)
    tool, key = name.split(":", 1)
    if tool == "warp-drive":
        reservation = command_json(api, [tool, "inspect", key])["reservation"]
        owner = reservation["owner"]
        return (str(reservation.get("id", "")).lower() == key
                and reservation.get("worktree_path") == checkout["root"]
                and all(str(owner.get(field, "")).lower() == incoming[field]
                        for field in ("harness", "session", "surface")))
    if tool == "discord-watch":
        receipt = command_json(api, [tool, "managed", key])
        return receipt.get("managed") is True and receipt.get("owner_session", "").lower() == incoming["session"]
    if tool == "temporal-beacon":
        timer = command_json(api, [tool, "inspect", key])["timer"]
        return matches_owner(timer, incoming)
    return False


def apply_components(api, record, save):
    plan = record["plan"]
    scope = plan["scope"]
    outcomes = record.setdefault("resources", {})
    steps = [
        ("pattern-buffer", lambda: ("moved", apply_context(api, scope))),
        ("hailing-frequencies", lambda: ("moved", ensure_hailing(api, scope))),
        ("away-mode", lambda: ("moved", apply_lane(api, scope, "away-mode", plan["checkout"]["root"]))),
        ("model-preferences", lambda: ("moved", apply_lane(api, scope, "model-preferences", plan["checkout"]["root"]))),
    ]
    if "policy_guard" in scope:
        steps.append(("policy-guard", lambda: ("moved", apply_policy(api, scope, plan["checkout"]))))
    required = {name for name, _ in steps}

    def resource_step(resource):
        tool, key = resource["tool"], resource["id"]
        if tool == "discord-watch":
            return apply_discord(api, scope, key)
        if tool == "warp-drive":
            return apply_warp(api, scope, key, plan["checkout"]["root"])
        if tool == "temporal-beacon":
            outgoing = scope["outgoing"]
            receipt = command_json(api, ["temporal-beacon", "transfer", key,
                "--from-session", outgoing["session"], "--from-surface", outgoing["surface"],
                "--from-workspace", outgoing["workspace"], "--operation-id", scope["operation_id"],
                "--approval-reference", operation_evidence(scope)])
            state = receipt.get("state")
            require(receipt.get("timer_id") == key and receipt.get("operation_id") == scope["operation_id"]
                    and state in ("moved", "retained"), "Temporal Beacon transfer receipt does not match")
            return state, receipt.get("reason") or "Timer ID, cadence and prior occurrences preserved"
        launch = command_json(api, ["model-preferences", "launch-inspect", key])
        require(launch.get("launch") == key and matches_owner(launch.get("recorded_owner"), scope["outgoing"]),
                "Review launch has no verified outgoing owner; reconcile its exact dispatch before handoff")
        return "retained", "Review launch remains with its verified dispatch owner; reconcile its exact launch"

    steps.extend((f"{resource['tool']}:{resource['id']}", lambda resource=resource: resource_step(resource))
                 for resource in scope["resources"])
    for name, step in steps:
        prior = outcomes.get(name, {})
        if prior.get("state") == "retained":
            continue
        already_moved = prior.get("state") == "moved" or prior.get("previously_moved") is True
        try:
            require(snapshot(api, scope, "incoming") == {key: plan[key] for key in ("checkout", "native", "component_pins")},
                    "Native owner or checkout changed during handoff")
            if already_moved:
                require(verify_completed_resource(api, scope, plan["checkout"], name),
                        "Previously moved resource no longer matches the recorded successor")
                state, detail = "moved", "Previously moved resource verified against its current owner"
            else:
                state, detail = step()
        except (ValueError, KeyError, TypeError, OSError) as exc:
            state, detail = "held", str(exc)
        owner = scope["incoming"] if state == "moved" else scope["outgoing"] if state == "retained" else None
        outcomes[name] = {"state": state, "owner": owner, "next_action": detail}
        if already_moved and state == "held":
            outcomes[name]["previously_moved"] = True
        save()
        if state == "held" and name in required:
            break
    if all(outcomes.get(name, {}).get("state") == "moved" for name in required) and not any(
            outcome["state"] == "held" for outcome in outcomes.values()):
        record.update(custody="transferred", writer=scope["incoming"], completed_at=timestamp())
        save()


def recovery_reference(value):
    require(isinstance(value, str) and 0 < len(value.strip()) <= 256 and "\n" not in value,
            "An exact reviewed recovery reference is required")
    return value.strip()


def journal_status(api, args):
    operation = exact_uuid(args.operation_id or private_json(args.scope, api.MAX_INPUT_BYTES).get("operation_id"))
    root = Path.cwd().resolve(strict=True)
    status, directories = api.git_directories("git", root)
    require(status == "ready", "Run status from the recorded Git checkout")
    gitdir = directories[0]
    folder = gitdir / "replicator-handoff"
    current = folder / "current.json"
    record = private_json(current, api.MAX_INPUT_BYTES) if current.exists() else None
    if record is None or record["plan"]["scope"]["operation_id"] != operation:
        archive = folder / (operation + ".json")
        record = private_json(archive, api.MAX_INPUT_BYTES) if archive.exists() else None
    return {"record": record, "live_owner_validation": "not_requested"}


def refresh_plan(record, plan, digest, args):
    require(record and record["plan_sha256"] == args.previous_plan_sha256
            and record["custody"] == "pending_component_transfer",
            "Refresh requires an incomplete operation and its exact prior digest")
    previous, current = record["plan"], plan
    require(previous["scope"] == current["scope"], "Recovery cannot change the approved owner pair or resource scope")
    old_checkout, new_checkout = previous["checkout"], current["checkout"]
    require(all(old_checkout[field] == new_checkout[field] for field in ("root", "gitdir", "branch")),
            "Recovery cannot move to a different checkout or branch")
    require(old_checkout["head"] == new_checkout["head"],
            "Candidate changed; restore the reviewed candidate before refreshing")
    require(digest != record["plan_sha256"], "Plan is already current")
    record.setdefault("recoveries", []).append({"previous_plan_sha256": record["plan_sha256"],
        "plan_sha256": digest, "evidence": recovery_reference(args.recovery_reference), "at": timestamp()})
    record.update(plan=plan, plan_sha256=digest, accepted=False)
    record.pop("accepted_at", None)


def abandon_operation(api, args, operation):
    root = Path.cwd().resolve(strict=True)
    status, directories = api.git_directories("git", root)
    require(status == "ready", "Run abandon from the recorded Git checkout")
    gitdir = directories[0]
    with locked_journal(gitdir) as path:
        record = private_json(path, api.MAX_INPUT_BYTES) if path.exists() else None
        require(record is not None and record["plan_sha256"] == args.plan_sha256 and not record["released"],
                "Abandon requires the recorded digest of an operation without a completed release")
        plan = record["plan"]
        scope = plan["scope"]
        require(scope["operation_id"] == operation and plan["checkout"]["root"] == str(root)
                and plan["checkout"]["gitdir"] == str(gitdir), "Abandon requires the exact recorded operation and checkout")
        cmux, inventory = native_inventory(api)
        owner_snapshot(api, cmux, inventory, scope["outgoing"], root)
        verify_actor(api, cmux, scope["outgoing"], "outgoing")
        current = pb_status(api, scope["outgoing"], scope["pattern_buffer"]["enrollment_id"])
        require(current["state"] == "active" and current["file_status"] == "valid",
                "Outgoing context is not safely active; recover its exact release")
        reference = recovery_reference(args.recovery_reference)
        try:
            receipt = command_json(api, [*release_command(scope), "--abandon"])
        except ValueError as error:
            raise ValueError("Pattern Buffer could not confirm abandonment; preserve and recover the original operation") from error
        require(receipt.get("state") == "abandoned"
                and receipt.get("enrollment_id") == scope["pattern_buffer"]["enrollment_id"]
                and receipt.get("evidence") == operation_evidence(scope),
                "Pattern Buffer abandonment receipt does not match the original operation")
        record.update(custody="abandoned", abandonment_reference=reference)
        write_record(path.with_name(operation + ".json"), record)
        path.unlink()
        return record


def execute(api, args):
    action = args.handoff_action
    if action == "status":
        require(args.operation_id or args.scope, "Status requires --operation-id or --scope")
        return journal_status(api, args)
    requested = private_json(args.scope, api.MAX_INPUT_BYTES)
    if action == "abandon":
        return abandon_operation(api, args, exact_uuid(requested.get("operation_id")))
    scope = explicit_scope(requested)
    actor = {"release": "outgoing", "accept": "incoming", "apply": "incoming",
             "refresh": "incoming", "retain": "incoming"}.get(action)
    observed = snapshot(api, scope, actor)
    plan = {"version": 1, "scope": scope, **observed}
    digest = sha256(plan)
    if action == "preview":
        return {"plan": plan, "plan_sha256": digest, "custody": "unchanged"}
    gitdir = Path(observed["checkout"]["gitdir"])
    require(args.plan_sha256 == digest, "Handoff plan changed; review a fresh preview")
    with locked_journal(gitdir) as path:
        require(snapshot(api, scope, actor) == observed, "Native owner or checkout changed before recording handoff")
        record = private_json(path, api.MAX_INPUT_BYTES) if path.exists() else None
        if action == "refresh":
            refresh_plan(record, plan, digest, args)
            write_record(path, record)
            return record
        if action == "release":
            if record is not None and record["plan_sha256"] != digest and record["custody"] == "transferred":
                former = record["plan"]["scope"]
                require(former["incoming"] == scope["outgoing"] and former["operation_id"] != scope["operation_id"],
                        "New outgoing owner does not match the completed handoff")
                write_record(path.with_name(former["operation_id"] + ".json"), record)
                record = None
            if record is None:
                require(not path.with_name(scope["operation_id"] + ".json").exists(), "Handoff operation was superseded")
                record = {"plan": plan, "plan_sha256": digest, "released": False,
                          "accepted": False, "custody": "pending_component_transfer"}
                write_record(path, record)
            require(record["plan_sha256"] == digest, "A different handoff already holds this checkout")
            if not record["released"]:
                release_context(api, scope)
                record.update(released=True, released_at=timestamp())
                write_record(path, record)
            return record
        require(record is not None and record["plan_sha256"] == digest and record["released"],
                "Acceptance requires the exact recorded outgoing release")
        if action == "accept" and not record["accepted"]:
            record.update(accepted=True, accepted_at=timestamp())
            write_record(path, record)
        if action in ("apply", "retain") and record["custody"] != "transferred":
            require(record["accepted"], "Apply or retain requires the exact recorded incoming acceptance")
            if action == "retain":
                selected = {f"{item['tool']}:{item['id']}" for item in scope["resources"]}
                outcome = record.get("resources", {}).get(args.resource)
                require(args.resource in selected and outcome and outcome["state"] == "held"
                        and not outcome.get("previously_moved"),
                        "Only a selected, held obligation whose transfer was never confirmed may be retained")
                record["resources"][args.resource] = {**outcome, "state": "retained",
                    "accountable_owner": scope["outgoing"], "retention_reference": recovery_reference(args.recovery_reference)}
                write_record(path, record)
            else:
                apply_components(api, record, lambda: write_record(path, record))
        return record
