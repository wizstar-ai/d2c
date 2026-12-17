"""Safety floor and small I/O helpers shared by every script.

The only hard stops in this skill live here: credentials never touch disk or logs, and writes never
leave the project root or land in protected locations. Everything else is reported, not blocked.
"""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

WORK_DIR_NAME = ".d2c"
TOKEN_ENV = "FIGMA_ACCESS_TOKEN"

# Never written by this skill, whatever the caller asks for.
FORBIDDEN_DIRS = {".git", "node_modules", ".svn", ".hg"}
FORBIDDEN_FILE_PATTERNS = [
    r"^\.env($|\.)", r"^\.npmrc$", r"^\.netrc$", r"^\.pypirc$", r"^\.yarnrc", r"\.pem$", r"\.key$",
    r"\.p12$", r"\.pfx$", r"\.keystore$", r"^id_rsa", r"^id_ed25519", r"\.secret",
]


class SkillError(Exception):
    """A stop with a stable code, a message and the next thing to try."""

    def __init__(self, code: str, message: str, hint: str = ""):
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint


def fail(error: SkillError) -> int:
    """Print a machine-readable error on stderr and return the exit code."""
    payload = {"status": "ERROR", "code": error.code, "message": redact(error.message)}
    if error.hint:
        payload["hint"] = error.hint
    print(json.dumps(payload, ensure_ascii=False), file=sys.stderr)
    return 2


def run_main(main) -> None:
    """Run a script entry point, turning SkillError into a clean exit."""
    try:
        code = main()
    except SkillError as error:
        code = fail(error)
    except KeyboardInterrupt:
        code = 130
    raise SystemExit(code or 0)


# ---------------------------------------------------------------- credentials

_KNOWN_SECRETS: set = set()


def get_token() -> str:
    """Read the Figma token from FIGMA_ACCESS_TOKEN, FIGMA_TOKEN, or the OS credential store."""
    from .token_store import resolve_token  # local import: token_store imports this module

    token, _source = resolve_token()
    if not token:
        raise SkillError(
            "FIGMA_TOKEN_MISSING",
            f"no Figma token found in {TOKEN_ENV}, FIGMA_TOKEN or the system keychain",
            "Create a personal access token in Figma (Settings > Security) with file read access, then ask "
            "the user to run `python3 <skill>/scripts/doctor.py --set-token` in their own terminal (hidden "
            f"input, no restart needed), or export {TOKEN_ENV}=... . Never ask for the token in chat or write "
            "it into files.",
        )
    if len(token) >= 6:
        _KNOWN_SECRETS.add(token)
    return token


_TOKEN_PATTERNS = [re.compile(r"figd_[A-Za-z0-9_\-]{8,}"), re.compile(r"(X-Figma-Token['\"]?\s*[:=]\s*)\S+", re.I)]


def redact(text: Any) -> str:
    """Remove token values from any text before it is printed or written."""
    out = str(text)
    secrets = set(_KNOWN_SECRETS)
    for name in (TOKEN_ENV, "FIGMA_TOKEN"):
        value = os.environ.get(name, "").strip()
        if len(value) >= 6:
            secrets.add(value)
    for secret in sorted(secrets, key=len, reverse=True):
        out = out.replace(secret, "***")
    out = _TOKEN_PATTERNS[0].sub("figd_***", out)
    out = _TOKEN_PATTERNS[1].sub(r"\1***", out)
    return out


# ---------------------------------------------------------------- paths

def project_root(value: Optional[str] = None) -> Path:
    """The project root every write must stay inside (default: current directory)."""
    root = Path(value or os.getcwd()).expanduser().resolve()
    if not root.is_dir():
        raise SkillError("PROJECT_NOT_FOUND", f"project root does not exist: {root}")
    return root


def safe_path(path: str | os.PathLike, root: Path) -> Path:
    """Resolve a write target and refuse anything outside `root` or in a protected location."""
    raw = Path(path).expanduser()
    candidate = raw if raw.is_absolute() else root / raw
    resolved = candidate.resolve()
    try:
        relative = resolved.relative_to(root)
    except ValueError:
        raise SkillError("UNSAFE_PATH", f"refusing to write outside the project root: {resolved}",
                         f"choose a path inside {root}") from None
    for part in relative.parts:
        if part in FORBIDDEN_DIRS:
            raise SkillError("PROTECTED_PATH", f"refusing to write into a protected directory: {relative}")
    name = resolved.name
    if any(re.search(pattern, name) for pattern in FORBIDDEN_FILE_PATTERNS):
        raise SkillError("PROTECTED_PATH", f"refusing to write a credential-like file: {relative}")
    # A symlink anywhere on the way could point outside; resolve() already followed it, so compare again.
    probe = candidate
    while probe != root and probe != probe.parent:
        if probe.is_symlink():
            target = probe.resolve()
            try:
                target.relative_to(root)
            except ValueError:
                raise SkillError("UNSAFE_PATH", f"symlink leaves the project root: {probe}") from None
        probe = probe.parent
    return resolved


