#!/bin/sh
set -eu

app_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
fixture=$(mktemp -d "${TMPDIR:-/tmp}/pb-dashboard-ui.XXXXXX")
fixture=$(CDPATH= cd -- "$fixture" && pwd -P)
alpha="$fixture/alpha-worktree"
beta="$fixture/beta-worktree"
config="$fixture/dashboard-instance.json"
export XDG_STATE_HOME="$fixture/state"
export CMUX_AGENT_LAUNCH_KIND=codex
export CLAUDE_SESSION_ID=

cleanup() {
    rm -rf -- "$fixture"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

mkdir -p "$alpha" "$beta"
git -C "$alpha" init -q
git -C "$alpha" -c user.name="Dashboard Fixture" -c user.email="dashboard@example.invalid" commit --allow-empty -qm "Alpha dashboard fixture"
git -C "$beta" init -q
git -C "$beta" -c user.name="Dashboard Fixture" -c user.email="dashboard@example.invalid" commit --allow-empty -qm "Beta dashboard fixture"

export CODEX_THREAD_ID=fixture-alpha-session
python3 "$app_dir/pattern_buffer.py" --cwd "$alpha" init --default-role orchestrator
python3 "$app_dir/pattern_buffer.py" --cwd "$alpha" enrollment-initialize --harness codex --session "$CODEX_THREAD_ID"
python3 "$app_dir/pattern_buffer.py" --cwd "$alpha" checkpoint-init --harness codex --session "$CODEX_THREAD_ID" --compact-at 95
export CODEX_THREAD_ID=fixture-beta-session
python3 "$app_dir/pattern_buffer.py" --cwd "$beta" init --default-role orchestrator
python3 "$app_dir/pattern_buffer.py" --cwd "$beta" enrollment-initialize --harness codex --session "$CODEX_THREAD_ID"
python3 "$app_dir/pattern_buffer.py" --cwd "$beta" checkpoint-init --harness codex --session "$CODEX_THREAD_ID" --compact-at 95

python3 - "$app_dir" "$alpha" "$beta" "$config" <<'PY'
import json
import sys
from pathlib import Path

app_dir, alpha, beta, config = sys.argv[1:]
sys.path.insert(0, app_dir)
import pattern_buffer as ci
import pattern_buffer_dashboard as dashboard

worktrees = []
for worktree_id, label, value, names in (
    ("alpha", "Alpha operator fixture", alpha, ("Alpha Starter", "Alpha Notes")),
    ("beta", "Beta operator fixture", beta, ("Beta Starter",)),
):
    root, gitdir = ci.checkout(value)
    worktrees.append({"id": worktree_id, "label": label, "path": str(root)})
    for name in names:
        dashboard._template_copy_default(ci, root, gitdir, name)

Path(config).write_text(json.dumps({"schema_version": 1, "worktrees": worktrees}, indent=2) + "\n")
PY

printf '\nOpen the printed loopback URL in a browser. The two isolated worktrees have distinct sessions, labels, source paths and template sets. Press Ctrl-C here to stop and remove this fixture.\n'
python3 "$app_dir/pattern_buffer.py" dashboard --config "$config"
