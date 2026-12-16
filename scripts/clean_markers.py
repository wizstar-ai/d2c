#!/usr/bin/env python3
"""Remove data-figma-node markers from source files (and optionally `.design-to-code/`) before delivery.

Dry run by default: lists what would change. Pass --apply to edit files, and
--clean-artifacts to also remove the local `.design-to-code/` cache/report directory.

Usage:
  python scripts/clean_markers.py [project-root]                          # preview
  python scripts/clean_markers.py [project-root] --apply                  # remove data-figma-node only
  python scripts/clean_markers.py [project-root] --apply --clean-artifacts # remove markers + .design-to-code/
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from lib.common import WORK_DIR_NAME, project_root, run_main, safe_path  # noqa: E402

EXTENSIONS = {".tsx", ".jsx", ".js", ".ts", ".vue", ".html", ".svelte", ".astro"}
SKIP = {"node_modules", ".git", "dist", "build", ".next", ".nuxt", "coverage", ".design-to-code"}
# data-figma-node="1:2" | data-figma-node-id="1:2" | :data-figma-node="'1:2'" (+ JSX brace forms)
MARKER = re.compile(
    r"""\s+:?data-figma-node(?:-id)?\s*=\s*(?:"[^"]*"|'[^']*'|\{\s*(?:"[^"]*"|'[^']*'|`[^`]*`)\s*\})""")


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("root", nargs="?", help="project root (default: current directory)")
    parser.add_argument("--apply", action="store_true", help="edit the files (and delete artifacts if --clean-artifacts)")
    parser.add_argument("--clean-artifacts", action="store_true",
                        help="also remove the local .design-to-code/ cache and measurement report directory")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    root = project_root(args.root)
    changed, total = [], 0
    for current, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP and not d.startswith(".")]
        for name in files:
            path = Path(current) / name
            if path.suffix not in EXTENSIONS:
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            new, count = MARKER.subn("", text)
            if count:
                total += count
                changed.append({"file": str(path.relative_to(root)), "markers": count})
                if args.apply:
                    safe_path(path, root).write_text(new, encoding="utf-8")

    artifacts_dir = root / WORK_DIR_NAME
    artifacts_exists = artifacts_dir.exists() and not artifacts_dir.is_symlink()
    artifacts_cleaned = False
    if args.clean_artifacts and args.apply and artifacts_exists:
        target = safe_path(WORK_DIR_NAME, root)
        if target.is_dir() and not target.is_symlink():
            shutil.rmtree(target)
            artifacts_cleaned = True

    result = {
        "status": "OK",
        "applied": args.apply,
        "markers": total,
        "files": changed,
        "cleanArtifacts": args.clean_artifacts,
        "artifactsPath": WORK_DIR_NAME if artifacts_exists else None,
        "artifactsCleaned": artifacts_cleaned,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    run_main(main)
