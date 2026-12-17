"""Figma token lookup: environment variables first, then the OS credential store.

The token is kept in the system keychain (macOS `security`) or Secret Service (Linux `secret-tool`),
never in a plain file. It is passed to those tools on stdin only, never as a command-line argument.
The keychain entry name matches the one documented in README (service `figma-access-token`, account `$USER`).
"""
from __future__ import annotations

import getpass
import os
import re
import shutil
import subprocess
import sys
from typing import Callable, List, Optional, Tuple

from .common import SkillError

SERVICE = "figma-access-token"
ENV_VARS = ("FIGMA_ACCESS_TOKEN", "FIGMA_TOKEN")
TIMEOUT = 5
MACOS = "macos-keychain"
LINUX = "linux-secret-service"
_VALID_TOKEN = re.compile(r"^[A-Za-z0-9_\-]{20,256}$")
_VALID_ACCOUNT = re.compile(r"^[A-Za-z0-9._@\-]{1,128}$")


def backend_name(platform: Optional[str] = None,
                 which: Callable[[str], Optional[str]] = shutil.which) -> Optional[str]:
    """Return the credential store available on this machine, or None."""
    platform = platform or sys.platform
    if platform == "darwin" and which("security"):
        return MACOS
    if platform.startswith("linux") and which("secret-tool"):
        return LINUX
    return None


def _account() -> str:
    """Keychain account name (the login user), validated so it is safe to quote."""
    try:
        name = os.environ.get("USER") or getpass.getuser()
    except Exception:  # noqa: BLE001 - getuser raises various errors when no user info exists
        name = ""
    if not _VALID_ACCOUNT.match(name or ""):
        raise SkillError("TOKEN_STORE_UNAVAILABLE", "cannot determine a safe keychain account name",
                         "export FIGMA_ACCESS_TOKEN=... in the shell instead")
    return name


def _run(cmd: List[str], input: Optional[str] = None) -> Optional[subprocess.CompletedProcess]:
    """Run a credential-store command; return None when it cannot run or times out."""
    try:
        return subprocess.run(cmd, input=input, capture_output=True, text=True, timeout=TIMEOUT)
    except (OSError, subprocess.SubprocessError):
        return None


def read_store() -> Optional[str]:
    """Read the token from the credential store; any failure means 'not found'."""
    backend = backend_name()
    if not backend:
        return None
    try:
        account = _account()
    except SkillError:
        return None
    if backend == MACOS:
        cmd = ["security", "find-generic-password", "-a", account, "-s", SERVICE, "-w"]
    else:
        cmd = ["secret-tool", "lookup", "service", SERVICE, "account", account]
    result = _run(cmd)
    if result is None or result.returncode != 0:
        return None
    token = (result.stdout or "").strip()
    return token or None


def resolve_token() -> Tuple[Optional[str], str]:
    """Return (token, source). Order: FIGMA_ACCESS_TOKEN, FIGMA_TOKEN, credential store."""
    for name in ENV_VARS:
        value = (os.environ.get(name) or "").strip()
        if value:
            return value, f"env:{name}"
    token = read_store()
    if token:
        return token, backend_name() or "credential-store"
    return None, "none"


def validate_token(token: str) -> str:
    """Strip whitespace and reject anything that does not look like a Figma token."""
    value = (token or "").strip()
    if not _VALID_TOKEN.match(value):
        raise SkillError("TOKEN_INVALID", "the pasted value does not look like a Figma personal access token",
                         "copy the whole figd_... token from Figma Settings > Security and try again")
    return value


def store_token(token: str) -> str:
    """Save the token in the credential store, verify by reading it back, and return the backend name."""
    value = validate_token(token)
    backend = backend_name()
    if not backend:
        raise SkillError("TOKEN_STORE_UNAVAILABLE", "no supported credential store on this machine",
                         "export FIGMA_ACCESS_TOKEN=... in the shell that starts the AI assistant")
    account = _account()
    if backend == MACOS:
        script = f'add-generic-password -U -a "{account}" -s "{SERVICE}" -l "Figma access token" -w "{value}"\n'
        _run(["security", "-i"], input=script)
    else:
        _run(["secret-tool", "store", "--label=Figma access token (d2c)",
              "service", SERVICE, "account", account], input=value)
    if read_store() != value:
        raise SkillError("TOKEN_STORE_FAILED", f"could not save the token to {backend}",
                         "allow access if a keychain prompt appeared and rerun, "
                         "or export FIGMA_ACCESS_TOKEN=... instead")
    return backend


def delete_token() -> bool:
    """Remove the token from the credential store; True when an entry was deleted."""
    backend = backend_name()
    if not backend:
        return False
    account = _account()
    if backend == MACOS:
        cmd = ["security", "delete-generic-password", "-a", account, "-s", SERVICE]
    else:
        cmd = ["secret-tool", "clear", "service", SERVICE, "account", account]
    result = _run(cmd)
    return bool(result is not None and result.returncode == 0)
