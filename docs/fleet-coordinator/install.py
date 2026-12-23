#!/usr/bin/env python3
"""Install Fleet skills and print the coordinator setup values."""

import argparse
import os
from pathlib import Path
import shlex
import subprocess
import tempfile


SKILL_NAMES = (
    "fleet-handoff",
    "fleet-roadmap",
    "fleet-status",
    "fleet-load-snapshot",
    "fleet-memory-index",
    "fleet-vercel-queue",
)
SKILL_RESOURCES = {
    "fleet-vercel-queue": ("scripts/queue_plan.py", "scripts/apply.py"),
}
OWNER_MARKER = "  starfleet-owner: fleet-coordinator"


def needs_install(destination, contents):
    destination_dir = destination.parent
    if destination_dir.is_symlink() or destination.is_symlink():
        raise ValueError(f"Refusing symlink skill: {destination}")
    if destination.exists():
        if not destination.is_file():
            raise ValueError(f"Refusing non-file skill: {destination}")
        existing = destination.read_bytes()
        frontmatter = existing.partition(b"\n---\n")[0].splitlines()
        if OWNER_MARKER.encode() not in frontmatter or frontmatter[:1] != [b"---"]:
            raise ValueError(f"Refusing to replace an unowned skill: {destination}")
        return existing != contents
    if destination_dir.exists() and (not destination_dir.is_dir() or any(destination_dir.iterdir())):
        raise ValueError(f"Refusing an unowned skill directory: {destination_dir}")
    return True


def publish(destination, contents):
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".skill-", delete=False) as stream:
        staged = Path(stream.name)
        try:
            stream.write(contents)
            stream.close()
            staged.replace(destination)
        finally:
            staged.unlink(missing_ok=True)


def install(skills_dir):
    source = Path(__file__).resolve().parent / "skills"
    skills_dir = Path(skills_dir).expanduser()
    skills = [
        (skills_dir / name / "SKILL.md", (source / name / "SKILL.md").read_bytes())
        for name in SKILL_NAMES
    ]
    pending = [(path, contents) for path, contents in skills if needs_install(path, contents)]
    # Check the owned entrypoints above before touching their explicitly listed resources.
    for name, resources in SKILL_RESOURCES.items():
        for relative in resources:
            path = skills_dir / name / relative
            if path.parent.is_symlink() or path.is_symlink():
                raise ValueError(f"Refusing symlink skill resource: {path}")
            if path.exists() and not path.is_file():
                raise ValueError(f"Refusing non-file skill resource: {path}")
            contents = (source / name / relative).read_bytes()
            if not path.exists() or path.read_bytes() != contents:
                pending.append((path, contents))
    for path, contents in pending:
        publish(path, contents)
    return [path for path, _ in skills]


def maintained_source(installer_source):
    try:
        inventory = subprocess.run(
            ["git", "-C", str(installer_source), "worktree", "list", "--porcelain", "-z"],
            capture_output=True, text=True, check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        return installer_source
    first_worktree = inventory.split("\0", 1)[0]
    if first_worktree.startswith("worktree "):
        main = Path(first_worktree.removeprefix("worktree "))
        if (main / "apps/backlog/bin/backlog.mjs").is_file():
            return main
    return installer_source


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skills-dir", type=Path, required=True,
                        help="skill directory discovered by the coordinator's harness")
    parser.add_argument(
        "--source-checkout",
        type=Path,
        help=("maintained Starfleet checkout for the printed Backlog command "
              "and memory checker"),
    )
    parser.add_argument("--coordinator-worktree", type=Path,
                        help="approved worktree for the coordinator session")
    parser.add_argument("--backlog-config", type=Path,
                        default=os.environ.get("BACKLOG_CONFIG") or None,
                        help="approved Backlog configuration file (defaults to BACKLOG_CONFIG)")
    arguments = parser.parse_args()

    try:
        installer_source = Path(__file__).resolve().parents[2]
        source = (arguments.source_checkout.expanduser().resolve() if arguments.source_checkout
                  else maintained_source(installer_source))
        entrypoint = source / "apps/backlog/bin/backlog.mjs"
        checker = source / "docs/fleet-coordinator/check_memory_index.py"
        missing = [path for path in (entrypoint, checker) if not path.is_file()]
        if missing:
            missing_paths = ", ".join(str(path) for path in missing)
            raise ValueError(
                f"Selected Starfleet source checkout is incompatible: {source}. "
                f"Missing required files: {missing_paths}. "
                "Update the selected maintained checkout or pass --source-checkout "
                "with a compatible maintained checkout."
            )
        for path in install(arguments.skills_dir):
            print(path.absolute())
        backlog = ["node", str(entrypoint)]
        config = "<approved Backlog configuration file>"
        if arguments.backlog_config is not None:
            config = str(arguments.backlog_config.expanduser().resolve())
            backlog.extend(["--config", config])
        worktree = (str(arguments.coordinator_worktree.expanduser().resolve())
                    if arguments.coordinator_worktree else "<approved coordinator worktree>")
        print("\nFleet instance values for the approved standing context")
        print(f"- Starfleet source checkout: {source}")
        print(f"- Coordinator worktree: {worktree}")
        print(f"- Backlog command and config: {shlex.join(backlog)}"
              + ("" if arguments.backlog_config else f" (config: {config})"))
        print("- Roadmap: <approved tracker or project view>")
        print("- Fleet Discord channel: <approved channel link>")
        print("- Tool owners: <approved map link>")
        print("- Operator approval: <approved route and grants link>")
        if arguments.backlog_config is None:
            backlog.extend(["--config", config])
        print(f"\nReadiness command: {shlex.join([*backlog, 'doctor', '--json'])}")
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
