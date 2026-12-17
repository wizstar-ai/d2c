"""Tests for the system-keychain token store and the token resolution order.

Every subprocess call is mocked: these tests never touch the real keychain.
"""
from __future__ import annotations

import io
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import doctor  # noqa: E402
from lib import common, token_store  # noqa: E402
from lib.common import SkillError  # noqa: E402

STORED = "figd_from_keychain_ABCDEFGHIJ123"
ENV_TOKEN = "figd_from_env_ABCDEFGHIJKLMN456"


def completed(returncode=0, stdout=""):
    """Build a fake CompletedProcess."""
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr="")


class FakeRunner:
    """Record subprocess calls and answer them from a queue."""

    def __init__(self, *results):
        self.results = list(results)
        self.calls = []

    def __call__(self, cmd, input=None):
        self.calls.append((list(cmd), input))
        return self.results.pop(0) if self.results else completed(1)


class ResolveOrderTest(unittest.TestCase):
    def test_access_token_env_wins_over_everything(self):
        env = {"FIGMA_ACCESS_TOKEN": ENV_TOKEN, "FIGMA_TOKEN": "figd_other_value_ABCDEFGHIJ"}
        with mock.patch.dict(os.environ, env, clear=True), \
             mock.patch.object(token_store, "read_store") as read_store:
            self.assertEqual(token_store.resolve_token(), (ENV_TOKEN, "env:FIGMA_ACCESS_TOKEN"))
            read_store.assert_not_called()

    def test_figma_token_env_is_accepted(self):
        with mock.patch.dict(os.environ, {"FIGMA_TOKEN": ENV_TOKEN}, clear=True), \
             mock.patch.object(token_store, "read_store", return_value=None):
            self.assertEqual(token_store.resolve_token(), (ENV_TOKEN, "env:FIGMA_TOKEN"))

    def test_falls_back_to_keychain(self):
        with mock.patch.dict(os.environ, {}, clear=True), \
             mock.patch.object(token_store, "backend_name", return_value="macos-keychain"), \
             mock.patch.object(token_store, "read_store", return_value=STORED):
            self.assertEqual(token_store.resolve_token(), (STORED, "macos-keychain"))

    def test_nothing_found(self):
        with mock.patch.dict(os.environ, {}, clear=True), \
             mock.patch.object(token_store, "read_store", return_value=None):
            self.assertEqual(token_store.resolve_token(), (None, "none"))

    def test_get_token_reads_keychain_and_redacts_it(self):
        secret = "plain_keychain_secret_without_prefix_99"
        with mock.patch.dict(os.environ, {}, clear=True), \
             mock.patch.object(token_store, "read_store", return_value=secret):
            self.assertEqual(common.get_token(), secret)
            self.assertNotIn(secret, common.redact(f"error near {secret} here"))

    def test_get_token_missing_points_to_set_token(self):
        with mock.patch.dict(os.environ, {}, clear=True), \
             mock.patch.object(token_store, "read_store", return_value=None):
            with self.assertRaises(SkillError) as ctx:
                common.get_token()
        self.assertEqual(ctx.exception.code, "FIGMA_TOKEN_MISSING")
        self.assertIn("--set-token", ctx.exception.hint)
        self.assertIn("FIGMA_ACCESS_TOKEN", ctx.exception.hint)

    def test_doctor_and_get_token_agree_on_figma_token_env(self):
        with mock.patch.dict(os.environ, {"FIGMA_TOKEN": ENV_TOKEN}, clear=True), \
             mock.patch.object(token_store, "read_store", return_value=None):
            self.assertTrue(doctor.check_figma_token()["ok"])
            self.assertEqual(common.get_token(), ENV_TOKEN)


