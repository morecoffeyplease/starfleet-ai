#!/usr/bin/env python3
"""Check a UTF-8 Markdown memory index without changing it."""

from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import dataclass
import json
from pathlib import Path
import re
import sys
import unicodedata


@dataclass(frozen=True)
class Entry:
    title: str
    normalized_title: str
    line: int


@dataclass(frozen=True)
class LongLine:
    line: int
    code_points: int


@dataclass(frozen=True)
class DuplicateGroup:
    entries: tuple[Entry, ...]


@dataclass(frozen=True)
class NearDuplicate:
    first: Entry
    second: Entry
    distance: int


@dataclass(frozen=True)
class CheckReport:
    file_bytes: int
    max_bytes: int | None
    line_count: int
    max_lines: int | None
    long_line_chars: int
    entry_count: int
    long_lines: tuple[LongLine, ...]
    duplicates: tuple[DuplicateGroup, ...]
    near_duplicates: tuple[NearDuplicate, ...]

    @property
    def over_cap(self) -> bool:
        return (
            (self.max_bytes is not None and self.file_bytes > self.max_bytes)
            or (self.max_lines is not None and self.line_count > self.max_lines)
        )


class MalformedIndex(ValueError):
    """The file is readable UTF-8 but does not use the supported index format."""


def positive_int(value: str) -> int:
    try:
        number = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("must be a positive integer") from error
    if number <= 0:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return number


def normalized_title(title: str) -> str:
    normalized = unicodedata.normalize("NFKC", title).casefold()
    return " ".join(normalized.split())


def physical_lines(text: str) -> list[str]:
    if not text:
        return []
    lines = re.split(r"\r\n|\r|\n", text)
    if text.endswith(("\n", "\r")):
        lines.pop()
    return lines


def heading_title(line: str) -> str | None:
    match = re.match(r"^ {0,3}##(?:[ \t]+(.*)|$)", line)
    if match is None:
        return None
    title = re.sub(r"(?:^|[ \t]+)#+[ \t]*$", "", match.group(1) or "").strip()
    return title


def link_title(line: str) -> str | None:
    match = re.match(r"^ {0,3}[-+*][ \t]+\[([^\[\]]*)\]\([^)]*\)", line)
    if match is None:
        return None
    return match.group(1).strip()


TITLE_READERS = {"links": link_title, "headings": heading_title}


def parse_entries(lines: list[str], entry_format: str) -> tuple[Entry, ...]:
    entries: list[Entry] = []
    fence_character: str | None = None
    fence_length = 0
    read_title = TITLE_READERS[entry_format]

    for line_number, line in enumerate(lines, start=1):
        fence_match = re.match(r"^ {0,3}(`{3,}|~{3,})", line)
        if fence_character is None:
            if fence_match is not None:
                run = fence_match.group(1)
                fence_character = run[0]
                fence_length = len(run)
                continue
        else:
            close_match = re.match(r"^ {0,3}(`+|~+)[ \t]*$", line)
            if (close_match is not None
                    and close_match.group(1)[0] == fence_character
                    and len(close_match.group(1)) >= fence_length):
                fence_character = None
                fence_length = 0
            continue

        title = read_title(line)
        if title is None:
            continue
        if not title:
            raise MalformedIndex(f"empty entry title at line {line_number}")
        entries.append(Entry(title, normalized_title(title), line_number))

    if not entries:
        raise MalformedIndex(f"no supported entries found for --entry-format {entry_format}")
    return tuple(entries)


def levenshtein_distance(left: str, right: str) -> int:
    if len(left) < len(right):
        left, right = right, left
    previous = list(range(len(right) + 1))
    for left_index, left_character in enumerate(left, start=1):
        current = [left_index]
        for right_index, right_character in enumerate(right, start=1):
            substitution = 0 if left_character == right_character else 1
            current.append(min(
                current[right_index - 1] + 1,
                previous[right_index] + 1,
                previous[right_index - 1] + substitution,
            ))
        previous = current
    return previous[-1]


def find_duplicates(entries: tuple[Entry, ...]) -> tuple[DuplicateGroup, ...]:
    groups: dict[str, list[Entry]] = defaultdict(list)
    for entry in entries:
        groups[entry.normalized_title].append(entry)
    duplicates = [
        DuplicateGroup(tuple(group))
        for group in groups.values()
        if len(group) > 1
    ]
    return tuple(sorted(duplicates, key=lambda group: group.entries[0].line))


