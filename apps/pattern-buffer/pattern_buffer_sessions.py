"""Durable, session-named standing context enrollment for Pattern Buffer."""

from contextlib import contextmanager
from dataclasses import dataclass
import base64
import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import time
import uuid


VERSION = 1
SESSION_FILE_LIMIT = 64 * 1024
REGISTRY_LIMIT = 2 * 1024 * 1024
MAX_ENROLLMENTS = 1024
MAX_BINDINGS = 128
MAX_EVENTS = 2048
MAX_EVIDENCE_BYTES = 1024
LOCK_TIMEOUT_SECONDS = 5
DASHBOARD_TRANSACTION_FILE_LIMIT = 4 * 1024 * 1024
DASHBOARD_TRANSACTION_RECORD_LIMIT = 8 * 1024 * 1024
RETIREMENT_PROTOCOL = "pattern-buffer.enrollment-retirement.v1"
RETIREMENT_MARKER_SCAN_LIMIT = 32 * 1024 * 1024
HARNESS_NAMES = ("claude", "codex", "opencode")
ROLE_NAMES = ("implementer", "orchestrator", "fleet-coordinator", "designer")
RETIREMENT_MODES = ("ordinary", "coordinator-override")

_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\Z")
_SAFE_SESSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")
_OPENCODE_SESSION = re.compile(r"ses_[A-Za-z0-9]+\Z")
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
_META_PARTS = ("context-injector", "session-enrollments")


@dataclass(frozen=True)
class Binding:
    enrollment_id: str
    root: str
    gitdir: str
    harness: str
    session_id: str
    role: str
    state: str
    path: str
    source_file: str | None
    source_sha256: str | None
    source_bytes: int | None
    file_status: str
    history: tuple[dict, ...]
    predecessor: dict | None = None
    successor: dict | None = None
    retirement: dict | None = None

    @property
    def expected_path(self):
        return self.path


@dataclass(frozen=True)
class RetirementRequest:
    enrollment_id: str
    target_harness: str
    target_session_id: str
    operator_root: str
    operator_gitdir: str
    operator_harness: str
    operator_session_id: str
    operator_surface: str
    operator_workspace: str
    mode: str
    authorization_ref: str
    override_confirmed: bool


class StaleDashboardRevision(ValueError):
    """A dashboard edit no longer matches the registered session document."""


def _now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="microseconds")


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _lexists(path):
    try:
        os.lstat(path)
        return True
    except FileNotFoundError:
        return False


def _check_path(path, *, missing_final=False):
    path = Path(path)
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("path must be absolute and traversal-free")
    current = Path(path.anchor)
    for index, part in enumerate(path.parts[1:], 1):
        current /= part
        try:
            info = os.lstat(current)
        except FileNotFoundError:
            if missing_final and index == len(path.parts) - 1:
                return
            raise ValueError(f"path component is missing: {current}")
        if stat.S_ISLNK(info.st_mode):
            raise ValueError(f"path component must not be a symlink: {current}")
        if index < len(path.parts) - 1 and not stat.S_ISDIR(info.st_mode):
            raise ValueError(f"path parent must be a directory: {current}")
    return path


def _ensure_dirs(path):
    path = Path(path)
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("directory path must be absolute and traversal-free")
    current = Path(path.anchor)
    for part in path.parts[1:]:
        current /= part
        try:
            info = os.lstat(current)
        except FileNotFoundError:
            try:
                current.mkdir(mode=0o700)
            except FileExistsError:
                pass
            info = os.lstat(current)
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
            raise ValueError(f"directory component is unsafe: {current}")
    return path


def _read_file(path, limit, *, missing_ok=False):
    path = Path(path)
    try:
        _check_path(path, missing_final=missing_ok)
    except ValueError as error:
        if missing_ok and "path component is missing" in str(error):
            return None
        raise
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except FileNotFoundError:
        if missing_ok:
            return None
        raise ValueError(f"file is missing: {path}")
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise ValueError(f"expected a regular file no larger than {limit} bytes: {path}")
        data = bytearray()
        while len(data) <= limit:
            chunk = os.read(fd, min(16 * 1024, limit + 1 - len(data)))
            if not chunk:
                break
            data.extend(chunk)
        if len(data) > limit:
            raise ValueError(f"file exceeds {limit} bytes: {path}")
        return bytes(data)
    finally:
        os.close(fd)


def _atomic_write(path, data):
    path = Path(path)
    _ensure_dirs(path.parent)
    _check_path(path, missing_final=True)
    fd, temp_name = tempfile.mkstemp(prefix=".pending-", dir=path.parent)
    temp = Path(temp_name)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        _check_path(path, missing_final=True)
        try:
            current = os.lstat(path)
        except FileNotFoundError:
            current = None
        if current is not None and (stat.S_ISLNK(current.st_mode) or not stat.S_ISREG(current.st_mode)):
            raise ValueError(f"refusing to replace a non-regular file: {path}")
        os.replace(temp, path)
        dir_fd = os.open(path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
                         | getattr(os, "O_NOFOLLOW", 0))
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    finally:
        try:
            temp.unlink()
        except FileNotFoundError:
            pass


