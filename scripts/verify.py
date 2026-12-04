#!/usr/bin/env python3
"""Run the maintained local verification commands for every Starfleet component."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

try:
    from scripts import affected, check_docs
except ModuleNotFoundError:
    import affected
    import check_docs

ROOT = Path(__file__).resolve().parents[1]
MARKUP = ROOT / "apps" / "starfleet-markup"
READY_ROOM = ROOT / "apps" / "ready-room"
BACKLOG = ROOT / "apps" / "backlog"

PYTHON_CHECKS = (
    ("OpenCode adapter", ("-m", "unittest", "discover", "-s", "apps/opencode-adapter/tests", "-p", "test_*.py", "-v")),
    ("Away Mode", ("apps/away-mode/verify.py",)),
    ("Context Injector compatibility", ("-m", "unittest", "discover", "-s", "apps/context-injector", "-p", "test_*.py", "-v")),
    ("Discord Watch", ("apps/discord-watch/verify.py",)),
    ("Hailing Frequencies", ("apps/hailing-frequencies/verify.py",)),
    ("Model Preferences", ("apps/model-preferences/verify.py",)),
    ("Pattern Buffer", ("-m", "unittest", "discover", "-s", "apps/pattern-buffer", "-p", "test_*.py", "-v")),
    ("Replicator", ("apps/replicator/verify.py",)),
    ("Starfleet Policy Guard", ("apps/starfleet-policy-guard/verify.py",)),
    ("Starfleet Doctor", ("-m", "unittest", "discover", "-s", "apps/starfleet/tests", "-p", "test_*.py", "-v")),
    ("Warp-drive Starfleet diagnostics", ("-m", "unittest", "discover", "-s", "apps/warp-drive", "-p", "test_starfleet_diagnostics.py", "-v")),
    ("Warp-drive", ("apps/warp-drive/verify.py",)),
)

PYTHON_PLATFORMS = (
    ("ubuntu-latest", "3.10"),
    ("ubuntu-latest", "3.14"),
    ("macos-15-intel", "3.10"),
    ("macos-15-intel", "3.14"),
)


def select_python_checks(name=None):
    if name is None:
        return PYTHON_CHECKS
    for check in PYTHON_CHECKS:
        if check[0] == name:
            return (check,)
    raise ValueError(f"Unknown Python check: {name!r}")


def python_component_matrix(selected=None):
    return [
        {"os": operating_system, "python": version, "check": label}
        for operating_system, version in PYTHON_PLATFORMS
        for label, _ in PYTHON_CHECKS
        if selected is None or label in selected
    ]


def python_verification_succeeded(component_result, preparation_result, *, required=True):
    return component_result == ("success" if required else "skipped") and preparation_result == "success"


def run(label, command, cwd=ROOT, env=None):
    print(f"== {label} ==", flush=True)
    result = subprocess.run(command, cwd=cwd, env=env)
    return result.returncode


def verify_python(check_name=None):
    failures = []
    for label, arguments in select_python_checks(check_name):
        code = run(label, [sys.executable, *arguments])
        if code:
            failures.append((label, code))
    return failures


def verify_runner_tests():
    label = "Verification runner tests"
    code = run(label, [sys.executable, "-m", "unittest", "discover", "-s", "scripts/tests", "-v"])
    return [(label, code)] if code else []


def verify_markup():
    node = shutil.which("node")
    npm = shutil.which("npm")
    if not node or not npm:
        print("Starfleet Markup verification requires Node.js 22 or newer and npm.", file=sys.stderr)
        return [("Starfleet Markup prerequisites", 1)]
    version_result = subprocess.run([node, "--version"], capture_output=True, text=True)
    if version_result.returncode:
        if version_result.stderr:
            print(version_result.stderr, file=sys.stderr, end="")
        return [("Check Node.js version", version_result.returncode)]
    version = version_result.stdout.strip()
    try:
        major = int(version.lstrip("v").split(".", 1)[0])
    except ValueError:
        print(f"Could not parse Node.js version: {version}", file=sys.stderr)
        return [("Check Node.js version", 1)]
    if major < 22:
        print(f"Starfleet Markup requires Node.js 22 or newer, found {version}.", file=sys.stderr)
        return [("Check Node.js version", 1)]

    label = "Install locked Starfleet Markup dependencies"
    code = run(label, [
        npm, "ci", "--ignore-scripts", "--no-audit", "--no-fund"
    ], cwd=MARKUP)
    if code:
        return [(label, code)]

    with tempfile.TemporaryDirectory(prefix="starfleet-markup-verify-") as temporary:
        temp = Path(temporary)
        environment = os.environ.copy()
        environment["PLAYWRIGHT_BROWSERS_PATH"] = str(temp / "browsers")
        environment["STARFLEET_MARKUP_EVIDENCE"] = str(temp / "evidence")
        label = "Starfleet Markup source and unit verification"
        code = run(label, [
            npm, "run", "verify"
        ], cwd=MARKUP, env=environment)
        if code:
            return [(label, code)]
        label = "Install temporary Chromium browser"
        code = run(label, [
            str(MARKUP / "node_modules" / ".bin" / "playwright"), "install", "chromium"
        ], cwd=MARKUP, env=environment)
        if code:
            return [(label, code)]
        label = "Starfleet Markup browser verification"
        code = run(label, [
            npm, "run", "verify:browser"
        ], cwd=MARKUP, env=environment)
        if code:
            return [(label, code)]
    return []


def verify_ready_room():
    node = shutil.which("node")
    npm = shutil.which("npm")
    if not node or not npm:
        print("Ready Room verification requires Node.js 22 or newer and npm.", file=sys.stderr)
        return [("Ready Room prerequisites", 1)]
    result = subprocess.run([node, "--version"], capture_output=True, text=True)
    try:
        major = int(result.stdout.strip().lstrip("v").split(".", 1)[0])
    except (ValueError, IndexError):
        print(f"Could not parse Node.js version: {result.stdout.strip()}", file=sys.stderr)
        return [("Check Node.js version", 1)]
    if result.returncode or major < 22:
        print(f"Ready Room requires Node.js 22 or newer, found {result.stdout.strip()}.", file=sys.stderr)
        return [("Check Node.js version", 1)]
    label = "Ready Room source and unit verification"
    code = run(label, [npm, "run", "verify"], cwd=READY_ROOM)
    return [(label, code)] if code else []


def verify_backlog():
    node = shutil.which("node")
    npm = shutil.which("npm")
    if not node or not npm:
        print("Backlog verification requires Node.js 22 or newer and npm.", file=sys.stderr)
        return [("Backlog prerequisites", 1)]
    result = subprocess.run([node, "--version"], capture_output=True, text=True)
    try:
        major = int(result.stdout.strip().lstrip("v").split(".", 1)[0])
    except (ValueError, IndexError):
        print(f"Could not parse Node.js version: {result.stdout.strip()}", file=sys.stderr)
        return [("Backlog prerequisites", 1)]
    if result.returncode or major < 22:
        print(f"Backlog requires Node.js 22 or newer, found {result.stdout.strip()}.", file=sys.stderr)
        return [("Backlog prerequisites", 1)]
    label = "Backlog fake-GitHub unit verification"
    code = run(label, [npm, "test"], cwd=BACKLOG)
    return [(label, code)] if code else []


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default=os.environ.get("STARFLEET_VERIFY_BASE") or None,
                        help="compare this exact commit to HEAD, including local changes")
    parser.add_argument("--all", action="store_true", help="run the complete maintained suite")
    parser.add_argument("--plan", action="store_true", help="print affected verification scope without running checks")
    parser.add_argument("--check-docs", action="store_true", help="run documentation, link and portable-example privacy checks")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--python-only",
        action="store_true",
        help="run all maintained Python checks and skip Node.js and browser verification",
    )
    mode.add_argument(
        "--python-check",
        choices=tuple(label for label, _ in PYTHON_CHECKS),
        metavar="NAME",
        help="run one maintained Python check by its exact label",
    )
    mode.add_argument(
        "--print-python-matrix",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    mode.add_argument(
        "--require-python-results",
        nargs=2,
        metavar=("COMPONENTS", "PREPARATION"),
        help=argparse.SUPPRESS,
    )
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)

    paths, base = affected.changed_paths(ROOT, args.base)
    if args.check_docs:
        return check_docs.verify(ROOT, base if paths is not None else None)
    components, reason = affected.select_components(paths) if paths is not None else (set(affected.COMPONENT_CHECKS), "change base unavailable; full verification")
    if args.all:
        components, reason = set(affected.COMPONENT_CHECKS), "explicit full verification"
    selected = {label for component in components for label in affected.COMPONENT_CHECKS[component]}
    if args.plan:
        print(json.dumps({"base": base, "reason": reason, "components": sorted(components),
                          "python_checks": sorted(selected), "markup": "starfleet-markup" in components}))
        return 0

    if args.print_python_matrix:
        print(json.dumps({"include": python_component_matrix(selected)}, separators=(",", ":")))
        return 0
    if args.require_python_results is not None:
        component_result, preparation_result = args.require_python_results
        if python_verification_succeeded(component_result, preparation_result, required=bool(selected)):
            return 0
        print(
            "Python verification requires successful component and preparation jobs "
            f"(component result: {component_result!r}, "
            f"preparation result: {preparation_result!r}).",
            file=sys.stderr,
        )
        return 1

    failures = []
    print(f"Verification scope: {reason}", flush=True)
    print("Unaffected runtime checks: " + ", ".join(sorted(set(affected.COMPONENT_CHECKS) - components)), flush=True)
    if args.python_check is None:
        failures.extend(verify_runner_tests())
        if check_docs.verify(ROOT, base if paths is not None else None):
            failures.append(("Documentation and privacy", 1))
        if selected == {label for label, _ in PYTHON_CHECKS}:
            failures.extend(verify_python(None))
        else:
            for label, _ in PYTHON_CHECKS:
                if label in selected:
                    failures.extend(verify_python(label))
    else:
        failures.extend(verify_python(args.python_check))
    if not (args.python_only or args.python_check) and "starfleet-markup" in components:
        failures.extend(verify_markup())
    if not (args.python_only or args.python_check) and "ready-room" in components:
        failures.extend(verify_ready_room())
    if not (args.python_only or args.python_check) and "backlog" in components:
        failures.extend(verify_backlog())
    if failures:
        print("\nVerification failures:", file=sys.stderr)
        for label, code in failures:
            print(f"- {label}: exit {code}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
