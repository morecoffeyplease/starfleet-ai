---
name: fleet-memory-index
description: Review an approved shared memory index, prepare an entry-by-entry plan, and verify its load limits as the Fleet Coordinator.
metadata:
  starfleet-owner: fleet-coordinator
---

# Review a shared memory index

Use this skill only when approved standing context identifies this session as the Fleet Coordinator.
Work only on the approved shared index and any additional files the operator explicitly includes.
The checker reads the index and never edits it.

## Confirm the input

Read the approved index path, entry format, and load limits from the coordinator's standing context.
The `Starfleet source checkout` slot printed by the Fleet installer identifies the maintained helper location.
If the index path, format, or limits are unclear, confirm them before planning changes.

The checker accepts one UTF-8 Markdown file, with or without a UTF-8 byte-order mark.
By default, each entry is an unindented Markdown link bullet such as `- [Session ownership](session.md) - Owner matching.`.
The link text is the title, and text after the link can describe the entry.
The checker ignores indented link bullets, including nested reference bullets.
For an index organized by level-two headings such as `## Session ownership`, pass `--entry-format headings`.
The checker skips fenced code blocks in either format.
Use plain text for entry titles and confirm that the count matches the index before relying on the report.

The checker reports raw file bytes, including any byte-order mark, and physical lines.
Pass at least one configured positive limit with `--max-bytes` or `--max-lines`.
When both apply, pass both so exceeding either limit fails the check.
The default long-line threshold is more than 500 Unicode code points, and `--long-line-chars` can set another positive threshold.
The checker reports long lines without failing the index.
It reports one-based line numbers for entries and title findings.

For title comparison, the checker applies Unicode NFKC normalization, case folding, and whitespace collapsing.
It preserves punctuation.
It reports a duplicate when two normalized titles are equal.
It reports a near duplicate when both normalized titles have at least 12 code points and their Levenshtein edit distance is at most `max(1, longer_title_length // 10)`.
The comparison uses Unicode code points and is deterministic.

## Run the read-only check

Run the helper with Python 3.10 or newer.
It uses only the standard library and needs no model or credentials.

For a byte-limited index, set `STARFLEET_SOURCE_CHECKOUT`, `APPROVED_INDEX`, and `APPROVED_MAX_BYTES` from the approved coordinator context.

```sh
python3 "$STARFLEET_SOURCE_CHECKOUT/docs/fleet-coordinator/check_memory_index.py" "$APPROVED_INDEX" --max-bytes "$APPROVED_MAX_BYTES"
```

Use the same format and limits before and after any approved edit.
Exit code `0` means the input is valid and within the configured limits.
Exit code `1` means the input exceeds a configured limit.
Exit code `2` means the input is unreadable, malformed, or the command line is invalid.
The error text distinguishes unreadable files, invalid UTF-8, and indexes with no supported entries or an empty entry title.
Duplicate titles, near duplicates, and long lines are diagnostics and do not change the exit code.

## Prepare one complete plan

Run the checker and record the exact input path, limits, size, entry count, long lines, duplicate titles, and near-duplicate titles.
Read the entire index and list every entry once in a single plan.
Assign exactly one action to each entry: `keep`, `merge`, `archive`, or `promote`.
For `merge`, name the destination entry.
For `archive`, name the approved archive location.
For `promote`, state where the entry will become easier to find.

Include the source line, title, action, reason, and destination or surviving entry for every row.
Preserve recorded retained items.
Do not silently omit an entry because its title is duplicated or its body links elsewhere.
Do not edit the index or another memory file until the operator explicitly approves the complete plan.
If approval is absent, present the plan and wait.

After approval, change only the approved files and actions.
Run the same checker command and report the before and after file sizes, entry counts, line findings, title findings, and exit codes.
Do not add a write-time guard or change harness memory loading.
