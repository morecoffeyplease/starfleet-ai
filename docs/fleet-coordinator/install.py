#!/usr/bin/env python3
"""Install the coordinator-only Fleet skills into a harness skill directory."""

import argparse
from pathlib import Path
import tempfile


SKILL_NAMES = ("fleet-handoff", "fleet-roadmap", "fleet-status")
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
    for path, contents in pending:
        publish(path, contents)
    return [path for path, _ in skills]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skills-dir", type=Path, required=True,
                        help="skill directory discovered by the coordinator's harness")
    arguments = parser.parse_args()

    try:
        for path in install(arguments.skills_dir):
            print(path.absolute())
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