def find_near_duplicates(entries: tuple[Entry, ...]) -> tuple[NearDuplicate, ...]:
    findings: list[NearDuplicate] = []
    for first_index, first in enumerate(entries):
        left = first.normalized_title
        if len(left) < 12:
            continue
        for second in entries[first_index + 1:]:
            right = second.normalized_title
            if left == right or len(right) < 12:
                continue
            allowed_distance = max(1, max(len(left), len(right)) // 10)
            if abs(len(left) - len(right)) > allowed_distance:
                continue
            distance = levenshtein_distance(left, right)
            if distance <= allowed_distance:
                findings.append(NearDuplicate(first, second, distance))
    return tuple(findings)


def analyze(raw: bytes, arguments: argparse.Namespace) -> CheckReport:
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise MalformedIndex(f"invalid UTF-8 at byte {error.start}") from error

    lines = physical_lines(text)
    entries = parse_entries(lines, arguments.entry_format)
    long_lines = tuple(
        LongLine(line_number, len(line))
        for line_number, line in enumerate(lines, start=1)
        if len(line) > arguments.long_line_chars
    )
    return CheckReport(
        file_bytes=len(raw),
        max_bytes=arguments.max_bytes,
        line_count=len(lines),
        max_lines=arguments.max_lines,
        long_line_chars=arguments.long_line_chars,
        entry_count=len(entries),
        long_lines=long_lines,
        duplicates=find_duplicates(entries),
        near_duplicates=find_near_duplicates(entries),
    )


def quoted(title: str) -> str:
    return json.dumps(title, ensure_ascii=False)


def render_report(report: CheckReport) -> str:
    lines = [
        f"File bytes: {report.file_bytes}",
        f"File lines: {report.line_count}",
        f"Entry count: {report.entry_count}",
    ]
    if report.max_bytes is not None:
        lines.append(f"Byte load cap: {report.max_bytes}")
    if report.max_lines is not None:
        lines.append(f"Line load cap: {report.max_lines}")
    long_line_label = f"Long lines (> {report.long_line_chars} Unicode code points)"
    if report.long_lines:
        lines.append(f"{long_line_label}: {len(report.long_lines)}")
        lines.extend(
            f"  line {finding.line}: {finding.code_points} Unicode code points"
            for finding in report.long_lines
        )
    else:
        lines.append(f"{long_line_label}: none")

    lines.append(f"Duplicate title groups: {len(report.duplicates)}")
    for group in report.duplicates:
        line_refs = ", ".join(str(entry.line) for entry in group.entries)
        titles = " / ".join(quoted(entry.title) for entry in group.entries)
        lines.append(f"  lines {line_refs}: {titles}")

    lines.append(f"Near-duplicate title pairs: {len(report.near_duplicates)}")
    for finding in report.near_duplicates:
        lines.append(
            f"  lines {finding.first.line} and {finding.second.line}: "
            f"{quoted(finding.first.title)} / {quoted(finding.second.title)} "
            f"(edit distance {finding.distance})"
        )

    lines.append("Result: OVER CAP" if report.over_cap else "Result: PASS")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("index", type=Path, help="UTF-8 Markdown index to read")
    parser.add_argument(
        "--max-bytes", type=positive_int,
        help="approved load cap in raw file bytes",
    )
    parser.add_argument(
        "--max-lines", type=positive_int,
        help="approved load cap in physical file lines",
    )
    parser.add_argument(
        "--entry-format", choices=tuple(TITLE_READERS), default="links",
        help="top-level Markdown link bullets (default) or level-two headings",
    )
    parser.add_argument(
        "--long-line-chars", type=positive_int, default=500,
        help="report lines longer than this many Unicode code points (default: 500)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    arguments = parser.parse_args(argv)
    if arguments.max_bytes is None and arguments.max_lines is None:
        parser.error("provide --max-bytes, --max-lines, or both")
    try:
        raw = arguments.index.read_bytes()
    except OSError as error:
        print(f"ERROR unreadable input: {arguments.index}: {error}", file=sys.stderr)
        return 2

    try:
        report = analyze(raw, arguments)
    except MalformedIndex as error:
        print(f"ERROR malformed input: {error}", file=sys.stderr)
        return 2

    print(render_report(report))
    return 1 if report.over_cap else 0


if __name__ == "__main__":
    raise SystemExit(main())
