#!/usr/bin/env python3
"""Install the coordinator-only Fleet handoff skill into a harness skill directory."""

import argparse
from pathlib import Path
import tempfile


SKILL_NAME = "fleet-handoff"
OWNER_MARKER = "  starfleet-owner: fleet-coordinator"


def install(skills_dir):
    source = Path(__file__).resolve().parent / "skills" / SKILL_NAME / "SKILL.md"
    contents = source.read_bytes()
    destination_dir = Path(skills_dir).expanduser() / SKILL_NAME
    destination = destination_dir / "SKILL.md"

    if destination_dir.is_symlink() or destination.is_symlink():
        raise ValueError(f"Refusing symlink skill: {destination}")
    if destination.exists():
        if not destination.is_file():
            raise ValueError(f"Refusing non-file skill: {destination}")
        existing = destination.read_bytes()
        frontmatter = existing.partition(b"\n---\n")[0].splitlines()
        if OWNER_MARKER.encode() not in frontmatter or frontmatter[:1] != [b"---"]:
            raise ValueError(f"Refusing to replace an unowned skill: {destination}")
        if existing == contents:
            return destination
    elif destination_dir.is_dir() and any(destination_dir.iterdir()):
        raise ValueError(f"Refusing a populated skill directory: {destination_dir}")

    destination_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=destination_dir, prefix=".skill-", delete=False) as stream:
        staged = Path(stream.name)
        try:
            stream.write(contents)
            stream.close()
            staged.replace(destination)
        finally:
            staged.unlink(missing_ok=True)
    return destination


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skills-dir", type=Path, required=True,
                        help="skill directory discovered by the coordinator's harness")
    arguments = parser.parse_args()

    try:
        print(install(arguments.skills_dir).absolute())
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