class DashboardPublication:
    def __init__(self, journal, scope, paths, preserve_external=()):
        self.journal = Path(journal)
        self.scope = scope
        self.paths = tuple(sorted({str(Path(path)) for path in paths}))
        self.preserve_external = {str(Path(path)) for path in preserve_external}
        if (not self.journal.is_absolute() or ".." in self.journal.parts
                or not isinstance(scope, str) or not scope or len(scope.encode("utf-8")) > 4096
                or not self.paths or len(self.paths) > 8
                or not self.preserve_external.issubset(self.paths)):
            raise ValueError("dashboard publication transaction identity is invalid")
        if any(not Path(path).is_absolute() or ".." in Path(path).parts for path in self.paths):
            raise ValueError("dashboard publication targets must be absolute and traversal-free")

    @staticmethod
    def _snapshot(data, ready=True):
        if not ready:
            return {"ready": False}
        if data is None:
            return {"ready": True, "present": False, "sha256": None, "data": None}
        return {"ready": True, "present": True, "sha256": _digest(data),
                "data": base64.b64encode(data).decode("ascii")}

    @staticmethod
    def _decode_snapshot(value):
        if not isinstance(value, dict) or type(value.get("ready")) is not bool:
            raise ValueError("dashboard publication transaction record is invalid")
        if not value["ready"]:
            if set(value) != {"ready"}:
                raise ValueError("dashboard publication transaction record is invalid")
            return False, None
        if (set(value) != {"ready", "present", "sha256", "data"}
                or type(value["present"]) is not bool):
            raise ValueError("dashboard publication transaction record is invalid")
        if not value["present"]:
            if value["sha256"] is not None or value["data"] is not None:
                raise ValueError("dashboard publication transaction record is invalid")
            return True, None
        try:
            data = base64.b64decode(value["data"], validate=True)
        except (TypeError, ValueError) as error:
            raise ValueError("dashboard publication transaction record is invalid") from error
        if (not isinstance(value["sha256"], str) or _digest(data) != value["sha256"]
                or len(data) > DASHBOARD_TRANSACTION_FILE_LIMIT):
            raise ValueError("dashboard publication transaction record is invalid")
        return True, data

    def _read(self):
        data = _read_file(self.journal, DASHBOARD_TRANSACTION_RECORD_LIMIT, missing_ok=True)
        if data is None:
            return None
        try:
            record = json.loads(data.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError) as error:
            raise ValueError(f"dashboard publication recovery record is unreadable: {self.journal}") from error
        if (not isinstance(record, dict) or set(record) != {"version", "scope", "files"}
                or type(record["version"]) is not int or record["version"] != 1
                or record["scope"] != self.scope or not isinstance(record["files"], list)
                or len(record["files"]) != len(self.paths)):
            raise ValueError(f"dashboard publication recovery record does not match this owner: {self.journal}")
        entries = {entry.get("path"): entry for entry in record["files"] if isinstance(entry, dict)}
        if set(entries) != set(self.paths):
            raise ValueError(f"dashboard publication recovery record does not match this owner: {self.journal}")
        for path, entry in entries.items():
            if (set(entry) != {"path", "preserve_external", "before", "after"}
                    or type(entry["preserve_external"]) is not bool
                    or entry["preserve_external"] != (path in self.preserve_external)):
                raise ValueError(f"dashboard publication recovery record does not match this owner: {self.journal}")
            before_ready, before = self._decode_snapshot(entry["before"])
            after_ready, after = self._decode_snapshot(entry["after"])
            if not before_ready:
                raise ValueError(f"dashboard publication recovery record is invalid: {self.journal}")
            if before is not None and len(before) > DASHBOARD_TRANSACTION_FILE_LIMIT:
                raise ValueError(f"dashboard publication recovery record is oversized: {self.journal}")
            if after_ready and after is not None and len(after) > DASHBOARD_TRANSACTION_FILE_LIMIT:
                raise ValueError(f"dashboard publication recovery record is oversized: {self.journal}")
        return record, entries

    def _write(self, record):
        data = (json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
        if len(data) > DASHBOARD_TRANSACTION_RECORD_LIMIT:
            raise ValueError(f"dashboard publication recovery record exceeds {DASHBOARD_TRANSACTION_RECORD_LIMIT} bytes")
        _ensure_dirs(self.journal.parent)
        _check_path(self.journal, missing_final=True)
        _atomic_write(self.journal, data)

    def _current(self, path):
        return _read_file(Path(path), DASHBOARD_TRANSACTION_FILE_LIMIT, missing_ok=True)

    def _remove(self):
        _check_path(self.journal)
        self.journal.unlink()
        descriptor = os.open(self.journal.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
                             | getattr(os, "O_NOFOLLOW", 0))
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

    @staticmethod
    def _restore(path, data):
        path = Path(path)
        if data is None:
            if _lexists(path):
                _check_path(path)
                path.unlink()
                descriptor = os.open(path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
                                     | getattr(os, "O_NOFOLLOW", 0))
                try:
                    os.fsync(descriptor)
                finally:
                    os.close(descriptor)
        else:
            _atomic_write(path, data)

    def begin(self, replacements, *, deferred=(), expected_before_digests=None):
        self.recover()
        if _lexists(self.journal):
            raise ValueError(f"dashboard publication recovery is still pending: {self.journal}")
        replacements = {str(Path(path)): data for path, data in replacements.items()}
        deferred = {str(Path(path)) for path in deferred}
        expected = {str(Path(path)): digest for path, digest in (expected_before_digests or {}).items()}
        if (not set(replacements).issubset(self.paths) or not deferred.issubset(self.paths)
                or set(replacements).intersection(deferred) or not set(expected).issubset(self.paths)):
            raise ValueError("dashboard publication transaction targets are invalid")
        files = []
        for path in self.paths:
            current = self._current(path)
            if path in expected and (None if current is None else _digest(current)) != expected[path]:
                raise ValueError(f"dashboard publication target changed before save: {path}; reload before publishing")
            if path in replacements:
                after = replacements[path]
                if after is not None and (not isinstance(after, bytes) or len(after) > DASHBOARD_TRANSACTION_FILE_LIMIT):
                    raise ValueError(f"dashboard publication target exceeds {DASHBOARD_TRANSACTION_FILE_LIMIT} bytes: {path}")
            else:
                after = current
            files.append({"path": path, "preserve_external": path in self.preserve_external,
                          "before": self._snapshot(current),
                          "after": self._snapshot(None, ready=False) if path in deferred else self._snapshot(after)})
        self._write({"version": 1, "scope": self.scope, "files": files})

    def set_after(self, path, data):
        path = str(Path(path))
        loaded = self._read()
        if loaded is None:
            raise ValueError(f"dashboard publication recovery record is missing: {self.journal}")
        record, entries = loaded
        entry = entries.get(path)
        if entry is None or (data is not None and not isinstance(data, bytes)):
            raise ValueError("dashboard publication transaction target is invalid")
        before_ready, before = self._decode_snapshot(entry["before"])
        if self._current(path) != before:
            raise ValueError(f"dashboard publication target changed before metadata write: {path}")
        entry["after"] = self._snapshot(data)
        self._write(record)

    def write(self, path):
        path = str(Path(path))
        loaded = self._read()
        if loaded is None:
            raise ValueError(f"dashboard publication recovery record is missing: {self.journal}")
        _record, entries = loaded
        entry = entries.get(path)
        if entry is None:
            raise ValueError("dashboard publication target is outside this transaction")
        before_ready, before = self._decode_snapshot(entry["before"])
        after_ready, after = self._decode_snapshot(entry["after"])
        if not before_ready or not after_ready:
            raise ValueError("dashboard publication target has no complete transaction intent")
        current = self._current(path)
        if current == after:
            return
        if current != before:
            raise ValueError(f"dashboard publication target changed outside this save: {path}")
        self._restore(path, after)
        if self._current(path) != after:
            raise ValueError(f"dashboard publication target did not retain the intended content: {path}")

    def commit(self):
        loaded = self._read()
        if loaded is None:
            raise ValueError(f"dashboard publication recovery record is missing: {self.journal}")
        _record, entries = loaded
        for path, entry in entries.items():
            if entry["preserve_external"]:
                continue
            after_ready, after = self._decode_snapshot(entry["after"])
            if not after_ready or self._current(path) != after:
                raise ValueError(f"dashboard publication is incomplete at {path}")
        self._remove()

    def recover(self):
        loaded = self._read()
        if loaded is None:
            return None
        _record, entries = loaded
        current = {path: self._current(path) for path in entries}
        conflicts = []
        committed = True
        for path, entry in entries.items():
            before_ready, before = self._decode_snapshot(entry["before"])
            after_ready, after = self._decode_snapshot(entry["after"])
            if entry["preserve_external"]:
                continue
            if current[path] != before and (not after_ready or current[path] != after):
                conflicts.append(path)
            if not after_ready or current[path] != after:
                committed = False
        if conflicts:
            details = ", ".join(conflicts)
            raise ValueError(f"dashboard publication recovery refused because {details} changed outside the transaction. No recovery files were written. Preserve {self.journal}, reconcile this exact document, then retry.")
        if not committed:
            for path, entry in entries.items():
                before_ready, before = self._decode_snapshot(entry["before"])
                after_ready, after = self._decode_snapshot(entry["after"])
                if not after_ready or current[path] != after or current[path] == before:
                    continue
                if entry["preserve_external"] and current[path] != after:
                    continue
                if self._current(path) != after:
                    raise ValueError(f"dashboard publication recovery refused because {path} changed during recovery. No further recovery files were written. Preserve {self.journal} and retry.")
                self._restore(path, before)
            result = "rolled_back"
        else:
            result = "committed"
        self._remove()
        return result


def _canonical_dir(value, label):
    try:
        path = Path(value).expanduser()
    except (TypeError, ValueError, OSError) as error:
        raise ValueError(f"{label} is not a usable path") from error
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError(f"{label} must be an absolute canonical path")
    _check_path(path)
    try:
        if path.resolve(strict=True) != path or not path.is_dir():
            raise ValueError(f"{label} must be a real canonical directory")
    except OSError as error:
        raise ValueError(f"{label} is unavailable") from error
    return path


def _root_gitdir(root, gitdir):
    root = _canonical_dir(root, "worktree root")
    gitdir = _canonical_dir(gitdir, "Git directory")
    marker = root / ".git"
    try:
        info = os.lstat(marker)
    except OSError as error:
        raise ValueError("worktree root has no safe Git marker") from error
    if stat.S_ISLNK(info.st_mode):
        raise ValueError("worktree Git marker must not be a symlink")
    if stat.S_ISDIR(info.st_mode):
        observed = marker.resolve(strict=True)
    elif stat.S_ISREG(info.st_mode):
        data = _read_file(marker, 4096)
        try:
            lines = data.decode("utf-8").splitlines()
        except UnicodeError as error:
            raise ValueError("worktree Git pointer is invalid") from error
        if len(lines) != 1 or not lines[0].startswith("gitdir: ") or not lines[0][8:]:
            raise ValueError("worktree Git pointer is invalid")
        pointer = Path(lines[0][8:])
        if not pointer.is_absolute():
            pointer = root / pointer
        observed = pointer.resolve(strict=True)
    else:
        raise ValueError("worktree Git marker must be a directory or regular file")
    if observed != gitdir:
        raise ValueError("Git directory does not belong to this exact worktree root")
    return root, gitdir


def _normalize_session(value, *, strict):
    message = "native session identifier must be a UUID or a safe opaque token"
    if not isinstance(value, str) or not value or len(value) > 128:
        if strict:
            raise ValueError(message)
        return None
    if _UUID.fullmatch(value):
        return value.lower()
    if _SAFE_SESSION.fullmatch(value) and ".." not in value:
        return value
    if strict:
        raise ValueError(message)
    return None


def _harness(value):
    if not isinstance(value, str) or value.casefold() not in HARNESS_NAMES:
        raise ValueError("harness must be claude, codex or opencode")
    return value.casefold()


def _role(value):
    if value not in ROLE_NAMES:
        raise ValueError("role must be one of: " + ", ".join(ROLE_NAMES))
    return value


def _evidence(value):
    if not isinstance(value, str):
        raise ValueError("explicit handoff evidence is required")
    value = value.strip()
    try:
        encoded = value.encode("utf-8")
    except UnicodeError as error:
        raise ValueError("handoff evidence must be valid UTF-8") from error
    if (not value or "\x00" in value or len(encoded) > MAX_EVIDENCE_BYTES
            or any(ord(char) < 32 and char not in "\n\t" for char in value)):
        raise ValueError(f"handoff evidence must be 1 to {MAX_EVIDENCE_BYTES} safe UTF-8 bytes")
    return value


def _identity(root, harness, session_id):
    harness = _harness(harness)
    session_id = _normalize_session(session_id, strict=True)
    if harness == "opencode" and not _OPENCODE_SESSION.fullmatch(session_id):
        raise ValueError("OpenCode requires the exact case-sensitive ses_ session ID")
    return {"root": str(root), "harness": harness, "session_id": session_id}


def _key(identity):
    return identity["harness"], identity["session_id"]


def _session_path(root, harness, session_id):
    return root / ".context-injector" / "sessions" / f"{harness}-{session_id}.md"


def _meta_path(gitdir):
    return Path(gitdir).joinpath(*_META_PARTS)


def _empty_registry(root, gitdir):
    return {"version": VERSION, "root": str(root), "gitdir": str(gitdir), "enrollments": {}}


def _valid_identity(value, root):
    if not isinstance(value, dict) or value.get("root") != str(root):
        raise ValueError("enrollment identity belongs to another worktree")
    harness = _harness(value.get("harness"))
    session_id = _normalize_session(value.get("session_id"), strict=True)
    if value.get("harness") != harness or value.get("session_id") != session_id:
        raise ValueError("enrollment identity is not canonical")
    return _identity(root, harness, session_id)


def _cmux_uuid(value, label):
    try:
        parsed = str(uuid.UUID(value))
    except (TypeError, ValueError, AttributeError) as error:
        raise ValueError(f"CMUX {label} must be a canonical UUID") from error
    if parsed != value.lower():
        raise ValueError(f"CMUX {label} must be a canonical UUID")
    return parsed


def _canonical_json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _registry_bytes(registry):
    return (json.dumps(registry, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _retirement_marker_matches(retirement, binding, marker):
    target = retirement.get("target") if isinstance(retirement, dict) else None
    if (not isinstance(target, dict) or target.get("harness") != binding["identity"]["harness"]
            or target.get("session_id") != binding["identity"]["session_id"]):
        return False
    return (marker.get("state") == "retired"
            and marker.get("retirement_id") == retirement.get("retirement_id")
            and marker.get("retirement_plan_sha256") == retirement.get("plan_sha256")
            and marker.get("retirement_receipt", retirement) == retirement)


def _validate_retirement_receipt(receipt, enrollment_id, root, gitdir, owner, binding):
    if (not isinstance(receipt, dict) or receipt.get("protocol") != RETIREMENT_PROTOCOL
            or receipt.get("mode") not in RETIREMENT_MODES
            or not isinstance(receipt.get("retired_at"), str)
            or not isinstance(receipt.get("findings"), dict)
            or not isinstance(receipt.get("preimages"), dict)):
        raise ValueError("session enrollment retirement receipt is invalid")
    plan_sha256 = receipt.get("plan_sha256")
    if not isinstance(plan_sha256, str) or not _DIGEST.fullmatch(plan_sha256):
        raise ValueError("session enrollment retirement receipt has an invalid plan digest")
    try:
        retirement_id = str(uuid.UUID(receipt.get("retirement_id")))
    except (ValueError, TypeError, AttributeError) as error:
        raise ValueError("session enrollment retirement receipt has an invalid ID") from error
    if retirement_id != receipt["retirement_id"] or retirement_id != str(
            uuid.uuid5(uuid.NAMESPACE_URL, RETIREMENT_PROTOCOL + ":" + plan_sha256)):
        raise ValueError("session enrollment retirement receipt ID is inconsistent")
    target = receipt.get("target")
    if (not isinstance(target, dict) or target.get("enrollment_id") != enrollment_id
            or target.get("root") != str(root) or target.get("gitdir") != str(gitdir)
            or target.get("harness") != owner.get("harness")
            or target.get("session_id") != owner.get("session_id")
            or target.get("role") != binding.get("role")):
        raise ValueError("session enrollment retirement receipt targets another binding")
    operator = receipt.get("operator")
    if not isinstance(operator, dict):
        raise ValueError("session enrollment retirement receipt has no operator identity")
    try:
        operator_root = _recorded_dir(operator.get("root"), "operator worktree root")
        _recorded_dir(operator.get("gitdir"), "operator Git directory")
        _valid_identity(operator, operator_root)
        if _enrollment_id(operator.get("enrollment_id")) != operator.get("enrollment_id"):
            raise ValueError("operator enrollment ID is not canonical")
        _cmux_uuid(operator.get("surface"), "operator surface")
        _cmux_uuid(operator.get("workspace"), "operator workspace")
    except ValueError as error:
        raise ValueError("session enrollment retirement receipt operator worktree or native location is invalid") from error
    if operator.get("role") != "fleet-coordinator":
        raise ValueError("session enrollment retirement receipt operator identity is invalid")
    authorization = receipt.get("authorization")
    if (not isinstance(authorization, dict)
            or authorization.get("reference") != _evidence(authorization.get("reference"))
            or authorization.get("authenticated_by_tool") is not False):
        raise ValueError("session enrollment retirement authorization receipt is invalid")
    if receipt["mode"] == "coordinator-override" and authorization.get("override_confirmed") is not True:
        raise ValueError("session enrollment retirement override confirmation is missing")


def _recorded_dir(value, label):
    if not isinstance(value, str):
        raise ValueError(f"{label} must be an absolute canonical path")
    path = Path(value)
    if "\x00" in value or not path.is_absolute() or ".." in path.parts or str(path) != value:
        raise ValueError(f"{label} must be an absolute canonical path")
    return path


def _validate_registry(value, root, gitdir):
    if (not isinstance(value, dict) or value.get("version") != VERSION
            or value.get("root") != str(root) or value.get("gitdir") != str(gitdir)):
        raise ValueError("session enrollment registry is corrupt or bound to another worktree")
    records = value.get("enrollments")
    if not isinstance(records, dict) or len(records) > MAX_ENROLLMENTS:
        raise ValueError("session enrollment registry is invalid")
    seen, pending, returning = set(), set(), set()
    for enrollment_id, record in records.items():
        try:
            valid_id = str(uuid.UUID(enrollment_id))
        except (TypeError, ValueError, AttributeError) as error:
            raise ValueError("session enrollment registry has an invalid ID") from error
        if valid_id != enrollment_id or not isinstance(record, dict):
            raise ValueError("session enrollment registry has a noncanonical record")
        bindings, events = record.get("bindings"), record.get("events")
        if (record.get("enrollment_id") != enrollment_id or not isinstance(bindings, list)
                or not 1 <= len(bindings) <= MAX_BINDINGS
                or not isinstance(events, list) or len(events) > MAX_EVENTS):
            raise ValueError("session enrollment history is invalid")
        active = []
        for binding in bindings:
            if not isinstance(binding, dict):
                raise ValueError("session enrollment binding is invalid")
            identity = _valid_identity(binding.get("identity"), root)
            key = _key(identity)
            if key in seen:
                raise ValueError("native session identity is bound more than once")
            seen.add(key)
            digest = binding.get("source_sha256")
            size = binding.get("source_bytes")
            if (binding.get("role") not in ROLE_NAMES
                    or binding.get("state") not in ("active", "released", "retired")
                    or not isinstance(binding.get("source_file"), str)
                    or len(binding["source_file"].encode("utf-8")) > 4096
                    or "\x00" in binding["source_file"]
                    or not isinstance(digest, str) or not _DIGEST.fullmatch(digest)
                    or isinstance(size, bool) or not isinstance(size, int)
                    or not 1 <= size <= SESSION_FILE_LIMIT):
                raise ValueError("session enrollment binding is invalid")
            if binding["state"] == "active":
                active.append(identity)
        owner, successor = record.get("active_identity"), record.get("pending_successor")
        if owner is None:
            if active or not isinstance(successor, dict):
                raise ValueError("released enrollment must name an explicit successor")
            key = _key(_valid_identity(successor, root))
            destination = next((item for item in bindings if _key(item["identity"]) == key), None)
            if destination is not None:
                release_event = events[-1] if events and isinstance(events[-1], dict) else {}
                if (destination["state"] != "retired" or release_event.get("action") != "released"
                        or release_event.get("next_identity") != successor
                        or release_event.get("returning") is not True):
                    raise ValueError("pending successor identity is already in use")
                returning.add(key)
            if key in pending:
                raise ValueError("pending successor identity is already in use")
            pending.add(key)
        else:
            owner = _valid_identity(owner, root)
            if len(active) != 1 or active[0] != owner or successor is not None:
                raise ValueError("enrollment must have exactly one active owner")
        retirement = record.get("retirement")
        if retirement is not None:
            if owner is None or successor is not None:
                raise ValueError("retired enrollment must retain its exact compatibility owner")
            retired_binding = next((item for item in bindings if item["identity"] == owner), None)
            if retired_binding is None or retired_binding["state"] != "active":
                raise ValueError("retired enrollment compatibility owner is invalid")
            _validate_retirement_receipt(retirement, enrollment_id, root, gitdir, owner, retired_binding)
        if any(not isinstance(event, dict) or not isinstance(event.get("action"), str)
               or not isinstance(event.get("at"), str) for event in events):
            raise ValueError("session enrollment event history is invalid")
    if seen.intersection(pending) != returning:
        raise ValueError("pending successor identity is already bound")
    return value


def _read_registry(meta):
    path = meta / "registry.json"
    data = _read_file(path, REGISTRY_LIMIT, missing_ok=True)
    if data is None:
        return None
    try:
        return json.loads(data.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as error:
        raise ValueError("session enrollment registry is corrupt") from error


def _write_registry(meta, registry):
    data = _registry_bytes(registry)
    if len(data) > REGISTRY_LIMIT:
        raise ValueError(f"session enrollment registry exceeds {REGISTRY_LIMIT} bytes")
    _atomic_write(meta / "registry.json", data)


def _check_registry_size(registry):
    data = (json.dumps(registry, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    if len(data) > REGISTRY_LIMIT:
        raise ValueError(f"session enrollment registry exceeds {REGISTRY_LIMIT} bytes")


@contextmanager
def _locked(root, gitdir, *, create):
    meta = _meta_path(gitdir)
    if create:
        _ensure_dirs(meta)
    else:
        try:
            _check_path(meta)
        except ValueError as error:
            if "missing" in str(error):
                yield None, _empty_registry(root, gitdir)
                return
            raise
    lock_path = meta / "registry.lock"
    registry_path = meta / "registry.json"
    if not create and not _lexists(lock_path) and not _lexists(registry_path):
        yield meta, _empty_registry(root, gitdir)
        return
    _ensure_dirs(meta)
    _check_path(lock_path, missing_final=True)
    fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("session enrollment lock is not a regular file")
        deadline = time.monotonic() + LOCK_TIMEOUT_SECONDS
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise ValueError("another session enrollment operation holds the registry")
                time.sleep(0.025)
        try:
            value = _read_registry(meta)
            if value is None:
                value = _empty_registry(root, gitdir)
            else:
                _validate_registry(value, root, gitdir)
            yield meta, value
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _marker_path(meta, harness, session_id):
    key = hashlib.sha256(f"{harness}\0{session_id}".encode()).hexdigest()
    return meta / "bindings" / f"{key}.json"


def _read_marker(meta, harness, session_id):
    path = _marker_path(meta, harness, session_id)
    data = _read_file(path, 16 * 1024, missing_ok=True)
    if data is None:
        return None
    try:
        marker = json.loads(data.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as error:
        raise ValueError("exact-session required-binding marker is corrupt") from error
    if (not isinstance(marker, dict) or marker.get("harness") != harness
            or marker.get("session_id") != session_id or marker.get("state") not in
            ("active", "pending", "released", "retired")):
        raise ValueError("exact-session required-binding marker is invalid")
    return marker


def _write_marker(meta, enrollment_id, identity, state, role, digest=None, *,
                  predecessor=None, successor=None, release_evidence=None,
                  adoption_evidence=None, timers_safe=None):
    marker = {"enrollment_id": enrollment_id, **identity, "state": state, "role": role,
              "source_sha256": digest, "predecessor": predecessor, "successor": successor,
              "release_evidence": release_evidence, "adoption_evidence": adoption_evidence,
              "timers_safe": timers_safe}
    _atomic_write(_marker_path(meta, identity["harness"], identity["session_id"]),
                  (json.dumps(marker, sort_keys=True) + "\n").encode("utf-8"))


def _check_marker(meta, root, enrollment_id, binding, record=None):
    identity = binding["identity"]
    marker = _read_marker(meta, identity["harness"], identity["session_id"])
    registry_retirement = record.get("retirement") if isinstance(record, dict) else None
    marker_retirement = marker.get("retirement_receipt") if isinstance(marker, dict) else None
    if (marker_retirement is not None and registry_retirement is not None
            and marker_retirement != registry_retirement):
        raise ValueError("retired enrollment marker and registry receipt disagree")
    retirement = marker_retirement if marker_retirement is not None else registry_retirement
    target = retirement.get("target") if isinstance(retirement, dict) else None
    is_retired_target = (isinstance(target, dict) and target.get("harness") == identity["harness"]
                         and target.get("session_id") == identity["session_id"])
    if marker_retirement is not None or (retirement is not None and is_retired_target):
        owner = _identity(root, identity["harness"], identity["session_id"])
        _validate_retirement_receipt(retirement, enrollment_id, root, meta.parent.parent, owner, binding)
    expected_state = "retired" if is_retired_target else binding["state"]
    if (marker is None or marker.get("root") != str(root)
            or marker.get("enrollment_id") != enrollment_id
            or marker.get("state") != expected_state or marker.get("role") != binding["role"]
            or marker.get("source_sha256") != binding["source_sha256"]
            or marker.get("predecessor") != binding.get("predecessor")
            or marker.get("successor") != binding.get("successor")):
        raise ValueError("exact-session required-binding marker is missing or inconsistent")
    if ((is_retired_target and retirement is not None
         and not _retirement_marker_matches(retirement, binding, marker))
            or (marker_retirement is not None and not is_retired_target)):
        raise ValueError("retired enrollment marker does not match its durable retirement receipt")
    return marker


def _find(record, harness, session_id):
    if record:
        for binding in record["bindings"]:
            identity = binding["identity"]
            if identity["harness"] == harness and identity["session_id"] == session_id:
                return binding
    return None


def _find_record(registry, harness, session_id):
    for record in registry["enrollments"].values():
        binding = _find(record, harness, session_id)
        if binding:
            return record, binding
    return None, None


def _dashboard_context_publication(meta, root, gitdir, enrollment_id, harness, session_id):
    identity = {"root": str(root), "gitdir": str(gitdir), "harness": harness,
                "session": session_id, "enrollment_id": enrollment_id}
    key = _digest(json.dumps(identity, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":")).encode("utf-8"))
    source = _session_path(root, harness, session_id)
    marker = _marker_path(meta, harness, session_id)
    registry = meta / "registry.json"
    journal = meta / "dashboard-publications" / f"{key}.json"
    scope = "pattern-buffer.dashboard-context.v1:" + key
    return DashboardPublication(journal, scope, (source, marker, registry))


def recover_dashboard_context(root, gitdir, harness, session_id):
    harness = _harness(harness)
    session_id = _normalize_session(session_id, strict=True)
    root, gitdir = _root_gitdir(root, gitdir)
    with _locked(root, gitdir, create=False) as (meta, registry):
        if meta is None:
            return None
        record, binding = _find_record(registry, harness, session_id)
        if record is None or binding is None:
            return None
        publication = _dashboard_context_publication(
            meta, root, gitdir, record["enrollment_id"], harness, session_id)
        return publication.recover()


def _pending_record(registry, harness, session_id):
    for record in registry["enrollments"].values():
        successor = record.get("pending_successor")
        if successor and successor["harness"] == harness and successor["session_id"] == session_id:
            release_event = record["events"][-1] if record["events"] else {}
            previous = release_event.get("identity") or {}
            outgoing = _find(record, previous.get("harness"), previous.get("session_id"))
            if release_event.get("action") != "released" or not outgoing or outgoing["state"] != "released":
                raise ValueError("pending successor lacks an exact release")
            return record, outgoing
    return None, None


def _check_pending_marker(meta, root, enrollment_id, identity, outgoing):
    marker = _read_marker(meta, identity["harness"], identity["session_id"])
    if (marker is None or marker.get("root") != str(root)
            or marker.get("enrollment_id") != enrollment_id
            or marker.get("state") not in ("pending", "active") or marker.get("role") != outgoing["role"]
            or marker.get("predecessor") != outgoing["identity"]):
        raise ValueError("pending successor marker is missing or inconsistent")
    if marker["state"] == "active" and (
            not marker.get("adoption_evidence") or marker.get("timers_safe") is not True):
        raise ValueError("pending successor marker lacks interrupted adoption evidence")


def _file_status(root, binding):
    identity = binding["identity"]
    path = _session_path(root, identity["harness"], identity["session_id"])
    try:
        data = _read_file(path, SESSION_FILE_LIMIT, missing_ok=True)
    except ValueError:
        return "unsafe"
    except OSError:
        return "unreadable"
    if data is None:
        return "missing"
    try:
        text = data.decode("utf-8")
    except UnicodeError:
        return "invalid"
    if not text or "\x00" in text:
        return "invalid"
    return "valid" if _digest(data) == binding["source_sha256"] else "changed"


def _copy(value):
    return json.loads(json.dumps(value, ensure_ascii=False))


def _public(root, gitdir, enrollment_id, record, binding, marker=None):
    identity = binding["identity"]
    retirement = record.get("retirement")
    if retirement is None and isinstance(marker, dict):
        retirement = marker.get("retirement_receipt")
    target = retirement.get("target") if isinstance(retirement, dict) else None
    retired = (isinstance(target, dict) and target.get("harness") == identity["harness"]
               and target.get("session_id") == identity["session_id"])
    return Binding(enrollment_id, str(root), str(gitdir), identity["harness"], identity["session_id"],
                   binding["role"], "retired" if retired or binding["state"] == "retired" else binding["state"],
                   str(_session_path(root, identity["harness"], identity["session_id"])),
                   binding["source_file"], binding["source_sha256"], binding["source_bytes"],
                   _file_status(root, binding), tuple(_copy(event) for event in record["events"]),
                   _copy(binding["predecessor"]) if binding.get("predecessor") else None,
                   _copy(binding["successor"]) if binding.get("successor") else None,
                   _copy(retirement) if retired else None)


def _pending_binding(root, gitdir, enrollment_id, record, outgoing):
    identity = record["pending_successor"]
    return Binding(enrollment_id, str(root), str(gitdir), identity["harness"], identity["session_id"],
                   outgoing["role"], "pending",
                   str(_session_path(root, identity["harness"], identity["session_id"])),
                   None, None, None, "pending", tuple(_copy(event) for event in record["events"]),
                   _copy(outgoing["identity"]), None)


def _all_keys(registry):
    result = set()
    for record in registry["enrollments"].values():
        result.update(_key(binding["identity"]) for binding in record["bindings"])
        if record.get("pending_successor"):
            result.add(_key(record["pending_successor"]))
    return result


def _check_collision(registry, harness, session_id):
    root = Path(registry["root"])
    expected = _session_path(root, harness, session_id).name.casefold()
    for record in registry["enrollments"].values():
        identities = [binding["identity"] for binding in record["bindings"]]
        if record.get("pending_successor"):
            identities.append(record["pending_successor"])
        for identity in identities:
            path = _session_path(root, identity["harness"], identity["session_id"]).name
            if identity["harness"] == harness and path.casefold() == expected and identity["session_id"] != session_id:
                raise ValueError("session filename collides with another native identity")


def _append_event(record, action, **fields):
    if len(record["events"]) >= MAX_EVENTS:
        raise ValueError("handoff history is full; preserve it and create a new enrollment")
    record["events"].append({"event_id": str(uuid.uuid4()), "action": action, "at": _now(), **fields})
    record["updated_at"] = record["events"][-1]["at"]


def _read_session(root, harness, session_id):
    return _read_file(_session_path(root, harness, session_id), SESSION_FILE_LIMIT, missing_ok=True)


def _read_reviewable_session(root, harness, session_id):
    """Read a safe registered target for explicit repair, without following symlinks."""
    path = _session_path(root, harness, session_id)
    try:
        _check_path(path.parent)
    except ValueError as error:
        if "path component is missing" in str(error):
            return None, None, None
        raise
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return None, None, None
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise ValueError("registered context path is unsafe to replace")
    if info.st_size > SESSION_FILE_LIMIT:
        return None, info.st_size, None
    data = _read_file(path, SESSION_FILE_LIMIT)
    return data, len(data), _digest(data)


def _write_session(root, harness, session_id, data):
    _atomic_write(_session_path(root, harness, session_id), data)


def _enrollment_id(value):
    try:
        result = str(uuid.UUID(value))
    except (ValueError, TypeError, AttributeError) as error:
        raise ValueError("durable enrollment ID must be a canonical UUID") from error
    if result != value:
        raise ValueError("durable enrollment ID must be lowercase canonical UUID text")
    return result


def _record(registry, enrollment_id):
    record = registry["enrollments"].get(enrollment_id)
    if record is None:
        raise ValueError("durable enrollment ID is missing from this worktree")
    return record


def _validate(text, path, role, validator):
    if not callable(validator):
        raise ValueError("a validation callback is required")
    result = validator(text, path, role)
    if result is False or (isinstance(result, dict) and result.get("valid") is False):
        raise ValueError("standing context validation was rejected")
    if getattr(result, "valid", True) is False:
        raise ValueError("standing context validation was rejected")


def _source(source_file):
    try:
        path = Path(source_file).expanduser()
    except (TypeError, ValueError, OSError) as error:
        raise ValueError("source file must be an absolute regular file") from error
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("source file must be absolute and traversal-free")
    path = Path(os.path.abspath(os.fspath(path)))
    if len(str(path).encode("utf-8")) > 4096:
        raise ValueError("source path is too long")
    data = _read_file(path, SESSION_FILE_LIMIT)
    if not data or b"\0" in data:
        raise ValueError("source file must contain nonempty UTF-8 Markdown without NUL bytes")
    try:
        text = data.decode("utf-8")
    except UnicodeError as error:
        raise ValueError("source file must be valid UTF-8") from error
    return path, text, data


def lookup(root, gitdir, harness, session_id):
    """Return the exact binding, including released, retired, or pending state."""
    session_id = _normalize_session(session_id, strict=False)
    if session_id is None:
        return None
    harness = _harness(harness)
    root, gitdir = _root_gitdir(root, gitdir)
    with _locked(root, gitdir, create=False) as (meta, registry):
        if meta is None:
            return None
        record, outgoing = _pending_record(registry, harness, session_id)
        if record:
            _check_pending_marker(meta, root, record["enrollment_id"], record["pending_successor"], outgoing)
            return _pending_binding(root, gitdir, record["enrollment_id"], record, outgoing)
        record, binding = _find_record(registry, harness, session_id)
        if binding:
            marker = _check_marker(meta, root, record["enrollment_id"], binding, record)
            return _public(root, gitdir, record["enrollment_id"], record, binding, marker)
        if _read_marker(meta, harness, session_id) is not None:
            raise ValueError("required-binding marker references missing enrollment metadata")
        return None


def lookup_readonly(root, gitdir, harness, session_id):
    """Inspect one binding without creating or acquiring a registry lock file."""
    session_id = _normalize_session(session_id, strict=False)
    if session_id is None:
        return None
    harness = _harness(harness)
    root, gitdir = _root_gitdir(root, gitdir)
    meta = _meta_path(gitdir)
    if not _lexists(meta):
        return None
    _check_path(meta)
    registry = _read_registry(meta)
    if registry is None:
        if _lexists(meta / "bindings"):
            marker = _read_marker(meta, harness, session_id)
            if marker is not None:
                raise ValueError("required-binding marker references missing enrollment metadata")
        return None
    _validate_registry(registry, root, gitdir)
    record, outgoing = _pending_record(registry, harness, session_id)
    if record:
        _check_pending_marker(meta, root, record["enrollment_id"], record["pending_successor"], outgoing)
        return _pending_binding(root, gitdir, record["enrollment_id"], record, outgoing)
    record, binding = _find_record(registry, harness, session_id)
    if binding:
        marker = _check_marker(meta, root, record["enrollment_id"], binding, record)
        return _public(root, gitdir, record["enrollment_id"], record, binding, marker)
    if _read_marker(meta, harness, session_id) is not None:
        raise ValueError("required-binding marker references missing enrollment metadata")
    return None


def status(root, gitdir, harness, session_id):
    """Return status for one exact native identity."""
    return lookup(root, gitdir, harness, session_id)


def _role_holders(root, meta, registry, role):
    """Return valid live or pending enrollments that hold this role."""
    holders = []
    for record in registry["enrollments"].values():
        if record["bindings"][-1]["role"] != role:
            continue
        identity = record["active_identity"] or record.get("pending_successor")
        if identity is None:
            continue
        if record["active_identity"] is not None:
            binding = _find(record, identity["harness"], identity["session_id"])
            if binding is None:
                raise ValueError("active role holder has no exact enrollment binding")
            marker = _check_marker(meta, root, record["enrollment_id"], binding, record)
            if record.get("retirement") is not None or marker.get("retirement_receipt") is not None:
                continue
        else:
            _, outgoing = _pending_record({"enrollments": {record["enrollment_id"]: record}},
                                          identity["harness"], identity["session_id"])
            _check_pending_marker(meta, root, record["enrollment_id"], identity, outgoing)
        holders.append(record)
    return holders


def role_holders_readonly(root, gitdir, role):
    """List other enrollments holding a role without creating or locking registry state."""
    role = _role(role)
    root, gitdir = _root_gitdir(root, gitdir)
    meta = _meta_path(gitdir)
    if not _lexists(meta):
        return []
    _check_path(meta)
    registry = _read_registry(meta)
    if registry is None:
        return []
    _validate_registry(registry, root, gitdir)
    result = []
    for record in _role_holders(root, meta, registry, role):
        identity = record["active_identity"] or record["pending_successor"]
        result.append({"enrollment_id": record["enrollment_id"], "harness": identity["harness"],
                       "session_id": identity["session_id"],
                       "state": "active" if record["active_identity"] is not None else "pending"})
    return result


def dashboard_orchestrator_holders(root, gitdir, selected_owner=None):
    """Recover and list active dashboard owners after applying an optional exact selector."""
    root, gitdir = _root_gitdir(root, gitdir)
    if selected_owner is not None:
        if not isinstance(selected_owner, dict) or set(selected_owner) != {"harness", "session"}:
            raise ValueError("dashboard owner selector is invalid")
        selected_identity = _identity(root, selected_owner["harness"], selected_owner["session"])
        if (selected_identity["harness"] != selected_owner["harness"]
                or selected_identity["session_id"] != selected_owner["session"]):
            raise ValueError("dashboard owner selector must use a canonical harness and session identity")
        selected_owner = (selected_identity["harness"], selected_identity["session_id"])
    holders, errors = [], []
    with _locked(root, gitdir, create=False) as (meta, registry):
        if meta is None:
            return holders, errors
        for enrollment_id, record in registry["enrollments"].items():
            identity = record["active_identity"]
            if identity is None:
                continue
            if (selected_owner is not None
                    and (identity["harness"], identity["session_id"]) != selected_owner):
                continue
            if (record["bindings"][-1]["role"] != "orchestrator"
                    or record.get("retirement") is not None):
                continue
            binding = _find(record, identity["harness"], identity["session_id"])
            if binding is None or binding["state"] != "active" or binding["role"] != "orchestrator":
                continue
            try:
                _dashboard_context_publication(
                    meta, root, gitdir, enrollment_id, identity["harness"],
                    identity["session_id"]).recover()
                marker = _check_marker(meta, root, enrollment_id, binding, record)
                if marker.get("retirement_receipt") is not None:
                    continue
                holders.append(_public(root, gitdir, enrollment_id, record, binding, marker))
            except (OSError, ValueError, TypeError, UnicodeError) as error:
                errors.append({"enrollment_id": enrollment_id,
                               "harness": identity["harness"],
                               "session_id": identity["session_id"],
                               "error": str(error)})
    return holders, errors


def enroll(root, gitdir, harness, session_id, source_file, role, validator, *,
           reviewed_update=False, evidence=None, from_role=None, exclusive_role=False):
    """Create an enrollment or explicitly review an update by its active owner.

    exclusive_role refuses a new enrollment while another active or pending seat in this
    worktree already uses the same role, so a self-initialized seat cannot duplicate an owner.
    """
    harness, session_id, role = _harness(harness), _normalize_session(session_id, strict=True), _role(role)
    if type(reviewed_update) is not bool:
        raise ValueError("reviewed_update must be an explicit boolean")
    if from_role is not None and (not reviewed_update or {from_role, role} != {"orchestrator", "designer"}):
        raise ValueError("reviewed role changes support only orchestrator and designer")
    evidence = _evidence(evidence) if reviewed_update else None
    root, gitdir = _root_gitdir(root, gitdir)
    source_file, text, data = _source(source_file)
    expected = _session_path(root, harness, session_id)
    _validate(text, expected, role, validator)
    identity = _identity(root, harness, session_id)

    with _locked(root, gitdir, create=True) as (meta, registry):
        record, current = _find_record(registry, harness, session_id)
        if current:
            if record.get("retirement") is not None:
                raise ValueError("retired enrollment cannot receive a context update")
            if (current["state"] != "active" or record["active_identity"] != identity
                    or not reviewed_update or current["role"] != (from_role or role)):
                raise ValueError("only the active same owner may submit a reviewed context update")
            marker = _check_marker(meta, root, record["enrollment_id"], current, record)
            if marker.get("retirement_receipt") is not None:
                raise ValueError("retired enrollment cannot receive a context update")
            old, observed_size, observed_digest = _read_reviewable_session(root, harness, session_id)
            if (from_role is None and old is not None and observed_digest == current["source_sha256"]
                    and old == data and current["source_file"] == str(source_file)):
                return _public(root, gitdir, record["enrollment_id"], record, current)
            previous = current["source_sha256"]
            current.update(role=role, source_file=str(source_file), source_sha256=_digest(data),
                           source_bytes=len(data), updated_at=_now())
            _append_event(record, "reviewed_update", identity=identity, role=role,
                          previous_sha256=previous, source_sha256=current["source_sha256"],
                          observed_previous_sha256=observed_digest,
                          observed_previous_bytes=observed_size, evidence=evidence,
                          **({"previous_role": from_role} if from_role is not None else {}))
            _check_registry_size(registry)
            _write_session(root, harness, session_id, data)
            _write_marker(meta, record["enrollment_id"], identity, "active", role,
                          current["source_sha256"], predecessor=current.get("predecessor"),
                          successor=current.get("successor"))
            _write_registry(meta, registry)
            return _public(root, gitdir, record["enrollment_id"], record, current)
        if reviewed_update:
            raise ValueError("reviewed update requires this exact session's active enrollment")
        if exclusive_role and _role_holders(root, meta, registry, role):
            raise ValueError(f"the {role} seat in this worktree is already held by another enrollment; "
                             "the owner must release it to this session before adoption")
        if len(registry["enrollments"]) >= MAX_ENROLLMENTS:
            raise ValueError("session enrollment registry is full")
        _check_collision(registry, harness, session_id)
        if _read_marker(meta, harness, session_id) is not None:
            raise ValueError("required-binding marker exists without its registration")
        if (harness, session_id) in _all_keys(registry):
            raise ValueError("native session identity is already reserved")
        if _read_session(root, harness, session_id) is not None:
            raise ValueError("unregistered session file already exists; inspect it before enrollment")

        enrollment_id = str(uuid.uuid4())
        now = _now()
        binding = {"identity": identity, "role": role, "state": "active",
                   "source_file": str(source_file), "source_sha256": _digest(data),
                   "source_bytes": len(data), "created_at": now, "updated_at": now,
                   "predecessor": None, "successor": None}
        record = {"enrollment_id": enrollment_id, "created_at": now, "updated_at": now,
                  "active_identity": identity, "pending_successor": None,
                  "bindings": [binding], "events": []}
        _append_event(record, "enrolled", identity=identity, role=role,
                      source_sha256=binding["source_sha256"])
        registry["enrollments"][enrollment_id] = record
        _check_registry_size(registry)
        _write_marker(meta, enrollment_id, identity, "active", role, binding["source_sha256"])
        _write_session(root, harness, session_id, data)
        _write_registry(meta, registry)
        return _public(root, gitdir, enrollment_id, record, binding)


def publish_dashboard_context(root, gitdir, harness, session_id, expected_enrollment_id,
                              expected_revision, text, validator):
    """Publish one validated editor value to the exact active enrollment it loaded."""
    harness = _harness(harness)
    session_id = _normalize_session(session_id, strict=True)
    expected_enrollment_id = _enrollment_id(expected_enrollment_id)
    if not isinstance(expected_revision, str) or not _DIGEST.fullmatch(expected_revision):
        raise ValueError("standing context revision is invalid")
    if not isinstance(text, str):
        raise ValueError("standing context must be Markdown text")
    try:
        data = text.encode("utf-8")
    except UnicodeError as error:
        raise ValueError("standing context must be valid UTF-8") from error
    if not data or b"\0" in data or len(data) > SESSION_FILE_LIMIT:
        raise ValueError(f"standing context must contain nonempty Markdown no larger than {SESSION_FILE_LIMIT} bytes")

    root, gitdir = _root_gitdir(root, gitdir)
    identity = _identity(root, harness, session_id)
    expected_path = _session_path(root, harness, session_id)
    with _locked(root, gitdir, create=False) as (meta, registry):
        if meta is None:
            raise StaleDashboardRevision("standing context enrollment is no longer available; reload the dashboard")
        record, current = _find_record(registry, harness, session_id)
        if record is not None and current is not None:
            publication = _dashboard_context_publication(
                meta, root, gitdir, record["enrollment_id"], harness, session_id)
            publication.recover()
            registry = _read_registry(meta) or _empty_registry(root, gitdir)
            _validate_registry(registry, root, gitdir)
            record, current = _find_record(registry, harness, session_id)
        if (record is None or current is None or current.get("state") != "active"
                or record.get("active_identity") != identity or record.get("retirement") is not None):
            raise StaleDashboardRevision("standing context owner is no longer active; reload the dashboard")
        if record.get("enrollment_id") != expected_enrollment_id or current.get("role") != "orchestrator":
            raise StaleDashboardRevision("standing context enrollment or orchestrator role changed; reload the dashboard")
        if current.get("source_sha256") != expected_revision:
            raise StaleDashboardRevision("standing context changed after it was opened; reload before publishing")
        marker = _check_marker(meta, root, record["enrollment_id"], current, record)
        if marker.get("retirement_receipt") is not None:
            raise StaleDashboardRevision("standing context owner was retired; reload the dashboard")
        old, observed_size, observed_digest = _read_reviewable_session(root, harness, session_id)
        if old is None or observed_digest != expected_revision:
            raise StaleDashboardRevision("registered standing context changed outside publication; reload and inspect it")
        _validate(text, expected_path, current["role"], validator)
        if observed_digest == _digest(data):
            return _public(root, gitdir, record["enrollment_id"], record, current, marker)

        current.update(source_sha256=_digest(data), source_bytes=len(data), updated_at=_now())
        _append_event(record, "operator_dashboard_publish", identity=identity, role=current["role"],
                      previous_sha256=expected_revision, source_sha256=current["source_sha256"],
                      observed_previous_sha256=observed_digest, observed_previous_bytes=observed_size)
        _check_registry_size(registry)
        marker_data = {"enrollment_id": record["enrollment_id"], **identity, "state": "active",
                       "role": current["role"], "source_sha256": current["source_sha256"],
                       "predecessor": current.get("predecessor"), "successor": current.get("successor"),
                       "release_evidence": None, "adoption_evidence": None, "timers_safe": None}
        marker_path = _marker_path(meta, harness, session_id)
        registry_path = meta / "registry.json"
        publication = _dashboard_context_publication(
            meta, root, gitdir, record["enrollment_id"], harness, session_id)
        publication.begin({expected_path: data, marker_path: (json.dumps(marker_data, sort_keys=True) + "\n").encode("utf-8"),
                           registry_path: _registry_bytes(registry)},
                          expected_before_digests={expected_path: expected_revision})
        try:
            publication.write(expected_path)
            publication.write(marker_path)
            publication.write(registry_path)
            publication.commit()
        except Exception as error:
            try:
                publication.recover()
            except Exception as recovery_error:
                raise ValueError(f"standing context save failed and automatic dashboard recovery refused: {recovery_error}") from error
            raise
        return _public(root, gitdir, record["enrollment_id"], record, current)


def release(root, gitdir, enrollment_id, outgoing_harness, outgoing_session_id,
            next_harness, next_session_id, evidence, timers_safe, *, returning=False, mode="release"):
    """Reconcile, release or abandon the exact requested ownership transition."""
    if mode not in ("release", "preview", "abandon"):
        raise ValueError("unknown release mode")
    enrollment_id = _enrollment_id(enrollment_id)
    old_harness, old_session = _harness(outgoing_harness), _normalize_session(outgoing_session_id, strict=True)
    new_harness, new_session = _harness(next_harness), _normalize_session(next_session_id, strict=True)
    evidence = _evidence(evidence)
    if type(timers_safe) is not bool or not timers_safe:
        raise ValueError("timer cleanup must be confirmed before release")
    if (old_harness, old_session) == (new_harness, new_session):
        raise ValueError("replacement identity must differ from outgoing identity")
    root, gitdir = _root_gitdir(root, gitdir)
    old_id = _identity(root, old_harness, old_session)
    new_id = _identity(root, new_harness, new_session)

    with _locked(root, gitdir, create=False) as (meta, registry):
        if meta is None:
            raise ValueError("durable enrollment ID is missing from this worktree")
        record = _record(registry, enrollment_id)
        if record.get("retirement") is not None:
            raise ValueError("retired enrollment cannot be released or assigned a successor")
        outgoing = _find(record, old_harness, old_session)
        if outgoing is None:
            raise ValueError("outgoing identity is not bound to this enrollment")
        abandoned = next((event for event in reversed(record["events"])
                          if event.get("action") == "release_abandoned" and event.get("identity") == old_id
                          and event.get("evidence") == evidence), None)
        if abandoned and (mode != "abandon" or abandoned.get("next_identity") != new_id
                          or abandoned.get("returning", False) != returning):
            raise ValueError("release evidence was already abandoned; use a fresh operation")
        prior = next((event for event in reversed(record["events"])
                      if event.get("action") == "released" and event.get("identity") == old_id), None)
        if prior and outgoing["state"] != "active":
            if mode == "abandon":
                raise ValueError("release already recorded; recover the original operation")
            if (prior.get("next_identity") != new_id or prior.get("evidence") != evidence
                    or prior.get("returning", False) != returning):
                raise ValueError("conflicting duplicate release is rejected")
            _check_marker(meta, root, enrollment_id, outgoing, record)
            if mode == "preview":
                return False
            return _public(root, gitdir, enrollment_id, record, outgoing)
        if any(event.get("action") == "released" and event.get("identity") == old_id
               and event.get("evidence") == evidence for event in record["events"]):
            raise ValueError("new release requires fresh evidence")
        if record["active_identity"] != old_id or outgoing["state"] != "active":
            raise ValueError("only the exact active owner may release this enrollment")
        destination = _find(record, new_harness, new_session)
        if mode == "abandon":
            old_marker = _read_marker(meta, old_harness, old_session)
            new_marker = _read_marker(meta, new_harness, new_session)
            if ((old_marker is not None and old_marker["state"] == "released")
                    or (new_marker is not None and new_marker["state"] == "pending"
                        and (new_marker.get("enrollment_id") == enrollment_id
                             or new_marker.get("predecessor") == old_id))):
                raise ValueError("release markers already exist; recover the original operation")
            if new_marker is not None and (new_marker.get("root") != str(root)
                                           or new_marker.get("enrollment_id") not in registry["enrollments"]):
                raise ValueError("cannot verify successor marker; preserve the original operation")
            if new_marker is not None and new_marker["enrollment_id"] == enrollment_id:
                if destination is None or destination["state"] != "retired":
                    raise ValueError("cannot verify successor marker; preserve the original operation")
                _check_marker(meta, root, enrollment_id, destination, record)
            _check_marker(meta, root, enrollment_id, outgoing, record)
            if _file_status(root, outgoing) != "valid":
                raise ValueError("outgoing standing context is not valid; preserve the original operation")
            if not abandoned:
                _append_event(record, "release_abandoned", identity=old_id, next_identity=new_id,
                              evidence=evidence, returning=returning)
                _check_registry_size(registry)
                _write_registry(meta, registry)
            return {"state": "abandoned", "enrollment_id": enrollment_id,
                    "identity": old_id, "next_identity": new_id, "evidence": evidence}

        if returning:
            if (destination is None or destination["state"] != "retired"
                    or outgoing.get("predecessor") != new_id or destination.get("successor") != old_id):
                raise ValueError("return requires the exact retired predecessor of this enrollment")
        else:
            if (new_harness, new_session) in _all_keys(registry):
                raise ValueError("successor identity is already bound or reserved")
            _check_collision(registry, new_harness, new_session)
        if len(record["events"]) >= MAX_EVENTS:
            raise ValueError("handoff history is full")

        old_marker = _read_marker(meta, old_harness, old_session)
        if (old_marker is None or old_marker.get("root") != str(root)
                or old_marker.get("enrollment_id") != enrollment_id
                or old_marker.get("state") not in ("active", "released")
                or old_marker.get("role") != outgoing["role"]
                or old_marker.get("source_sha256") != outgoing["source_sha256"]):
            raise ValueError("outgoing required-binding marker is missing or inconsistent")
        if old_marker.get("state") == "released" and (
                old_marker.get("successor") != new_id or old_marker.get("release_evidence") != evidence):
            raise ValueError("interrupted release marker conflicts with this request")
        if old_marker.get("state") == "released" and old_marker.get("timers_safe") is not True:
            raise ValueError("interrupted release marker lacks safe timer evidence")
        new_marker = _read_marker(meta, new_harness, new_session)
        if returning and new_marker is None:
            raise ValueError("return predecessor has no required-binding marker")
        if returning and new_marker.get("state") == "retired":
            _check_marker(meta, root, enrollment_id, destination, record)
        elif new_marker is not None and (
                new_marker.get("root") != str(root)
                or new_marker.get("enrollment_id") != enrollment_id
                or new_marker.get("state") != "pending"
                or new_marker.get("predecessor") != old_id
                or new_marker.get("role") != outgoing["role"]
                or new_marker.get("release_evidence") != evidence):
            raise ValueError("successor already has a conflicting required-binding marker")

        if mode == "preview":
            # A matching released marker already attests to timer cleanup.
            return old_marker["state"] == "active"
        outgoing.update(state="released", successor=new_id, updated_at=_now())
        record.update(active_identity=None, pending_successor=new_id)
        _append_event(record, "released", identity=old_id, next_identity=new_id,
                      evidence=evidence, timers_safe=True, returning=returning)
        _check_registry_size(registry)
        _write_marker(meta, enrollment_id, new_id, "pending", outgoing["role"],
                      predecessor=old_id, release_evidence=evidence, timers_safe=True)
        _write_marker(meta, enrollment_id, old_id, "released", outgoing["role"],
                      outgoing["source_sha256"], predecessor=outgoing.get("predecessor"),
                      successor=new_id, release_evidence=evidence, timers_safe=True)
        _write_registry(meta, registry)
        return _public(root, gitdir, enrollment_id, record, outgoing)


def adopt(root, gitdir, enrollment_id, harness, session_id, source_file, role, evidence, validator):
    """Adopt a released enrollment under its explicitly named successor session."""
    enrollment_id = _enrollment_id(enrollment_id)
    harness, session_id, role = _harness(harness), _normalize_session(session_id, strict=True), _role(role)
    evidence = _evidence(evidence)
    root, gitdir = _root_gitdir(root, gitdir)
    source_file, text, data = _source(source_file)
    expected = _session_path(root, harness, session_id)
    _validate(text, expected, role, validator)
    identity = _identity(root, harness, session_id)

    with _locked(root, gitdir, create=False) as (meta, registry):
        if meta is None:
            raise ValueError("durable enrollment ID is missing from this worktree")
        record = _record(registry, enrollment_id)
        if record.get("retirement") is not None:
            raise ValueError("retired enrollment cannot be adopted")
        existing = _find(record, harness, session_id)
        if existing and record["active_identity"] == identity and existing["state"] == "active":
            prior = next((event for event in reversed(record["events"])
                          if event.get("action") == "adopted" and event.get("identity") == identity), None)
            if (prior and prior.get("source_sha256") == _digest(data)
                    and prior.get("source_file") == str(source_file)
                    and prior.get("role") == role and prior.get("evidence") == evidence):
                marker = _check_marker(meta, root, enrollment_id, existing, record)
                if marker.get("retirement_receipt") is not None:
                    raise ValueError("retired enrollment cannot be adopted")
                return _public(root, gitdir, enrollment_id, record, existing)
            raise ValueError("successor is already active; conflicting adoption is rejected")
        if record["active_identity"] is not None or record["pending_successor"] != identity:
            raise ValueError("adoption must match the exact pending successor")
        release_event = record["events"][-1] if record["events"] else {}
        if (release_event.get("action") != "released" or release_event.get("next_identity") != identity
                or release_event.get("timers_safe") is not True):
            raise ValueError("explicit safe release evidence is missing")
        returning = release_event.get("returning") is True
        previous = release_event.get("identity") or {}
        outgoing = _find(record, previous.get("harness"), previous.get("session_id"))
        if not outgoing or outgoing["state"] != "released" or outgoing["role"] != role:
            raise ValueError("adoption must preserve the outgoing assigned role")
        if returning:
            if (existing is None or existing["state"] != "retired"
                    or outgoing.get("predecessor") != identity or existing.get("successor") != outgoing["identity"]):
                raise ValueError("return requires the exact retired predecessor of this enrollment")
        elif existing or any(_key(binding["identity"]) == (harness, session_id)
                             for candidate in registry["enrollments"].values()
                             for binding in candidate["bindings"]):
            raise ValueError("released or retired native identity cannot be adopted again")
        if ((not returning and len(record["bindings"]) >= MAX_BINDINGS)
                or len(record["events"]) >= MAX_EVENTS):
            raise ValueError("handoff history is full")

        old_marker = _read_marker(meta, outgoing["identity"]["harness"], outgoing["identity"]["session_id"])
        if (old_marker is None or old_marker.get("enrollment_id") != enrollment_id
                or old_marker.get("root") != str(root)
                or old_marker.get("role") != outgoing["role"]
                or old_marker.get("source_sha256") != outgoing["source_sha256"]):
            raise ValueError("outgoing required-binding marker is missing or inconsistent")
        if old_marker.get("state") == "released":
            if (old_marker.get("successor") != identity
                    or old_marker.get("release_evidence") != release_event.get("evidence")):
                raise ValueError("outgoing marker conflicts with recorded release")
        elif old_marker.get("state") == "retired":
            if old_marker.get("successor") != identity or old_marker.get("adoption_evidence") != evidence:
                raise ValueError("interrupted adoption marker conflicts with this request")
        else:
            raise ValueError("outgoing marker is not released")

        next_marker = _read_marker(meta, harness, session_id)
        if (next_marker is None or next_marker.get("enrollment_id") != enrollment_id
                or next_marker.get("root") != str(root)
                or next_marker.get("role") != role
                or next_marker.get("predecessor") != outgoing["identity"]):
            raise ValueError("successor required-binding marker is missing or inconsistent")
        if next_marker.get("state") == "pending":
            if next_marker.get("release_evidence") != release_event.get("evidence"):
                raise ValueError("pending marker conflicts with recorded release")
        elif (next_marker.get("state") != "active"
              or next_marker.get("source_sha256") != _digest(data)
              or next_marker.get("adoption_evidence") != evidence
              or next_marker.get("release_evidence") != release_event.get("evidence")):
            raise ValueError("interrupted adoption marker conflicts with this request")

        old_file = _read_session(root, harness, session_id)
        if old_file is not None and old_file != data:
            if not returning or _digest(old_file) != existing["source_sha256"]:
                raise ValueError("prepared successor file differs from reviewed source")
        now = _now()
        binding = {"identity": identity, "role": role, "state": "active",
                   "source_file": str(source_file), "source_sha256": _digest(data),
                   "source_bytes": len(data), "created_at": now, "updated_at": now,
                   "predecessor": outgoing["identity"], "successor": None}
        outgoing.update(state="retired", successor=identity, updated_at=now)
        if returning:
            binding["created_at"] = existing["created_at"]
            record["bindings"][record["bindings"].index(existing)] = binding
        else:
            record["bindings"].append(binding)
        record.update(active_identity=identity, pending_successor=None)
        _append_event(record, "adopted", identity=identity, predecessor=outgoing["identity"],
                      role=role, evidence=evidence, source_sha256=binding["source_sha256"],
                      source_file=str(source_file), returning=returning)
        _check_registry_size(registry)
        _write_marker(meta, enrollment_id, identity, "active", role, binding["source_sha256"],
                      predecessor=outgoing["identity"], release_evidence=release_event["evidence"],
                      adoption_evidence=evidence, timers_safe=True)
        _write_marker(meta, enrollment_id, outgoing["identity"], "retired", outgoing["role"],
                      outgoing["source_sha256"], predecessor=outgoing.get("predecessor"),
                      successor=identity, release_evidence=release_event["evidence"],
                      adoption_evidence=evidence, timers_safe=True)
        if old_file != data:
            _write_session(root, harness, session_id, data)
        _write_registry(meta, registry)
        return _public(root, gitdir, enrollment_id, record, binding)


def _retirement_request(value):
    if not isinstance(value, RetirementRequest):
        raise ValueError("retirement request is invalid")
    enrollment_id = _enrollment_id(value.enrollment_id)
    target_harness = _harness(value.target_harness)
    target_session = _normalize_session(value.target_session_id, strict=True)
    operator_root, operator_gitdir = _root_gitdir(value.operator_root, value.operator_gitdir)
    operator_harness = _harness(value.operator_harness)
    operator_session = _normalize_session(value.operator_session_id, strict=True)
    operator_surface = _cmux_uuid(value.operator_surface, "operator surface")
    operator_workspace = _cmux_uuid(value.operator_workspace, "operator workspace")
    if value.mode not in RETIREMENT_MODES:
        raise ValueError("retirement mode must be ordinary or coordinator-override")
    if type(value.override_confirmed) is not bool:
        raise ValueError("retirement override confirmation must be an explicit boolean")
    if value.mode == "coordinator-override" and not value.override_confirmed:
        raise ValueError("coordinator-override requires explicit --confirm-override")
    if value.mode == "ordinary" and value.override_confirmed:
        raise ValueError("--confirm-override applies only to coordinator-override mode")
    if (target_harness, target_session) == (operator_harness, operator_session):
        raise ValueError("the retirement target and coordinator identity must differ")
    return RetirementRequest(enrollment_id, target_harness, target_session,
                             str(operator_root), str(operator_gitdir), operator_harness,
                             operator_session, operator_surface, operator_workspace, value.mode,
                             _evidence(value.authorization_ref), value.override_confirmed)


def _retirement_request_dict(request):
    return {"enrollment_id": request.enrollment_id,
            "target_harness": request.target_harness,
            "target_session_id": request.target_session_id,
            "operator_root": request.operator_root,
            "operator_gitdir": request.operator_gitdir,
            "operator_harness": request.operator_harness,
            "operator_session_id": request.operator_session_id,
            "operator_surface": request.operator_surface,
            "operator_workspace": request.operator_workspace,
            "mode": request.mode,
            "authorization_ref": request.authorization_ref,
            "override_confirmed": request.override_confirmed}


def _retirement_plan_digest(plan):
    payload = dict(plan)
    payload.pop("plan_sha256", None)
    return _digest(_canonical_json(payload).encode("utf-8"))


def _request_matches_plan(request, plan):
    if not isinstance(plan, dict):
        return False
    target = plan.get("target", {})
    operator = plan.get("operator", {})
    authorization = plan.get("authorization", {})
    if not all(isinstance(value, dict) for value in (target, operator, authorization)):
        return False
    return (plan.get("protocol") == RETIREMENT_PROTOCOL
            and target.get("enrollment_id") == request.enrollment_id
            and target.get("harness") == request.target_harness
            and target.get("session_id") == request.target_session_id
            and operator.get("root") == request.operator_root
            and operator.get("gitdir") == request.operator_gitdir
            and operator.get("harness") == request.operator_harness
            and operator.get("session_id") == request.operator_session_id
            and operator.get("surface") == request.operator_surface
            and operator.get("workspace") == request.operator_workspace
            and operator.get("role") == "fleet-coordinator"
            and plan.get("mode") == request.mode
            and authorization.get("reference") == request.authorization_ref
            and authorization.get("override_confirmed") is request.override_confirmed)


def _receipt_matches_request(receipt, request):
    if not isinstance(receipt, dict):
        return False
    target = receipt.get("target")
    operator = receipt.get("operator")
    authorization = receipt.get("authorization")
    if not all(isinstance(value, dict) for value in (target, operator, authorization)):
        return False
    return (receipt.get("protocol") == RETIREMENT_PROTOCOL
            and target.get("enrollment_id") == request.enrollment_id
            and target.get("harness") == request.target_harness
            and target.get("session_id") == request.target_session_id
            and operator.get("root") == request.operator_root
            and operator.get("gitdir") == request.operator_gitdir
            and operator.get("harness") == request.operator_harness
            and operator.get("session_id") == request.operator_session_id
            and operator.get("surface") == request.operator_surface
            and operator.get("workspace") == request.operator_workspace
            and receipt.get("mode") == request.mode
            and authorization.get("reference") == request.authorization_ref
            and authorization.get("override_confirmed") is request.override_confirmed)


def _retirement_operator(request):
    root, gitdir = Path(request.operator_root), Path(request.operator_gitdir)
    meta, _registry_data, registry = _read_retirement_snapshot(root, gitdir)
    record, binding = _find_record(registry, request.operator_harness, request.operator_session_id)
    identity = _identity(root, request.operator_harness, request.operator_session_id)
    if (record is None or binding is None or record.get("retirement") is not None
            or record.get("active_identity") != identity or binding.get("state") != "active"
            or binding.get("role") != "fleet-coordinator"):
        raise ValueError("retirement requires the exact active Fleet Coordinator binding")
    marker = _check_marker(meta, root, record["enrollment_id"], binding, record)
    if marker.get("retirement_receipt") is not None:
        raise ValueError("retirement requires the exact active Fleet Coordinator binding")
    operator = _public(root, gitdir, record["enrollment_id"], record, binding, marker)
    if operator.file_status != "valid":
        raise ValueError("the active Fleet Coordinator context is not intact")
    return {"root": str(root), "gitdir": str(gitdir), "harness": operator.harness,
            "session_id": operator.session_id, "enrollment_id": operator.enrollment_id,
            "role": operator.role,
            "surface": request.operator_surface, "workspace": request.operator_workspace}


def _read_retirement_snapshot(root, gitdir):
    meta = _meta_path(gitdir)
    _check_path(meta)
    registry_data = _read_file(meta / "registry.json", REGISTRY_LIMIT)
    try:
        registry = json.loads(registry_data.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as error:
        raise ValueError("session enrollment registry is corrupt") from error
    _validate_registry(registry, root, gitdir)
    return meta, registry_data, registry


def _already_retired_plan(receipt, request, operator):
    if not _receipt_matches_request(receipt, request) or receipt.get("operator") != operator:
        raise ValueError("conflicting retirement already exists for this enrollment")
    plan = {"protocol": RETIREMENT_PROTOCOL, "state": "already_retired",
            "target": _copy(receipt["target"]), "operator": _copy(receipt["operator"]),
            "mode": receipt["mode"], "authorization": _copy(receipt["authorization"]),
            "decision": {"allowed": True, "blockers": []},
            "plan_sha256": receipt["plan_sha256"], "retirement_receipt": _copy(receipt)}
    return plan


def _marker_bytes(marker):
    data = (json.dumps(marker, sort_keys=True) + "\n").encode("utf-8")
    if len(data) > 16 * 1024:
        raise ValueError("retirement target marker exceeds its bounded read size")
    return data


def _retirement_proof_state(root, gitdir, request, proofs):
    if not isinstance(proofs, dict):
        raise ValueError("retirement proof reader did not return structured evidence")
    native = proofs.get("native_terminal")
    timers = proofs.get("checkpoint_timers")
    if not isinstance(native, dict) or not isinstance(timers, dict):
        raise ValueError("retirement proof reader omitted native or checkpoint timer evidence")
    native_status = native.get("status")
    native_session = _normalize_session(native.get("session_id"), strict=False)
    if native_status == "identity_mismatch":
        raise ValueError("native evidence identity mismatch vetoes retirement")
    if native_status == "conflict":
        raise ValueError("conflicting native session observations veto retirement")
    if (native.get("harness") == request.target_harness
            and native_session == request.target_session_id
            and (native.get("root") is not None or native.get("gitdir") is not None)
            and (native.get("root") != str(root) or native.get("gitdir") != str(gitdir))):
        raise ValueError("native evidence worktree identity mismatch vetoes retirement")
    native_ready = (native_status == "ended"
                    and native.get("harness") == request.target_harness
                    and native_session == request.target_session_id
                    and native.get("root") == str(root)
                    and native.get("gitdir") == str(gitdir)
                    and native.get("complete") is True
                    and native.get("freshness") == "current"
                    and native.get("local") is True
                    and native.get("matches") == 1)
    timer_ready = (request.target_harness == "codex"
                   and timers.get("status") == "no-producer"
                   and timers.get("producer") == "none"
                   and timers.get("complete") is True)
    blockers = []
    if not native_ready:
        blockers.append("positive exact current native terminal evidence is unavailable")
    if not timer_ready:
        blockers.append("complete checkpoint timer evidence is unavailable")
    allowed = request.mode == "coordinator-override" or not blockers
    return {"native_ready": native_ready, "timer_ready": timer_ready,
            "blockers": blockers, "allowed": allowed}


def _pending_successor_marker(meta, root, enrollment_id, target_identity):
    directory = meta / "bindings"
    if not _lexists(directory):
        return None
    _check_path(directory)
    if not directory.is_dir():
        raise ValueError("required-binding marker store is not a directory")
    maximum = MAX_ENROLLMENTS * (MAX_BINDINGS + 1)
    names = sorted(name for name in os.listdir(directory) if name.endswith(".json"))
    if len(names) > maximum:
        raise ValueError("required-binding marker store exceeds the retirement scan bound")
    total = 0
    for name in names:
        path = directory / name
        data = _read_file(path, 16 * 1024)
        total += len(data)
        if total > RETIREMENT_MARKER_SCAN_LIMIT:
            raise ValueError("required-binding marker store exceeds the retirement read bound")
        try:
            marker = json.loads(data.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError) as error:
            raise ValueError("required-binding marker is corrupt during retirement transition check") from error
        if not isinstance(marker, dict):
            raise ValueError("required-binding marker is invalid during retirement transition check")
        try:
            harness = _harness(marker.get("harness"))
            session_id = _normalize_session(marker.get("session_id"), strict=True)
        except ValueError as error:
            raise ValueError("required-binding marker identity is invalid during retirement transition check") from error
        if (marker.get("harness") != harness or marker.get("session_id") != session_id
                or marker.get("state") not in ("active", "pending", "released", "retired")
                or _marker_path(meta, harness, session_id).name != name):
            raise ValueError("required-binding marker is inconsistent during retirement transition check")
        if marker.get("state") == "pending" and marker.get("predecessor") == target_identity:
            if marker.get("root") != str(root) or marker.get("enrollment_id") != enrollment_id:
                raise ValueError("pending successor marker conflicts with the exact retirement target")
            return marker
    return None


def _retirement_target(root, request, registry, meta):
    record = registry["enrollments"].get(request.enrollment_id)
    if record is None:
        raise ValueError("durable enrollment ID is missing from this worktree")
    binding = _find(record, request.target_harness, request.target_session_id)
    if binding is None:
        raise ValueError("retirement target identity is not bound to this exact enrollment")
    marker = _check_marker(meta, root, request.enrollment_id, binding, record)
    receipt = marker.get("retirement_receipt") or record.get("retirement")
    if receipt is not None:
        return record, binding, marker, receipt
    target_identity = _identity(root, request.target_harness, request.target_session_id)
    if (record.get("active_identity") != target_identity or binding.get("state") != "active"
            or record.get("pending_successor") is not None):
        raise ValueError("conflicting enrollment transition vetoes retirement")
    if _pending_successor_marker(meta, root, request.enrollment_id, target_identity) is not None:
        raise ValueError("pending successor marker conflicts with retirement")
    return record, binding, marker, None


def _build_retirement_plan(root, gitdir, request, proofs, registry, meta, operator):
    record, binding, marker, receipt = _retirement_target(root, request, registry, meta)
    if receipt is not None:
        return _already_retired_plan(receipt, request, operator)
    proof_state = _retirement_proof_state(root, gitdir, request, proofs)
    timers = proofs["checkpoint_timers"]
    marker_data = _read_file(_marker_path(meta, request.target_harness, request.target_session_id), 16 * 1024)
    preimages = {"target_record_sha256": _digest(_canonical_json(record).encode("utf-8")),
                 "target_marker_sha256": _digest(marker_data),
                 "checkpoint_state_sha256": timers.get("checkpoint_state_sha256")}
    authorization = {"reference": request.authorization_ref,
                     "override_confirmed": request.override_confirmed,
                     "authenticated_by_tool": False,
                     "notice": "The reference records existing scoped authorization; Pattern Buffer does not authenticate it."}
    plan = {"protocol": RETIREMENT_PROTOCOL,
            "target": {"root": str(root), "gitdir": str(gitdir),
                       "enrollment_id": request.enrollment_id,
                       "harness": request.target_harness, "session_id": request.target_session_id,
                       "role": binding["role"]},
            "operator": operator, "mode": request.mode, "authorization": authorization,
            "proofs": {"native_terminal": _copy(proofs["native_terminal"]),
                       "checkpoint_timers": _copy(timers)},
            "preimages": preimages,
            "decision": {"allowed": proof_state["allowed"], "blockers": proof_state["blockers"]},
            "effects": {"target": "retired", "successor_created": False,
                        "history_preserved": True, "checkpoint_changed": False,
                        "registry_changed": False, "unrelated_enrollments_changed": False}}
    plan["plan_sha256"] = _retirement_plan_digest(plan)
    return plan


def _retirement_receipt(plan, retired_at):
    retirement_id = str(uuid.uuid5(uuid.NAMESPACE_URL,
                                   RETIREMENT_PROTOCOL + ":" + plan["plan_sha256"]))
    return {"protocol": RETIREMENT_PROTOCOL, "retirement_id": retirement_id,
            "retired_at": retired_at, "plan_sha256": plan["plan_sha256"],
            "target": _copy(plan["target"]), "operator": _copy(plan["operator"]),
            "mode": plan["mode"], "authorization": _copy(plan["authorization"]),
            "findings": _copy(plan["proofs"]), "preimages": _copy(plan["preimages"]),
            "notice": "The receipt records observed findings and the supplied authorization reference; the reference is not authenticated by Pattern Buffer."}


def retirement_plan(root, gitdir, request, *, proof_reader):
    """Build a read-only exact-target plan without creating a registry lock."""
    request = _retirement_request(request)
    root, gitdir = _root_gitdir(root, gitdir)
    meta, _registry_data, registry = _read_retirement_snapshot(root, gitdir)
    operator = _retirement_operator(request)
    record, _binding, _marker, receipt = _retirement_target(root, request, registry, meta)
    if receipt is not None:
        return _already_retired_plan(receipt, request, operator)
    proofs = proof_reader()
    return _build_retirement_plan(root, gitdir, request, proofs, registry, meta, operator)


def apply_retirement(root, gitdir, request, plan_sha256, *, proof_reader):
    """Apply a reviewed retirement with one atomic target-marker replacement."""
    request = _retirement_request(request)
    if not isinstance(plan_sha256, str) or not _DIGEST.fullmatch(plan_sha256):
        raise ValueError("retirement apply requires the exact reviewed plan SHA-256")
    root, gitdir = _root_gitdir(root, gitdir)
    with _locked(root, gitdir, create=False) as (meta, registry):
        if meta is None:
            raise ValueError("durable enrollment ID is missing from this worktree")
        operator = _retirement_operator(request)
        _record, _binding, _marker, receipt = _retirement_target(root, request, registry, meta)
        if receipt is not None:
            if (not _receipt_matches_request(receipt, request) or receipt.get("operator") != operator
                    or receipt.get("plan_sha256") != plan_sha256):
                raise ValueError("conflicting retirement already exists for this enrollment")
            return _copy(receipt)

        proofs = proof_reader()
        plan = _build_retirement_plan(root, gitdir, request, proofs, registry, meta, operator)
        if plan.get("plan_sha256") != plan_sha256:
            raise ValueError("retirement target preimage or evidence changed; inspect a fresh plan")
        if not plan["decision"]["allowed"]:
            raise ValueError("ordinary retirement requires positive exact native terminal and complete checkpoint timer evidence")
        if _retirement_operator(request) != plan["operator"]:
            raise ValueError("Fleet Coordinator enrollment changed after planning; inspect a fresh plan")

        registry_data = _read_file(meta / "registry.json", REGISTRY_LIMIT)
        try:
            current_registry = json.loads(registry_data.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError) as error:
            raise ValueError("session enrollment registry is corrupt during retirement apply") from error
        _validate_registry(current_registry, root, gitdir)
        current_record = current_registry["enrollments"].get(request.enrollment_id)
        if (not isinstance(current_record, dict)
                or _digest(_canonical_json(current_record).encode("utf-8"))
                != plan["preimages"]["target_record_sha256"]):
            raise ValueError("retirement target enrollment changed after proof refresh")
        target_identity = _identity(root, request.target_harness, request.target_session_id)
        _record_now, _binding_now, marker, current_receipt = _retirement_target(
            root, request, current_registry, meta)
        if current_receipt is not None:
            raise ValueError("retirement target changed after proof refresh; inspect the current receipt")
        marker_path = _marker_path(meta, request.target_harness, request.target_session_id)
        marker_data = _read_file(marker_path, 16 * 1024)
        if _digest(marker_data) != plan["preimages"]["target_marker_sha256"]:
            raise ValueError("retirement target marker changed after proof refresh")
        if _pending_successor_marker(meta, root, request.enrollment_id, target_identity) is not None:
            raise ValueError("pending successor marker conflicts with retirement")
        refreshed_proofs = proof_reader()
        if refreshed_proofs != plan["proofs"]:
            raise ValueError("retirement evidence changed before marker publication; inspect a fresh plan")
        if _retirement_proof_state(root, gitdir, request, refreshed_proofs)["allowed"] is not True:
            raise ValueError("ordinary retirement requires positive exact native terminal and complete checkpoint timer evidence")
        if _retirement_operator(request) != plan["operator"]:
            raise ValueError("Fleet Coordinator enrollment changed before marker publication")

        receipt = _retirement_receipt(plan, _now())
        marker.update(state="retired", retirement_id=receipt["retirement_id"],
                      retirement_plan_sha256=plan["plan_sha256"], retirement_receipt=receipt)
        _atomic_write(marker_path, _marker_bytes(marker))
        written = _read_marker(meta, request.target_harness, request.target_session_id)
        if written != marker:
            raise ValueError("atomic retirement marker did not retain its exact receipt")
        return _copy(receipt)


def _retirement_cmux_json(ci, executable, arguments, label):
    helper = ci.checkpoints()
    code, output, timed_out, oversized = helper._bounded_attention_process(
        [executable, *arguments], b"", output_limit=256 * 1024)
    if code or timed_out or oversized:
        raise ValueError(f"CMUX {label} failed or exceeded its bounded read")
    try:
        payload = json.loads(output.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as error:
        raise ValueError(f"CMUX {label} returned invalid JSON") from error
    if not isinstance(payload, dict):
        raise ValueError(f"CMUX {label} returned an incomplete response")
    return payload


def _retirement_cmux_uuid(value):
    try:
        return str(uuid.UUID(value))
    except (TypeError, ValueError, AttributeError):
        return None


def _retirement_projections(item):
    projections = item.get("projections")
    if not isinstance(projections, list) or not projections:
        return None
    result = []
    for projection in projections:
        if not isinstance(projection, dict):
            return None
        surface = _retirement_cmux_uuid(projection.get("panel_id"))
        workspace = _retirement_cmux_uuid(projection.get("workspace_id"))
        if surface is None or workspace is None:
            return None
        result.append((surface, workspace))
    return result


def _retirement_current(ci, executable, *, require_complete=True):
    payload = _retirement_cmux_json(ci, executable, ["current", "--json", "--limit", "200"], "current")
    if not isinstance(payload.get("items"), list):
        raise ValueError("CMUX current is incomplete")
    complete = (payload.get("truncated") is False
                and isinstance(payload.get("owner_availability"), dict)
                and payload["owner_availability"].get("agent_sessions") == "available")
    if require_complete and not complete:
        raise ValueError("CMUX current is incomplete or owner-session availability is unknown")
    return payload


def _retirement_native_caller(ci, harness, session, target_root, target_gitdir, operator_worktree):
    session = _normalize_session(session, strict=True)
    ci.require_own_session(harness, session)
    executable = shutil.which("cmux")
    if not executable:
        raise ValueError("CMUX is unavailable; retirement requires a verified native caller")
    identify = _retirement_cmux_json(
        ci, executable, ["--json", "--id-format", "uuids", "identify"], "identify")
    caller = identify.get("caller")
    if not isinstance(caller, dict) or caller.get("surface_type") != "terminal":
        raise ValueError("CMUX caller is not a terminal surface")
    surface = _retirement_cmux_uuid(caller.get("surface_id"))
    workspace = _retirement_cmux_uuid(caller.get("workspace_id"))
    if surface is None or workspace is None:
        raise ValueError("CMUX caller surface or workspace identity is invalid")

    payload = _retirement_current(ci, executable)
    matches = []
    mismatched = []
    malformed = False
    for item in payload["items"]:
        if not isinstance(item, dict) or not isinstance(item.get("agents"), list):
            malformed = True
            continue
        for agent in item["agents"]:
            if not isinstance(agent, dict):
                malformed = True
                continue
            if _normalize_session(agent.get("session_id"), strict=False) != session:
                continue
            if agent.get("kind") != harness:
                mismatched.append(agent.get("kind"))
            else:
                matches.append((item, agent))
    if mismatched:
        raise ValueError("CMUX caller identity mismatch: exact session appears under another harness")
    if len(matches) > 1:
        raise ValueError("CMUX caller identity conflict: exact session appears more than once")
    if malformed or not matches:
        raise ValueError("CMUX current does not contain one complete exact caller session")
    item, agent = matches[0]
    projections = _retirement_projections(item)
    if (not isinstance(item.get("freshness"), dict)
            or item["freshness"].get("state") != "current"
            or not isinstance(item.get("placement"), dict)
            or item["placement"].get("kind") != "local"
            or agent.get("state") not in ("working", "idle", "needs_input")
            or projections is None
            or projections.count((surface, workspace)) != 1):
        raise ValueError("CMUX caller is stale, nonlocal, inactive, or outside its identified surface")
    native_cwd = item.get("cwd")
    if not isinstance(native_cwd, str) or not Path(native_cwd).is_absolute():
        raise ValueError("CMUX caller worktree is unavailable")
    native_root, native_gitdir = ci.retirement_checkout(native_cwd)
    process_root, process_gitdir = ci.retirement_checkout(Path.cwd())
    if (native_root, native_gitdir) != (process_root, process_gitdir):
        raise ValueError("CMUX caller worktree does not match the command process worktree")
    if operator_worktree is not None:
        explicit_root, explicit_gitdir = ci.retirement_checkout(operator_worktree)
        if (explicit_root, explicit_gitdir) != (native_root, native_gitdir):
            raise ValueError("--operator-worktree does not match the authenticated CMUX caller worktree")
    elif (native_root, native_gitdir) != (target_root, target_gitdir):
        raise ValueError("cross-worktree retirement requires an explicit --operator-worktree")
    return {"root": str(native_root), "gitdir": str(native_gitdir),
            "harness": harness, "session_id": session,
            "surface": surface, "workspace": workspace}


def _retirement_native_terminal(ci, root, gitdir, harness, session):
    unavailable = {"status": "unavailable", "harness": harness, "session_id": session,
                   "complete": False, "freshness": "unknown", "local": False, "matches": 0,
                   "target_root": str(root), "target_gitdir": str(gitdir)}
    executable = shutil.which("cmux")
    if not executable:
        return {**unavailable, "reason": "cmux is unavailable"}
    try:
        payload = _retirement_current(ci, executable, require_complete=False)
    except (OSError, TypeError, ValueError, subprocess.SubprocessError) as error:
        return {**unavailable, "reason": str(error)}
    matches = []
    mismatched = []
    malformed = False
    for item in payload["items"]:
        if not isinstance(item, dict) or not isinstance(item.get("agents"), list):
            malformed = True
            continue
        for agent in item["agents"]:
            if not isinstance(agent, dict):
                malformed = True
                continue
            if _normalize_session(agent.get("session_id"), strict=False) != session:
                continue
            if agent.get("kind") != harness:
                mismatched.append(agent.get("kind"))
            else:
                matches.append((item, agent))
    if mismatched:
        return {**unavailable, "status": "identity_mismatch", "reason": "CMUX reports the exact session under another harness",
                "observed_harnesses": sorted({str(kind) for kind in mismatched})}
    if len(matches) > 1:
        return {**unavailable, "status": "conflict", "reason": "CMUX reports the exact session more than once",
                "matches": len(matches)}
    if not matches:
        return {**unavailable, "reason": "exact native session is absent from current CMUX projection"}
    item, agent = matches[0]
    native_cwd = item.get("cwd")
    observed_root = observed_gitdir = None
    if isinstance(native_cwd, str) and Path(native_cwd).is_absolute():
        try:
            observed_root, observed_gitdir = ci.retirement_checkout(native_cwd)
        except (OSError, TypeError, ValueError, subprocess.SubprocessError):
            observed_root = observed_gitdir = None
        if (observed_root, observed_gitdir) != (None, None) and (observed_root, observed_gitdir) != (root, gitdir):
            return {**unavailable, "status": "identity_mismatch",
                    "reason": "exact CMUX terminal session belongs to another canonical worktree",
                    "root": str(observed_root), "gitdir": str(observed_gitdir),
                    "freshness": "current", "local": True, "matches": 1}
    complete = (payload.get("truncated") is False
                and isinstance(payload.get("owner_availability"), dict)
                and payload["owner_availability"].get("agent_sessions") == "available")
    if malformed or not complete:
        return {**unavailable, "reason": "cmux current was incomplete", "matches": 1}
    freshness = item.get("freshness")
    placement = item.get("placement")
    current = isinstance(freshness, dict) and freshness.get("state") == "current"
    local = isinstance(placement, dict) and placement.get("kind") == "local"
    state = agent.get("state")
    if not current or not local:
        return {**unavailable, "reason": "exact CMUX observation is stale or not local",
                "freshness": "current" if current else "stale-or-unknown", "local": local, "matches": 1}
    projections = _retirement_projections(item)
    if projections is None:
        return {**unavailable, "reason": "exact CMUX terminal projection is incomplete",
                "freshness": "current", "local": True, "matches": 1}
    if not isinstance(native_cwd, str) or not Path(native_cwd).is_absolute():
        return {**unavailable, "reason": "exact CMUX terminal worktree is unavailable",
                "freshness": "current", "local": True, "matches": 1}
    if observed_root is None or observed_gitdir is None:
        return {**unavailable, "reason": "exact CMUX terminal worktree could not be resolved",
                "freshness": "current", "local": True, "matches": 1}
    return {"status": "ended" if state == "ended" else "active",
            "harness": harness, "session_id": session, "complete": True,
            "freshness": "current", "local": True, "matches": 1,
            "root": str(observed_root), "gitdir": str(observed_gitdir),
            "surface_count": len(projections),
            "observed_state": state if isinstance(state, str) else "unknown"}


def _retirement_timer_metadata(state):
    timer = state.get("idle_timer") if isinstance(state, dict) else None
    if timer is None:
        return None
    if not isinstance(timer, dict):
        return {"status": "invalid-metadata"}
    allowed = ("status", "timer_id", "request_id", "pending_request_id", "reconciled_request_id")
    metadata = {}
    redacted = bool(set(timer).difference(allowed))
    for key in allowed:
        value = timer.get(key)
        if key not in timer:
            continue
        if value is None:
            redacted = True
            continue
        pattern = r"[A-Za-z0-9_-]{1,64}" if key == "status" else r"[A-Za-z0-9._:-]{1,128}"
        if isinstance(value, str) and re.fullmatch(pattern, value):
            metadata[key] = value
        else:
            redacted = True
    if redacted:
        metadata["redacted_extra_fields"] = True
    return metadata


def _retirement_checkpoint_timers(ci, root, gitdir, harness, session):
    helper = ci.checkpoints()
    state_path_ = helper._state_path(gitdir, harness, session)
    checkpoint_sha = None
    state = None
    path_state = "missing"
    try:
        if not state_path_.exists():
            if any(item.is_symlink() for item in (state_path_, *state_path_.parents)):
                raise ValueError("checkpoint metadata path contains a symlink")
        elif helper._check_path(state_path_, missing_ok=True):
            store = ci.auxiliary("sessions")
            data = store._read_file(state_path_, 64 * 1024)
            checkpoint_sha = hashlib.sha256(data).hexdigest()
            _, state = helper._load_state(ci, root, gitdir, harness, session)
            if store._read_file(state_path_, 64 * 1024) != data:
                raise ValueError("checkpoint metadata changed while retirement evidence was read")
            path_state = "valid"
    except ValueError as error:
        if str(error) == "checkpoint identity changed":
            raise ValueError("checkpoint identity mismatch vetoes retirement") from error
        path_state = "invalid"
    except (OSError, UnicodeError, json.JSONDecodeError):
        path_state = "invalid"
    metadata = _retirement_timer_metadata(state)
    if harness == "codex":
        if path_state == "invalid":
            status, complete, reason = "unavailable", False, "exact checkpoint timer metadata is unreadable"
        elif metadata:
            status, complete, reason = "unexpected-metadata", False, "Codex checkpoint contains idle timer metadata"
        else:
            status, complete, reason = "no-producer", True, "Pattern Buffer idle timers are produced only for Claude"
        return {"status": status, "producer": "none" if status == "no-producer" else "unknown",
                "complete": complete, "reason": reason,
                "checkpoint_state": path_state, "checkpoint_state_sha256": checkpoint_sha,
                "saved_timer": metadata}
    return {"status": "unavailable", "producer": "claude-temporal",
            "complete": False,
            "reason": "no supported complete Temporal metadata query is available for an ended owner",
            "checkpoint_state": path_state, "checkpoint_state_sha256": checkpoint_sha,
            "saved_timer": metadata}


def retirement_proofs(ci, root, gitdir, harness, session):
    return {"native_terminal": _retirement_native_terminal(ci, root, gitdir, harness, session),
            "checkpoint_timers": _retirement_checkpoint_timers(ci, root, gitdir, harness, session)}


def enrollment_retire(ci, root, gitdir, args):
    store = ci.auxiliary("sessions")
    caller = _retirement_native_caller(ci, args.operator_harness, args.operator_session,
                                       root, gitdir, args.operator_worktree)
    request = store.RetirementRequest(
        enrollment_id=args.enrollment_id, target_harness=args.harness,
        target_session_id=args.session, operator_root=caller["root"],
        operator_gitdir=caller["gitdir"], operator_harness=caller["harness"],
        operator_session_id=caller["session_id"], operator_surface=caller["surface"],
        operator_workspace=caller["workspace"], mode=args.mode,
        authorization_ref=args.authorization_ref,
        override_confirmed=args.confirm_override)
    request = store._retirement_request(request)

    def proof_reader():
        current_caller = _retirement_native_caller(
            ci, args.operator_harness, args.operator_session,
            root, gitdir, args.operator_worktree)
        if current_caller != caller:
            raise ValueError("authenticated Fleet Coordinator native identity changed after planning")
        return retirement_proofs(ci, root, gitdir, request.target_harness, request.target_session_id)

    plan = store.retirement_plan(root, gitdir, request, proof_reader=proof_reader)
    if not args.apply:
        if args.plan_sha256:
            raise ValueError("--plan-sha256 is used only with --apply")
        return {"state": "already-retired" if plan.get("state") == "already_retired" else "planned",
                "plan": plan, "receipt": plan.get("retirement_receipt")}
    if not args.plan_sha256:
        raise ValueError("--apply requires the exact reviewed --plan-sha256")
    receipt = store.apply_retirement(root, gitdir, request, args.plan_sha256,
                                     proof_reader=proof_reader)
    return {"state": "retired", "plan": plan, "receipt": receipt}
