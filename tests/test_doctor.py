"""Unit tests for scripts/doctor.py environment checker & installer."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import doctor  # noqa: E402
from lib import common  # noqa: E402


class TestDoctorChecks(unittest.TestCase):
    def test_figma_token_check_never_leaks_secret_value(self):
        secret = "figd_super_secret_token_999"
        with mock.patch.dict(os.environ, {"FIGMA_ACCESS_TOKEN": secret}, clear=True):
            res = doctor.check_figma_token()
            self.assertTrue(res["ok"])
            self.assertEqual(res["envVar"], "FIGMA_ACCESS_TOKEN")
            self.assertNotIn(secret, str(res))

    def test_figma_token_missing_reports_hint(self):
        with mock.patch.dict(os.environ, {}, clear=True), \
             mock.patch("lib.token_store.read_store", return_value=None):
            res = doctor.check_figma_token()
            self.assertFalse(res["ok"])
            self.assertIn("FIGMA_ACCESS_TOKEN", res["hint"])
            self.assertIn("--set-token", res["hint"])

    def test_browser_reuses_system_chrome_when_no_playwright_chromium(self):
        with mock.patch.object(doctor, "detect_playwright_chromium", return_value=None), \
             mock.patch.object(doctor, "detect_system_chrome", return_value="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"):
            res = doctor.check_browser()
            self.assertTrue(res["ok"])
            self.assertEqual(res["mode"], "system-chrome")
            self.assertIsNone(res["channelArg"])

    def test_python_pillow_discovers_skill_venv_when_current_lacks_pillow(self):
        with tempfile.TemporaryDirectory() as tmp:
            skill_dir = Path(tmp).resolve()
            venv_py = doctor._venv_python(skill_dir)
            venv_py.parent.mkdir(parents=True)
            venv_py.write_text("", encoding="utf-8")

            def fake_probe(py_bin: str):
                return "11.3.0" if py_bin == str(venv_py) else None

            with mock.patch.object(doctor, "_probe_pillow", side_effect=fake_probe):
                res = doctor.check_python_pillow(skill_dir)
                self.assertTrue(res["ok"])
                self.assertEqual(res["source"], "skill-venv")
                self.assertEqual(res["python"], str(venv_py))
                self.assertEqual(res["pillowVersion"], "11.3.0")

    def test_install_skips_chromium_download_when_system_chrome_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            skill_dir = Path(tmp).resolve()
            with mock.patch.object(doctor, "check_python_pillow", return_value={"ok": True, "python": sys.executable}), \
                 mock.patch.object(doctor, "check_node_playwright", return_value={"ok": True, "node": "/usr/bin/node"}), \
                 mock.patch.object(doctor, "check_browser", return_value={"ok": True, "mode": "system-chrome", "channelArg": "--channel chrome"}), \
                 mock.patch.object(doctor.subprocess, "run") as mock_run:
                actions, errors = doctor.install_missing(skill_dir, force_chromium=False)
                self.assertEqual(errors, [])
                mock_run.assert_not_called()
                self.assertTrue(any("skipped Chromium download" in a for a in actions))

    def test_format_report_includes_all_four_checks(self):
        report = {
            "status": "MISSING_DEPS",
            "skillDir": "/tmp/d2c",
            "ready": False,
            "runtimeReady": False,
            "checks": {
                "pythonPillow": {"ok": True, "python": "/tmp/.venv/bin/python", "pythonVersion": "3.11.0",
                                 "pillowVersion": "11.0.0", "source": "skill-venv"},
                "nodePlaywright": {"ok": False, "nodeVersion": "v20.0.0", "hint": "run --install"},
                "browser": {"ok": True, "mode": "system-chrome", "path": "/Chrome", "channelArg": "--channel chrome"},
                "figmaToken": {"ok": False, "hint": "export FIGMA_ACCESS_TOKEN=..."},
            },
        }
        text = doctor.format_report(report)
        self.assertIn("[OK] Python & Pillow", text)
        self.assertIn("[MISSING] Node & Playwright", text)
        self.assertIn("[OK] Browser: system-chrome", text)
        self.assertIn("[MISSING] Figma Token", text)
        self.assertIn("isolated skill venv", text)

    def test_ensure_pillow_raises_structured_error_when_missing_without_venv(self):
        with tempfile.TemporaryDirectory() as tmp:
            skill_dir = Path(tmp).resolve()
            real_import = __import__

            def fake_import(name, *args, **kwargs):
                if name == "PIL":
                    raise ImportError("No module named 'PIL'")
                return real_import(name, *args, **kwargs)

            with mock.patch("builtins.__import__", side_effect=fake_import):
                with self.assertRaises(common.SkillError) as ctx:
                    common.ensure_pillow_or_reexec(skill_dir=skill_dir, allow_reexec=False)
            self.assertEqual(ctx.exception.code, "PILLOW_MISSING")
            self.assertIn("doctor.py", ctx.exception.hint)

    def test_ensure_pillow_reexecs_into_skill_venv_when_present(self):
        with tempfile.TemporaryDirectory() as tmp:
            skill_dir = Path(tmp).resolve()
            venv_py = doctor._venv_python(skill_dir)
            venv_py.parent.mkdir(parents=True)
            venv_py.write_text("", encoding="utf-8")
            script_file = skill_dir / "scripts" / "measure.py"
            script_file.parent.mkdir(parents=True)
            script_file.write_text("", encoding="utf-8")

            real_import = __import__

            def fake_import(name, *args, **kwargs):
                if name == "PIL":
                    raise ImportError("No module named 'PIL'")
                return real_import(name, *args, **kwargs)

            with mock.patch("builtins.__import__", side_effect=fake_import), \
                 mock.patch.object(sys, "argv", [str(script_file), "--help"]), \
                 mock.patch.dict(os.environ, {}, clear=False), \
                 mock.patch.object(os, "execv", side_effect=SystemExit(42)) as mock_execv:
                os.environ.pop("DESIGN_RESTORE_VENV_REEXEC", None)
                with self.assertRaises(SystemExit) as ctx:
                    common.ensure_pillow_or_reexec(skill_dir=skill_dir, allow_reexec=True)
                self.assertEqual(ctx.exception.code, 42)
                mock_execv.assert_called_once_with(str(venv_py), [str(venv_py), str(script_file), "--help"])


if __name__ == "__main__":
    unittest.main()
