#!/usr/bin/env python3
"""Environment doctor & one-click installer for the D2C skill.

Checks (and optionally installs inside the skill directory without touching any user project):
  1. Python 3.9+ and Pillow>=10.0 (creates `<skill>/.venv` on --install to avoid PEP 668 conflicts)
  2. Node.js 18+ and Playwright (`npm install` inside `<skill>`)
  3. Browser binary (reuses system Google Chrome via `--channel chrome` when present, else installs Chromium)
  4. Figma token from FIGMA_ACCESS_TOKEN / FIGMA_TOKEN or the system keychain (presence only; never prints it)

Usage:
  python3 scripts/doctor.py                 # check only (exit 0 when ready, 1 when anything is missing)
  python3 scripts/doctor.py --install       # install missing runtime deps inside the skill folder
  python3 scripts/doctor.py --json          # machine-readable report
  python3 scripts/doctor.py --set-token     # save the Figma token in the system keychain (hidden input)
  python3 scripts/doctor.py --clear-token   # remove the saved Figma token
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

SKILL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

from lib import token_store  # noqa: E402  (stdlib only; safe before deps are installed)
from lib.common import SkillError, redact  # noqa: E402

SET_TOKEN_CMD = "python3 <skill>/scripts/doctor.py --set-token"


def _venv_python(skill_dir: Path) -> Path:
    if os.name == "nt":
        return skill_dir / ".venv" / "Scripts" / "python.exe"
    return skill_dir / ".venv" / "bin" / "python"


def _probe_pillow(py_bin: str) -> Optional[str]:
    try:
        done = subprocess.run(
            [py_bin, "-c", "import PIL; print(getattr(PIL, '__version__', 'installed'))"],
            capture_output=True, text=True, timeout=10,
        )
        if done.returncode == 0 and done.stdout.strip():
            return done.stdout.strip().splitlines()[-1]
    except Exception:
        pass
    return None


def check_python_pillow(skill_dir: Path = SKILL_DIR) -> Dict[str, object]:
    """Check Python >= 3.9 and Pillow availability in current interpreter or `<skill>/.venv`."""
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    py_ok = sys.version_info >= (3, 9)
    cur_ver = _probe_pillow(sys.executable)
    venv_py = _venv_python(skill_dir)
    venv_ver = _probe_pillow(str(venv_py)) if venv_py.is_file() else None

    if py_ok and cur_ver:
        return {"ok": True, "python": sys.executable, "pythonVersion": py_ver,
                "pillowVersion": cur_ver, "source": "current"}
    if venv_ver:
        return {"ok": True, "python": str(venv_py), "pythonVersion": py_ver,
                "pillowVersion": venv_ver, "source": "skill-venv"}
    hint = f"run `python3 {skill_dir / 'scripts' / 'doctor.py'} --install` (creates isolated .venv with Pillow)"
    return {"ok": False, "python": sys.executable, "pythonVersion": py_ver,
            "pillowVersion": None, "source": None, "hint": hint}


def _parse_node_major(version_str: str) -> Optional[int]:
    m = re.match(r"v?(\d+)\.", (version_str or "").strip())
    return int(m.group(1)) if m else None


def check_node_playwright(skill_dir: Path = SKILL_DIR, project_dir: Optional[Path] = None) -> Dict[str, object]:
    """Check Node.js >= 18 and whether Playwright is resolvable from skill or project."""
    node = shutil.which("node")
    if not node:
        return {"ok": False, "node": None, "nodeVersion": None, "playwright": None,
                "hint": "install Node.js 18+ first (https://nodejs.org/)"}
    try:
        ver_out = subprocess.run([node, "-v"], capture_output=True, text=True, timeout=5).stdout.strip()
    except Exception:
        ver_out = ""
    major = _parse_node_major(ver_out)
    if major is not None and major < 18:
        return {"ok": False, "node": node, "nodeVersion": ver_out, "playwright": None,
                "hint": f"Node.js {ver_out} is too old; upgrade to Node.js 18+"}

    search_paths = [str(p) for p in (project_dir, skill_dir, Path.cwd()) if p]
    probe_js = (
        "const paths = JSON.parse(process.argv[1]);"
        "for (const name of ['playwright', 'playwright-core', '@playwright/test']) {"
        "  try { const p = require.resolve(name, {paths}); console.log(name + '@' + p); process.exit(0); } catch {}"
        "}"
        "process.exit(1);"
    )
    try:
        done = subprocess.run([node, "-e", probe_js, json.dumps(search_paths)],
                              capture_output=True, text=True, timeout=10)
        if done.returncode == 0 and done.stdout.strip():
            found = done.stdout.strip().splitlines()[-1]
            return {"ok": True, "node": node, "nodeVersion": ver_out, "playwright": found}
    except Exception:
        pass
    return {
        "ok": False, "node": node, "nodeVersion": ver_out, "playwright": None,
        "hint": f"run `python3 {skill_dir / 'scripts' / 'doctor.py'} --install` (or `npm install` in {skill_dir})",
    }


def detect_system_chrome() -> Optional[str]:
    """Return path to an installed system Google Chrome binary if present."""
    system = platform.system().lower()
    candidates: List[str] = []
    if system == "darwin":
        candidates = [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            str(Path.home() / "Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
        ]
    elif system == "windows":
        for env in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            base = os.environ.get(env)
            if base:
                candidates.append(str(Path(base) / "Google/Chrome/Application/chrome.exe"))
    else:
        for cmd in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
            found = shutil.which(cmd)
            if found:
                return found
    for path in candidates:
        if Path(path).is_file():
            return path
    return None


def detect_playwright_chromium() -> Optional[str]:
    """Return a cached Playwright Chromium directory if already downloaded."""
    cache_roots: List[Path] = []
    if os.environ.get("PLAYWRIGHT_BROWSERS_PATH"):
        cache_roots.append(Path(os.environ["PLAYWRIGHT_BROWSERS_PATH"]))
    system = platform.system().lower()
    if system == "darwin":
        cache_roots.append(Path.home() / "Library/Caches/ms-playwright")
    elif system == "windows":
        local_app = os.environ.get("LOCALAPPDATA")
        if local_app:
            cache_roots.append(Path(local_app) / "ms-playwright")
    else:
        cache_roots.append(Path.home() / ".cache/ms-playwright")

    for root in cache_roots:
        if not root.is_dir():
            continue
        for entry in sorted(root.iterdir(), reverse=True):
            if entry.is_dir() and entry.name.startswith("chromium"):
                return str(entry)
    return None


def check_browser(skill_dir: Path = SKILL_DIR) -> Dict[str, object]:
    """Check whether Playwright Chromium or system Google Chrome is ready for measure.py."""
    pw_chromium = detect_playwright_chromium()
    sys_chrome = detect_system_chrome()
    if pw_chromium:
        return {"ok": True, "mode": "playwright-chromium", "path": pw_chromium, "channelArg": None}
    if sys_chrome:
        return {"ok": True, "mode": "system-chrome", "path": sys_chrome, "channelArg": None}
    return {
        "ok": False, "mode": None, "path": None, "channelArg": None,
        "hint": f"run `cd {skill_dir} && npx playwright install chromium` (or install Google Chrome and pass --channel chrome)",
    }


def check_figma_token() -> Dict[str, object]:
    """Check whether a Figma token is available (same lookup as the scripts) without exposing its value."""
    token, source = token_store.resolve_token()
    if token:
        env_var = source.split(":", 1)[1] if source.startswith("env:") else None
        return {"ok": True, "envVar": env_var, "source": source}
    return {
        "ok": False, "envVar": None, "source": "none",
        "hint": f"run `{SET_TOKEN_CMD}` in your own terminal (no restart needed), "
                "or export FIGMA_ACCESS_TOKEN='<your-read-only-token>' and restart the AI assistant session",
    }


def verify_token(token: str) -> str:
    """Call Figma `GET /v1/me` with the token and return the account handle."""
    from lib.figma_api import FigmaClient

    payload = FigmaClient(token).get("/me", cache=False)
    return str(payload.get("handle") or "unknown")


def set_token_interactive(verify: bool = True, stdin=None, getpass_fn=getpass.getpass,
                          verifier=verify_token) -> int:
    """Prompt for the token with hidden input, optionally verify it, and save it to the keychain."""
    stdin = stdin or sys.stdin
    if not stdin.isatty():
        print("ERROR: --set-token needs an interactive terminal. Run it yourself in a terminal window "
              "(or with the `!` prefix in your AI assistant); never paste the token into the chat.")
        return 2
    backend = token_store.backend_name()
    if not backend:
        print("ERROR: no supported system keychain here (macOS Keychain or Linux secret-tool). "
              "Use `export FIGMA_ACCESS_TOKEN=...` in the shell that starts the AI assistant instead.")
        return 2
    try:
        token = token_store.validate_token(getpass_fn("Paste your Figma read-only token (input hidden): "))
        if verify:
            print("checking the token with Figma ...")
            handle = verifier(token)
            print(f"token is valid (Figma account: {handle})")
        token_store.store_token(token)
    except SkillError as error:
        print(f"ERROR {error.code}: {redact(error.message)}")
        if error.hint:
            print(f"hint: {error.hint}")
        if verify and error.code in ("FIGMA_UNREACHABLE", "FIGMA_HTTP_ERROR", "FIGMA_RATE_LIMITED"):
            print("hint: rerun with --no-verify to save the token without checking it online")
        return 1
    print(f"saved to {backend}; Figma scripts can use it now (no restart needed)")
    for name in token_store.ENV_VARS:
        if (os.environ.get(name) or "").strip():
            print(f"note: {name} is set in this shell and takes precedence over the saved token")
            break
    return 0


def clear_token() -> int:
    """Remove the saved token from the system keychain."""
    try:
        removed = token_store.delete_token()
    except SkillError as error:
        print(f"ERROR {error.code}: {error.message}")
        return 1
    print("removed the saved Figma token" if removed else "no saved Figma token found")
    return 0


def run_checks(skill_dir: Path = SKILL_DIR, project_dir: Optional[Path] = None) -> Dict[str, object]:
    """Run all 4 environment checks and return a structured report."""
    checks = {
        "pythonPillow": check_python_pillow(skill_dir),
        "nodePlaywright": check_node_playwright(skill_dir, project_dir),
        "browser": check_browser(skill_dir),
        "figmaToken": check_figma_token(),
    }
    runtime_ok = checks["pythonPillow"]["ok"] and checks["nodePlaywright"]["ok"] and checks["browser"]["ok"]
    all_ok = runtime_ok and checks["figmaToken"]["ok"]
    return {
        "status": "OK" if all_ok else ("RUNTIME_READY" if runtime_ok else "MISSING_DEPS"),
        "skillDir": str(skill_dir),
        "ready": all_ok,
        "runtimeReady": runtime_ok,
        "recommendedPython": checks["pythonPillow"]["python"],
        "browserChannelHint": checks["browser"].get("channelArg"),
        "checks": checks,
    }


def install_missing(skill_dir: Path = SKILL_DIR, force_chromium: bool = False) -> Tuple[List[str], List[str]]:
    """Install missing Pillow (.venv) and Playwright (node_modules) strictly inside `skill_dir`."""
    actions: List[str] = []
    errors: List[str] = []

    py_check = check_python_pillow(skill_dir)
    if not py_check["ok"]:
        venv_dir = skill_dir / ".venv"
        venv_py = _venv_python(skill_dir)
        req_file = skill_dir / "requirements.txt"
        try:
            if not venv_py.is_file():
                actions.append(f"creating isolated Python venv at {venv_dir}")
                subprocess.run([sys.executable, "-m", "venv", str(venv_dir)], check=True)
            actions.append(f"installing Pillow from {req_file.name} into {venv_dir}")
            subprocess.run([str(venv_py), "-m", "pip", "install", "--quiet", "-r", str(req_file)], check=True)
        except Exception as exc:
            errors.append(f"failed to install Pillow into {venv_dir}: {exc}")

    node_check = check_node_playwright(skill_dir)
    npm = shutil.which("npm")
    if not node_check["ok"]:
        if not node_check.get("node") or not npm:
            errors.append("Node.js 18+ and npm are required; install Node.js first then rerun --install")
        else:
            try:
                actions.append(f"running `npm install` inside {skill_dir}")
                subprocess.run([npm, "install", "--no-audit", "--no-fund"], cwd=str(skill_dir), check=True)
            except Exception as exc:
                errors.append(f"failed to run `npm install` in {skill_dir}: {exc}")

    browser_check = check_browser(skill_dir)
    npx = shutil.which("npx")
    need_chromium = force_chromium or not browser_check["ok"]
    if need_chromium:
        if not npx:
            errors.append("npx not found; cannot run `npx playwright install chromium`")
        else:
            try:
                actions.append(f"running `npx playwright install chromium` inside {skill_dir}")
                subprocess.run([npx, "playwright", "install", "chromium"], cwd=str(skill_dir), check=True)
            except Exception as exc:
                errors.append(f"failed to install Playwright Chromium: {exc}")
    elif browser_check.get("mode") == "system-chrome":
        actions.append("skipped Chromium download (system Google Chrome detected; capture.mjs auto-falls back to system Chrome)")

    return actions, errors


def format_report(report: Dict[str, object], actions: Optional[List[str]] = None,
                  errors: Optional[List[str]] = None) -> str:
    """Render a compact human-readable checklist."""
    lines = [f"D2C Environment Doctor — {report['status']} ({report['skillDir']})"]
    if actions:
        lines.append("install actions:")
        lines += [f"  * {a}" for a in actions]
    if errors:
        lines.append("install errors:")
        lines += [f"  ! {e}" for e in errors]
    c = report["checks"]
    py = c["pythonPillow"]
    np = c["nodePlaywright"]
    br = c["browser"]
    tk = c["figmaToken"]

    def mark(ok: bool) -> str:
        return "[OK]" if ok else "[MISSING]"

    lines.append(
        f"  {mark(py['ok'])} Python & Pillow: Python {py['pythonVersion']}, "
        f"Pillow {py['pillowVersion'] or 'not installed'}"
        + (f" ({py['source']}: {py['python']})" if py["ok"] else f" — {py.get('hint')}")
    )
    lines.append(
        f"  {mark(np['ok'])} Node & Playwright: Node {np['nodeVersion'] or 'missing'}, "
        f"Playwright {'ready' if np['ok'] else 'not installed'}"
        + ("" if np["ok"] else f" — {np.get('hint')}")
    )
    lines.append(
        f"  {mark(br['ok'])} Browser: "
        + (f"{br['mode']} ({br['path']})" + (f" [use {br['channelArg']}]" if br.get("channelArg") else "")
           if br["ok"] else str(br.get("hint")))
    )
    lines.append(
        f"  {mark(tk['ok'])} Figma Token: "
        + (f"found ({tk.get('source')})" if tk["ok"] else str(tk.get("hint")))
    )
    if py.get("source") == "skill-venv":
        lines.append(f"tip: run skill scripts with `{py['python']}` (isolated skill venv)")
    return "\n".join(lines)


def parse_args(argv=None):
    """Parse CLI arguments for the environment doctor and installer."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--install", action="store_true",
                        help="install missing Pillow (.venv) and Playwright (node_modules) inside the skill directory")
    parser.add_argument("--force-chromium", action="store_true",
                        help="download Playwright Chromium even if system Google Chrome is already installed")
    parser.add_argument("--project", help="optional target project root to also check for Playwright")
    parser.add_argument("--json", action="store_true", help="output structured JSON")
    parser.add_argument("--set-token", action="store_true",
                        help="save the Figma token in the system keychain (hidden input; run in your own terminal)")
    parser.add_argument("--no-verify", action="store_true",
                        help="with --set-token: skip the online check against Figma GET /v1/me")
    parser.add_argument("--clear-token", action="store_true", help="remove the saved Figma token from the keychain")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    """Run environment checks (and optional installation) and print the report."""
    args = parse_args(argv)
    if args.set_token:
        return set_token_interactive(verify=not args.no_verify)
    if args.clear_token:
        return clear_token()
    project_dir = Path(args.project).resolve() if args.project else None
    actions: List[str] = []
    errors: List[str] = []
    if args.install:
        actions, errors = install_missing(SKILL_DIR, force_chromium=args.force_chromium)
    report = run_checks(SKILL_DIR, project_dir)
    if actions or errors:
        report["installActions"] = actions
        report["installErrors"] = errors
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_report(report, actions=actions, errors=errors))
    return 0 if report["ready"] and not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
