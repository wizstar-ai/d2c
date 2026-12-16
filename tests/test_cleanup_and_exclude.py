"""Tests for local `.git/info/exclude` ignoring and two-tier cleanup in clean_markers.py."""
from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import clean_markers  # noqa: E402
from lib import common  # noqa: E402


class GitExcludeAndCleanupTests(unittest.TestCase):
    def test_work_dir_writes_git_info_exclude_normal_repo(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / ".git" / "info").mkdir(parents=True)
            exclude = root / ".git" / "info" / "exclude"
            exclude.write_text("# existing\n*.log\n", encoding="utf-8")

            wdir = common.work_dir(root)
            self.assertTrue(wdir.is_dir())
            # Project-root tracked .gitignore is never created/dirtied.
            self.assertFalse((root / ".gitignore").exists())
            lines = exclude.read_text(encoding="utf-8").splitlines()
            self.assertIn(".design-to-code/", lines)

            # Idempotent on repeated calls.
            common.work_dir(root)
            lines_again = exclude.read_text(encoding="utf-8").splitlines()
            self.assertEqual(lines_again.count(".design-to-code/"), 1)

    def test_work_dir_writes_git_info_exclude_worktree(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            common_git = base / "main-repo" / ".git"
            wt_git = common_git / "worktrees" / "feat-a"
            (common_git / "info").mkdir(parents=True)
            wt_git.mkdir(parents=True)
            (wt_git / "commondir").write_text("../..\n", encoding="utf-8")

            wt_root = base / "wt-feat-a"
            wt_root.mkdir()
            (wt_root / ".git").write_text(f"gitdir: {wt_git}\n", encoding="utf-8")

            common.work_dir(wt_root)
            exclude = common_git / "info" / "exclude"
            self.assertTrue(exclude.is_file())
            self.assertIn(".design-to-code/", exclude.read_text(encoding="utf-8").splitlines())

    def test_clean_markers_two_tiers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            src = root / "src" / "Card.tsx"
            src.parent.mkdir(parents=True)
            src.write_text(
                '<div data-figma-node="1:1"><span data-figma-node="1:2">Hi</span></div>\n',
                encoding="utf-8",
            )
            wdir = common.work_dir(root)
            (wdir / "tasks.json").write_text("{}", encoding="utf-8")

            # 1) Dry run previews both markers and artifacts without modifying anything.
            buf = io.StringIO()
            with redirect_stdout(buf):
                clean_markers.main([str(root), "--clean-artifacts"])
            dry = json.loads(buf.getvalue())
            self.assertEqual(dry["markers"], 2)
            self.assertFalse(dry["applied"])
            self.assertEqual(dry["artifactsPath"], ".design-to-code")
            self.assertFalse(dry["artifactsCleaned"])
            self.assertTrue(wdir.exists())

            # 2) --apply removes markers but keeps .design-to-code/ intact.
            buf = io.StringIO()
            with redirect_stdout(buf):
                clean_markers.main([str(root), "--apply"])
            res1 = json.loads(buf.getvalue())
            self.assertEqual(res1["markers"], 2)
            self.assertFalse(res1["artifactsCleaned"])
            self.assertNotIn("data-figma-node", src.read_text(encoding="utf-8"))
            self.assertTrue(wdir.exists())

            # 3) --apply --clean-artifacts deletes .design-to-code/ cleanly.
            buf = io.StringIO()
            with redirect_stdout(buf):
                clean_markers.main([str(root), "--apply", "--clean-artifacts"])
            res2 = json.loads(buf.getvalue())
            self.assertTrue(res2["artifactsCleaned"])
            self.assertFalse(wdir.exists())


if __name__ == "__main__":
    unittest.main()
