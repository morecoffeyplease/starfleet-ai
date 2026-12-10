from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


CHECKER = Path(__file__).resolve().parents[2] / "docs/fleet-coordinator/check_memory_index.py"


class FleetMemoryIndexTests(unittest.TestCase):
    def check_index(self, raw, *arguments):
        with tempfile.TemporaryDirectory() as directory:
            index = Path(directory) / "index.md"
            index.write_bytes(raw)
            result = subprocess.run(
                [sys.executable, str(CHECKER), str(index), *arguments],
                capture_output=True,
                text=True,
            )
            self.assertEqual(index.read_bytes(), raw)
            return result

    def test_link_entries_ignore_nested_reference_bullets(self):
        raw = b"- [A](a.md)\n- [B](b.md)\n  - [Reference](ref.md)\n"
        result = self.check_index(raw, "--max-bytes", "48", "--max-lines", "3")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("File bytes: 48\nFile lines: 3\nEntry count: 2\n", result.stdout)

    def test_link_index_reports_duplicate_titles_and_separate_size_limits(self):
        raw = (
            "# Shared index\n"
            "- [Session ownership](owner.md)\n"
            "  - [Session ownership](nested.md)\n"
            "- [SESSION OWNERSHIP](duplicate.md)\n"
            "- [Session ownershxp](similar.md) - Café\n"
            "```markdown\n"
            "- [Example only](ignored.md)\n"
            "```\n"
        ).encode()
        result = self.check_index(raw, "--max-bytes", "205", "--max-lines", "8")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("File bytes: 205\n", result.stdout)
        self.assertIn("File lines: 8\nEntry count: 3\n", result.stdout)
        self.assertIn('lines 2, 4: "Session ownership" / "SESSION OWNERSHIP"', result.stdout)
        self.assertIn('lines 2 and 5: "Session ownership" / "Session ownershxp"', result.stdout)
        self.assertNotIn('line 3: "Session ownership"', result.stdout)
        for limits in (
            ("--max-bytes", "204", "--max-lines", "8"),
            ("--max-bytes", "205", "--max-lines", "7"),
        ):
            with self.subTest(limits=limits):
                result = self.check_index(raw, *limits)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("Result: OVER CAP", result.stdout)

    def test_heading_format_counts_entries_and_long_lines(self):
        raw = b"# Index\r\n## Alpha\r\n- [Reference](a.md)\r\n## Beta\r\n"
        result = self.check_index(raw, "--entry-format", "headings", "--max-lines", "4",
                                  "--long-line-chars", "15")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("File lines: 4\nEntry count: 2\n", result.stdout)
        self.assertIn("line 3: 19 Unicode code points", result.stdout)

    def test_invalid_utf8_and_missing_limit_are_input_errors(self):
        result = self.check_index(b"\xff", "--max-bytes", "100")
        self.assertEqual(result.returncode, 2)
        self.assertIn("invalid UTF-8", result.stderr)
        result = self.check_index(b"- [Title](file.md)\n")
        self.assertEqual(result.returncode, 2)
        self.assertIn("provide --max-bytes, --max-lines, or both", result.stderr)
