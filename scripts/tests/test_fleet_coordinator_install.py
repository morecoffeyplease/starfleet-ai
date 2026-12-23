import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
INSTALLER = REPOSITORY_ROOT / "docs/fleet-coordinator/install.py"
CHECKER = REPOSITORY_ROOT / "docs/fleet-coordinator/check_memory_index.py"


class FleetCoordinatorInstallerTests(unittest.TestCase):
    def write_backlog(self, source):
        entrypoint = source / "apps/backlog/bin/backlog.mjs"
        entrypoint.parent.mkdir(parents=True, exist_ok=True)
        entrypoint.write_text("export {};\n")

    def write_checker(self, source):
        checker = source / "docs/fleet-coordinator/check_memory_index.py"
        checker.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(CHECKER, checker)
        return checker

    def run_installer(self, skills_dir, *arguments, main_source=None):
        environment = os.environ.copy()
        if main_source is not None:
            fake_bin = skills_dir.parent / "fake-bin"
            fake_bin.mkdir()
            inventory = f"worktree {main_source}\0worktree {REPOSITORY_ROOT}\0"
            fake_git = fake_bin / "git"
            fake_git.write_text(
                "#!/usr/bin/env python3\n"
                "import sys\n"
                f"sys.stdout.write({inventory!r})\n"
            )
            fake_git.chmod(0o755)
            environment["PATH"] = str(fake_bin) + os.pathsep + environment.get("PATH", "")

        return subprocess.run(
            [sys.executable, str(INSTALLER), "--skills-dir", str(skills_dir), *arguments],
            cwd=REPOSITORY_ROOT,
            env=environment,
            capture_output=True,
            text=True,
        )

    def test_incompatible_selected_source_fails_before_writing_skills(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            main_source = root / "main"
            self.write_backlog(main_source)

            default_skills = root / "default-skills"
            result = self.run_installer(default_skills, main_source=main_source)
            self.assertEqual(result.returncode, 1, result.stdout)
            self.assertIn("docs/fleet-coordinator/check_memory_index.py", result.stderr)
            self.assertIn("update", result.stderr.lower())
            self.assertIn("--source-checkout", result.stderr)
            self.assertIn(str(main_source), result.stderr)
            self.assertFalse(default_skills.exists())

            checker_only_source = root / "checker-only"
            self.write_checker(checker_only_source)
            explicit_skills = root / "explicit-skills"
            result = self.run_installer(
                explicit_skills,
                "--source-checkout",
                str(checker_only_source),
            )
            self.assertEqual(result.returncode, 1, result.stdout)
            self.assertIn("apps/backlog/bin/backlog.mjs", result.stderr)
            self.assertIn("update", result.stderr.lower())
            self.assertIn("--source-checkout", result.stderr)
            self.assertFalse(explicit_skills.exists())

    def test_explicit_compatible_source_prints_a_usable_checker_path(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "compatible"
            self.write_backlog(source)
            self.write_checker(source)
            skills_dir = root / "skills"

            result = self.run_installer(
                skills_dir,
                "--source-checkout",
                str(source),
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            source_line = next(
                line for line in result.stdout.splitlines()
                if line.startswith("- Starfleet source checkout: ")
            )
            printed_source = Path(source_line.partition(": ")[2])
            self.assertEqual(printed_source, source.resolve())
            self.assertIn(str(source / "apps/backlog/bin/backlog.mjs"), result.stdout)
            self.assertTrue((skills_dir / "fleet-memory-index/SKILL.md").is_file())
            self.assertTrue((skills_dir / "fleet-vercel-queue/SKILL.md").is_file())
            for helper in ("queue_plan.py", "apply.py"):
                installed = skills_dir / "fleet-vercel-queue/scripts" / helper
                maintained = REPOSITORY_ROOT / "docs/fleet-coordinator/skills/fleet-vercel-queue/scripts" / helper
                self.assertEqual(installed.read_bytes(), maintained.read_bytes())

            index = root / "index.md"
            index.write_bytes(b"- [Owner](owner.md)\n")
            checker = printed_source / "docs/fleet-coordinator/check_memory_index.py"
            check = subprocess.run(
                [sys.executable, str(checker), str(index), "--max-lines", "1"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(check.returncode, 0, check.stderr)
            self.assertIn("File bytes: 20\nFile lines: 1\nEntry count: 1\n", check.stdout)


    def test_owned_skill_refuses_symlink_resource_before_writes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source"
            self.write_backlog(source)
            self.write_checker(source)
            skills_dir = root / "skills"
            skill = skills_dir / "fleet-vercel-queue"
            (skill / "scripts").mkdir(parents=True)
            (skill / "SKILL.md").write_text("---\nmetadata:\n  starfleet-owner: fleet-coordinator\n---\n")
            outside = root / "outside"
            outside.write_text("keep")
            (skill / "scripts/apply.py").symlink_to(outside)
            result = self.run_installer(skills_dir, "--source-checkout", str(source))
            self.assertEqual(result.returncode, 1)
            self.assertIn("Refusing symlink skill resource", result.stderr)
            self.assertEqual(outside.read_text(), "keep")
            self.assertFalse((skills_dir / "fleet-handoff").exists())


if __name__ == "__main__":
    unittest.main()