class ReadStoreTest(unittest.TestCase):
    def test_macos_lookup_command(self):
        runner = FakeRunner(completed(0, STORED + "\n"))
        with mock.patch.object(token_store, "backend_name", return_value="macos-keychain"), \
             mock.patch.object(token_store, "_account", return_value="alice"), \
             mock.patch.object(token_store, "_run", runner):
            self.assertEqual(token_store.read_store(), STORED)
        self.assertEqual(runner.calls[0][0], [
            "security", "find-generic-password", "-a", "alice", "-s", "figma-access-token", "-w"])

    def test_linux_lookup_command(self):
        runner = FakeRunner(completed(0, STORED))
        with mock.patch.object(token_store, "backend_name", return_value="linux-secret-service"), \
             mock.patch.object(token_store, "_account", return_value="alice"), \
             mock.patch.object(token_store, "_run", runner):
            self.assertEqual(token_store.read_store(), STORED)
        self.assertEqual(runner.calls[0][0], [
            "secret-tool", "lookup", "service", "figma-access-token", "account", "alice"])

    def test_lookup_failure_or_no_backend_is_none(self):
        with mock.patch.object(token_store, "backend_name", return_value="macos-keychain"), \
             mock.patch.object(token_store, "_run", FakeRunner(completed(44))):
            self.assertIsNone(token_store.read_store())
        with mock.patch.object(token_store, "backend_name", return_value="macos-keychain"), \
             mock.patch.object(token_store, "_run", return_value=None):
            self.assertIsNone(token_store.read_store())
        with mock.patch.object(token_store, "backend_name", return_value=None):
            self.assertIsNone(token_store.read_store())

    def test_run_swallows_timeout_and_missing_binary(self):
        with mock.patch.object(token_store.subprocess, "run",
                               side_effect=subprocess.TimeoutExpired(cmd="security", timeout=5)):
            self.assertIsNone(token_store._run(["security"]))
        with mock.patch.object(token_store.subprocess, "run", side_effect=FileNotFoundError()):
            self.assertIsNone(token_store._run(["security"]))

    def test_backend_detection(self):
        self.assertEqual(token_store.backend_name("darwin", lambda b: "/usr/bin/" + b), "macos-keychain")
        self.assertEqual(token_store.backend_name("linux", lambda b: "/usr/bin/" + b), "linux-secret-service")
        self.assertIsNone(token_store.backend_name("linux", lambda b: None))
        self.assertIsNone(token_store.backend_name("win32", lambda b: "C:/x"))


class StoreTokenTest(unittest.TestCase):
    def test_macos_store_sends_token_via_stdin_only_and_reads_back(self):
        runner = FakeRunner(completed(0), completed(0, STORED))
        with mock.patch.object(token_store, "backend_name", return_value="macos-keychain"), \
             mock.patch.object(token_store, "_account", return_value="alice"), \
             mock.patch.object(token_store, "_run", runner):
            self.assertEqual(token_store.store_token("  " + STORED + "\n"), "macos-keychain")
        cmd, stdin = runner.calls[0]
        self.assertEqual(cmd, ["security", "-i"])
        self.assertNotIn(STORED, " ".join(cmd))
        self.assertIn(STORED, stdin)
        self.assertIn("add-generic-password -U", stdin)

    def test_linux_store_sends_token_via_stdin_only(self):
        runner = FakeRunner(completed(0), completed(0, STORED))
        with mock.patch.object(token_store, "backend_name", return_value="linux-secret-service"), \
             mock.patch.object(token_store, "_account", return_value="alice"), \
             mock.patch.object(token_store, "_run", runner):
            token_store.store_token(STORED)
        cmd, stdin = runner.calls[0]
        self.assertEqual(cmd[:2], ["secret-tool", "store"])
        self.assertNotIn(STORED, " ".join(cmd))
        self.assertEqual(stdin, STORED)

    def test_store_fails_when_read_back_differs(self):
        runner = FakeRunner(completed(0), completed(0, "something_else"))
        with mock.patch.object(token_store, "backend_name", return_value="macos-keychain"), \
             mock.patch.object(token_store, "_account", return_value="alice"), \
             mock.patch.object(token_store, "_run", runner):
            with self.assertRaises(SkillError) as ctx:
                token_store.store_token(STORED)
        self.assertEqual(ctx.exception.code, "TOKEN_STORE_FAILED")
        self.assertNotIn(STORED, ctx.exception.message)

    def test_rejects_malformed_tokens_before_any_subprocess(self):
        runner = FakeRunner()
        with mock.patch.object(token_store, "backend_name", return_value="macos-keychain"), \
             mock.patch.object(token_store, "_run", runner):
            for bad in ("", "short", 'figd_abc" -w "evil_injection_xx', "figd_with space_ABCDEFGHIJKL"):
                with self.assertRaises(SkillError) as ctx:
                    token_store.store_token(bad)
                self.assertEqual(ctx.exception.code, "TOKEN_INVALID")
        self.assertEqual(runner.calls, [])

    def test_unsupported_platform(self):
        with mock.patch.object(token_store, "backend_name", return_value=None):
            with self.assertRaises(SkillError) as ctx:
                token_store.store_token(STORED)
        self.assertEqual(ctx.exception.code, "TOKEN_STORE_UNAVAILABLE")
        self.assertIn("FIGMA_ACCESS_TOKEN", ctx.exception.hint)

    def test_delete(self):
        runner = FakeRunner(completed(0))
        with mock.patch.object(token_store, "backend_name", return_value="macos-keychain"), \
             mock.patch.object(token_store, "_account", return_value="alice"), \
             mock.patch.object(token_store, "_run", runner):
            self.assertTrue(token_store.delete_token())
        self.assertEqual(runner.calls[0][0], [
            "security", "delete-generic-password", "-a", "alice", "-s", "figma-access-token"])