def _resolve_git_exclude(root: Path) -> Optional[Path]:
    """Locate `<git-common-dir>/info/exclude` for both normal repos and git worktrees."""
    probe = root
    while True:
        dot_git = probe / ".git"
        if dot_git.is_dir():
            return dot_git / "info" / "exclude"
        if dot_git.is_file():
            try:
                raw = dot_git.read_text(encoding="utf-8", errors="ignore").strip()
            except OSError:
                return None
            if raw.lower().startswith("gitdir:"):
                gitdir = Path(raw.split(":", 1)[1].strip())
                if not gitdir.is_absolute():
                    gitdir = (probe / gitdir).resolve()
                commondir_file = gitdir / "commondir"
                if commondir_file.is_file():
                    try:
                        rel_common = commondir_file.read_text(encoding="utf-8", errors="ignore").strip()
                        common_dir = (gitdir / rel_common).resolve()
                        return common_dir / "info" / "exclude"
                    except OSError:
                        return gitdir / "info" / "exclude"
                return gitdir / "info" / "exclude"
            return None
        if probe == probe.parent:
            return None
        probe = probe.parent


def _ensure_git_info_exclude(root: Path, entry: str = f"{WORK_DIR_NAME}/") -> bool:
    """Append `entry` to local `.git/info/exclude` without dirtying tracked `.gitignore`."""
    exclude = _resolve_git_exclude(root)
    if exclude is None:
        return False
    try:
        exclude.parent.mkdir(parents=True, exist_ok=True)
        existing = exclude.read_text(encoding="utf-8", errors="ignore") if exclude.exists() else ""
        lines = [line.strip() for line in existing.splitlines()]
        if entry in lines or entry.rstrip("/") in lines:
            return True
        prefix = "" if (not existing or existing.endswith("\n")) else "\n"
        with exclude.open("a", encoding="utf-8") as fh:
            fh.write(f"{prefix}{entry}\n")
        return True
    except OSError:
        return False


def work_dir(root: Path) -> Path:
    """The skill's own cache and output directory inside the project."""
    path = safe_path(WORK_DIR_NAME, root)
    path.mkdir(parents=True, exist_ok=True)
    ignore = path / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n", encoding="utf-8")
    _ensure_git_info_exclude(root)
    return path


# ---------------------------------------------------------------- figma urls

def normalize_node_id(value: str) -> str:
    """Figma URLs write node ids as 1-23; outline.txt prefixes #1:23; the API uses 1:23."""
    value = urllib.parse.unquote(value.strip()).lstrip("#")
    if re.fullmatch(r"[\w]+-[\w]+(;[\w]+-[\w]+)*", value) and ":" not in value:
        value = value.replace("-", ":")
    return value


def parse_figma_url(url: str) -> Tuple[str, Optional[str]]:
    """Return (file_key, node_id) from a Figma design/file/proto URL; branch URLs use the branch key."""
    parsed = urllib.parse.urlparse(url.strip())
    if not parsed.netloc.endswith("figma.com"):
        raise SkillError("FIGMA_URL_INVALID", f"not a Figma URL: {url}",
                         "pass a link such as https://www.figma.com/design/<fileKey>/<name>?node-id=1-23")
    parts = [p for p in parsed.path.split("/") if p]
    file_key = None
    for index, part in enumerate(parts):
        if part in ("design", "file", "proto", "board") and index + 1 < len(parts):
            file_key = parts[index + 1]
            if index + 3 < len(parts) and parts[index + 2] == "branch":
                file_key = parts[index + 3]
            break
    if not file_key:
        raise SkillError("FIGMA_URL_INVALID", f"cannot find a file key in: {url}")
    query = urllib.parse.parse_qs(parsed.query)
    node = query.get("node-id", [None])[0]
    return file_key, normalize_node_id(node) if node else None


def slug(value: str, limit: int = 40) -> str:
    """A filesystem-friendly name fragment."""
    text = re.sub(r"[^A-Za-z0-9\u4e00-\u9fff]+", "-", value or "").strip("-").lower()
    return (text[:limit].strip("-") or "node")


def design_dir_name(file_key: str, node_id: str) -> str:
    return f"{file_key}_{node_id.replace(':', '-').replace(';', '_')}"


# ---------------------------------------------------------------- json

def read_json(path: str | os.PathLike) -> Any:
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(value, ensure_ascii=False, indent=2)
    path.write_text(redact(text) + "\n", encoding="utf-8")


def append_log(root: Path, record: Dict[str, Any]) -> None:
    """Append one line to the project's measurement log; history only, nothing reads it to block."""
    log = work_dir(root) / "log.jsonl"
    entry = {"at": now(), **record}
    with open(log, "a", encoding="utf-8") as handle:
        handle.write(redact(json.dumps(entry, ensure_ascii=False)) + "\n")


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")


def ensure_pillow_or_reexec(skill_dir: Path | None = None, allow_reexec: bool = True) -> bool:
    """Ensure Pillow is importable; auto-reexec into `<skill>/.venv` if available, else raise PILLOW_MISSING."""
    try:
        import PIL  # noqa: F401
        return True
    except ImportError:
        pass
    sdir = skill_dir or Path(__file__).resolve().parent.parent.parent
    venv_py = (sdir / ".venv" / "Scripts" / "python.exe") if os.name == "nt" else (sdir / ".venv" / "bin" / "python")
    if (
        allow_reexec
        and venv_py.is_file()
        and os.environ.get("DESIGN_RESTORE_VENV_REEXEC") != "1"
        and Path(sys.executable).resolve() != venv_py.resolve()
        and sys.argv
        and Path(sys.argv[0]).is_file()
    ):
        os.environ["DESIGN_RESTORE_VENV_REEXEC"] = "1"
        os.execv(str(venv_py), [str(venv_py), *sys.argv])
    raise SkillError(
        "PILLOW_MISSING",
        "Pillow (PIL) is not installed in the current Python environment",
        f"run `python3 {sdir / 'scripts' / 'doctor.py'} --install` (creates isolated .venv inside the skill folder)",
    )