class DoctorSetTokenTest(unittest.TestCase):
    def run_set(self, *, tty=True, secret=STORED, verify=True, verifier=None, backend="macos-keychain"):
        out = io.StringIO()
        stdin = mock.Mock()
        stdin.isatty.return_value = tty
        with mock.patch.object(token_store, "backend_name", return_value=backend), \
             mock.patch.object(token_store, "store_token", return_value=backend) as store, \
             mock.patch("sys.stdout", out):
            code = doctor.set_token_interactive(
                verify=verify, stdin=stdin, getpass_fn=lambda prompt: secret,
                verifier=verifier or (lambda tok: "alice_handle"))
        return code, out.getvalue(), store

    def test_requires_a_terminal(self):
        code, text, store = self.run_set(tty=False)
        self.assertEqual(code, 2)
        self.assertIn("terminal", text)
        store.assert_not_called()

    def test_success_prints_handle_never_token(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            code, text, store = self.run_set()
        self.assertEqual(code, 0)
        store.assert_called_once_with(STORED)
        self.assertIn("alice_handle", text)
        self.assertNotIn(STORED, text)

    def test_rejected_token_is_not_stored(self):
        def deny(tok):
            raise SkillError("FIGMA_FORBIDDEN", "Figma refused access (HTTP 403)")
        code, text, store = self.run_set(verifier=deny)
        self.assertEqual(code, 1)
        store.assert_not_called()
        self.assertNotIn(STORED, text)

    def test_no_verify_skips_network(self):
        def boom(tok):
            raise AssertionError("verifier must not be called")
        with mock.patch.dict(os.environ, {}, clear=True):
            code, _, store = self.run_set(verify=False, verifier=boom)
        self.assertEqual(code, 0)
        store.assert_called_once()

    def test_unavailable_backend(self):
        code, text, store = self.run_set(backend=None)
        self.assertEqual(code, 2)
        self.assertIn("FIGMA_ACCESS_TOKEN", text)
        store.assert_not_called()

    def test_warns_when_env_overrides_store(self):
        with mock.patch.dict(os.environ, {"FIGMA_ACCESS_TOKEN": ENV_TOKEN}, clear=True):
            code, text, _ = self.run_set()
        self.assertEqual(code, 0)
        self.assertIn("takes precedence", text)
        self.assertNotIn(ENV_TOKEN, text)

    def test_check_reports_source_without_value(self):
        with mock.patch.dict(os.environ, {}, clear=True), \
             mock.patch.object(token_store, "backend_name", return_value="macos-keychain"), \
             mock.patch.object(token_store, "read_store", return_value=STORED):
            res = doctor.check_figma_token()
        self.assertTrue(res["ok"])
        self.assertEqual(res["source"], "macos-keychain")
        self.assertNotIn(STORED, str(res))


if __name__ == "__main__":
    unittest.main()
