#!/usr/bin/env python3
"""Describe a front-end project: framework, UI and icon libraries, styling, tokens and how to start it.

Read-only. Installs nothing and changes nothing in the project.

Usage:
  python scripts/detect_project.py [project-root] [--package apps/web]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from lib.common import SkillError, project_root, read_json, run_main, work_dir, write_json  # noqa: E402
from lib.component_discovery import discover_ui_libraries  # noqa: E402

STYLING = {
    "tailwindcss": "Tailwind CSS", "sass": "Sass", "sass-embedded": "Sass", "less": "Less",
    "styled-components": "styled-components", "@emotion/react": "Emotion", "@emotion/styled": "Emotion",
    "@vanilla-extract/css": "vanilla-extract", "unocss": "UnoCSS", "@pandacss/dev": "Panda CSS",
}
SKIP_DIRS = {"node_modules", ".git", "dist", "build", ".next", ".nuxt", "coverage", ".d2c", "out"}
STYLE_EXT = {".css", ".scss", ".sass", ".less"}
CODE_EXT = {".tsx", ".jsx", ".vue", ".ts", ".js"}
COMP_EXT = {".tsx", ".jsx", ".vue"}
VAR_RE = re.compile(r"(--[A-Za-z0-9_-]+)\s*:\s*([^;}{]+);")
MEDIA_BP_RE = re.compile(r"@media\b[^{]*?\b(?:min|max)-width\s*:\s*(\d{3,4})px", re.I)
CONTAINER_Q_RE = re.compile(r"@container\b", re.I)
TW_SCREENS_RE = re.compile(r"screens\s*:\s*\{([^}]*)\}", re.S)
SHELL_FILE_RE = re.compile(
    r"(?:^|/)(?:layouts?|shell)/|(?:Layout|AppShell|PageContainer|DashboardLayout|BasicLayout|MainLayout)"
    r"(?:\.module)?\.(?:tsx|jsx|vue|css|scss|sass|less)$"
)
MIN_W_RE = re.compile(r"\bmin-width\s*:\s*(\d{3,4})px\b", re.I)
MAX_W_RE = re.compile(r"\bmax-width\s*:\s*(\d{3,4})px\b", re.I)
CENTER_MARGIN_RE = re.compile(r"\bmargin(?:-inline)?\s*:\s*(?:0|\d+px)\s+auto\b", re.I)
TW_MX_AUTO_RE = re.compile(r"\bmx-auto\b")
TW_MAX_W_RE = re.compile(r"\bmax-w-(?:\[(\d{3,4})px\]|(4xl|5xl|6xl|7xl|screen-lg|screen-xl|screen-2xl))\b")
TW_MAX_W_PX = {
    "4xl": 896, "5xl": 1024, "6xl": 1152, "7xl": 1280,
    "screen-lg": 1024, "screen-xl": 1280, "screen-2xl": 1536,
}
FILL_FLOW_RE = re.compile(
    r"(?:\bflex\s*:\s*1\b|\bflex-grow\s*:\s*1\b|\bwidth\s*:\s*100%\b|\brepeat\(\s*\d+\s*,\s*(?:minmax\(\s*0\s*,\s*)?1fr\b)",
    re.I,
)
SIDER_W_RE = re.compile(r"(?:sider|sidebar|aside|nav)[^{]{0,60}\{[^}]{0,240}?\bwidth\s*:\s*(\d{2,3})px\b", re.I | re.S)
PAGE_STYLE_RE = re.compile(r"(?:^|/)(?:pages?|views?|routes?|screens?|features?)/", re.I)
SHARED_COMP_DIR_RE = re.compile(r"^(?:src/|app/)?(?:(?:common|shared)/)?(?:components?|ui|widgets)/")
WORKSPACE_UI_NAME_RE = re.compile(r"(?:^|/|-)(?:ui|components?|design|icons?|widgets?)(?:-|$)", re.I)
TEST_OR_STORY_RE = re.compile(r"\.(?:test|spec|stories|story)\.[^.]+$", re.I)
NOISE_DIRS = {"__tests__", "__mocks__", "stories", "examples", "demo", "demos"}
BARREL_PARENTS = {"components", "component", "ui", "widgets", "src", "common", "shared", "packages"}
NOISE_STEMS = {
    "types", "type", "mock", "mocks", "utils", "util", "helper", "helpers",
    "constants", "const", "config", "hooks", "hook", "context", "store",
    "api", "schema", "styles", "style", "env",
}
MAX_FILES = 4000
MAX_PROPS = 12


def _to_pascal(raw: str) -> str:
    if not raw:
        return ""
    if raw[0].isupper() and "-" not in raw and "_" not in raw:
        return raw
    return "".join(part[:1].upper() + part[1:] for part in re.split(r"[-_]+", raw) if part)


def _strip_comments(text: str) -> str:
    text = re.sub(r"/\*[\s\S]*?\*/", "", text)
    return "\n".join(line.split("//", 1)[0] for line in text.splitlines())


def _extract_brace_body(text: str, open_idx: int) -> str:
    depth = 0
    for idx in range(open_idx, len(text)):
        ch = text[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[open_idx + 1:idx]
    return text[open_idx + 1:]


def _top_level_object_keys(body: str) -> list[str]:
    keys: list[str] = []
    depth = 0
    token_buf: list[str] = []
    prev = ""
    for ch in body:
        if ch in "{[(<":
            depth += 1
            token_buf.append(" ")
        elif ch in "}])>" and not (ch == ">" and prev == "="):
            depth = max(0, depth - 1)
            token_buf.append(" ")
        elif depth == 0:
            token_buf.append(ch)
        prev = ch
    top = "".join(token_buf)
    for chunk in re.split(r"[;,\n]", top):
        m = re.match(r"^\s*(?:readonly\s+)?['\"]?([A-Za-z_$][A-Za-z0-9_$]*)['\"]?\s*\??\s*:", chunk)
        if m:
            name = m.group(1)
            if name not in keys:
                keys.append(name)
                if len(keys) >= MAX_PROPS:
                    break
    return keys


def _split_top_level(text: str, seps: str) -> list[str]:
    """Split raw text on separator chars that sit outside (), [], {}, <> (ignoring the '>' of '=>')."""
    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    prev = ""
    for ch in text:
        if ch in "{[(<":
            depth += 1
        elif ch in "}])>" and not (ch == ">" and prev == "="):
            depth = max(0, depth - 1)
        if depth == 0 and ch in seps:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
        prev = ch
    parts.append("".join(buf))
    return parts


def _top_level_object_entries(body: str) -> dict[str, str]:
    """{prop: compact type text} for a TS object type body; keeps unions/enums so variants can be matched."""
    entries: dict[str, str] = {}
    last = None
    for chunk in _split_top_level(body, ";,\n"):
        text = chunk.strip()
        if not text:
            continue
        m = re.match(r"^(?:readonly\s+)?['\"]?([A-Za-z_$][A-Za-z0-9_$]*)['\"]?\s*\??\s*:(.*)$", text, re.S)
        if m:
            if len(entries) >= MAX_PROPS and m.group(1) not in entries:
                last = None
                continue
            last = m.group(1)
            entries[last] = m.group(2)
        elif last and text.startswith(("|", "&")):
            entries[last] = f"{entries[last]} {text}"
    return {k: " ".join(v.split())[:160] for k, v in entries.items() if " ".join(v.split())}


def _react_prop_types(text: str, comp_name: str) -> tuple[dict[str, str], list[str]]:
    """Prop type texts and inherited bases (`extends A, B` / `= A & {`) of a React component's Props type."""
    clean = _strip_comments(text)
    for pat in (rf"\b(?:interface|type)\s+{re.escape(comp_name)}Props\b[^{{]*\{{",
                r"\b(?:interface|type)\s+[A-Z][A-Za-z0-9_]*Props\b[^{]*\{"):
        m = re.search(pat, clean)
        if not m:
            continue
        types = _top_level_object_entries(_extract_brace_body(clean, m.end() - 1))
        header = m.group(0)[:-1]
        bases: list[str] = []
        ext = re.search(r"\bextends\b(.*)$", header, re.S)
        if ext:
            bases = [b.strip() for b in _split_top_level(ext.group(1), ",") if b.strip()]
        else:
            alias = re.search(r"=\s*(.*?)&\s*$", header, re.S)
            if alias:
                bases = [b.strip() for b in _split_top_level(alias.group(1), "&") if b.strip()]
        if types or bases:
            return types, bases[:6]
    return {}, []


def _vue_prop_types(text: str) -> dict[str, str]:
    clean = _strip_comments(text)
    m_lit = re.search(r"defineProps\s*<\s*\{", clean)
    if m_lit:
        return _top_level_object_entries(_extract_brace_body(clean, m_lit.end() - 1))
    m_ref = re.search(r"defineProps\s*<\s*([A-Z][A-Za-z0-9_]*)\s*>", clean)
    if m_ref:
        m_iface = re.search(rf"\b(?:interface|type)\s+{re.escape(m_ref.group(1))}\b[^{{]*\{{", clean)
        if m_iface:
            return _top_level_object_entries(_extract_brace_body(clean, m_iface.end() - 1))
    return {}


def _extract_react_props(text: str, comp_name: str) -> list[str]:
    clean = _strip_comments(text)
    patterns = [
        rf"\b(?:interface|type)\s+{re.escape(comp_name)}Props\b[^{{]*\{{",
        r"\b(?:interface|type)\s+[A-Z][A-Za-z0-9_]*Props\b[^{]*\{",
    ]
    for pat in patterns:
        m = re.search(pat, clean)
        if m:
            props = _top_level_object_keys(_extract_brace_body(clean, m.end() - 1))
            if props:
                return props
    sig = re.search(
        rf"(?:function\s+{re.escape(comp_name)}|const\s+{re.escape(comp_name)}\b[^=]*=)"
        r"\s*(?:<[^>]*>)?\s*\(\s*\{([^}:]+)\}",
        clean,
    )
    if sig:
        out: list[str] = []
        for part in sig.group(1).split(","):
            part = part.strip()
            if not part or part.startswith("..."):
                continue
            ident = re.match(r"^([A-Za-z_$][A-Za-z0-9_$]*)", part)
            if ident and ident.group(1) not in out:
                out.append(ident.group(1))
                if len(out) >= MAX_PROPS:
                    break
        return out
    return []


def _extract_vue_props_and_slots(text: str) -> tuple[list[str], list[str]]:
    clean = _strip_comments(text)
    props: list[str] = []
    m_type_lit = re.search(r"defineProps\s*<\s*\{", clean)
    if m_type_lit:
        props = _top_level_object_keys(_extract_brace_body(clean, m_type_lit.end() - 1))
    if not props:
        m_type_ref = re.search(r"defineProps\s*<\s*([A-Z][A-Za-z0-9_]*)\s*>", clean)
        if m_type_ref:
            ref_name = m_type_ref.group(1)
            m_iface = re.search(rf"\b(?:interface|type)\s+{re.escape(ref_name)}\b[^{{]*\{{", clean)
            if m_iface:
                props = _top_level_object_keys(_extract_brace_body(clean, m_iface.end() - 1))
    if not props:
        m_arr = re.search(r"defineProps\s*\(\s*\[([^\]]*)\]\s*\)", clean)
        if m_arr:
            for item in re.findall(r"['\"]([A-Za-z_$][A-Za-z0-9_$-]*)['\"]", m_arr.group(1)):
                if item not in props:
                    props.append(item)
                    if len(props) >= MAX_PROPS:
                        break
    if not props:
        m_obj = re.search(r"(?:defineProps\s*\(\s*\{|\bprops\s*:\s*\{)", clean)
        if m_obj:
            props = _top_level_object_keys(_extract_brace_body(clean, m_obj.end() - 1))

    slots: list[str] = []
    tmpl_match = re.search(r"<template\b[^>]*>([\s\S]*)</template>", text, re.I)
    tmpl = tmpl_match.group(1) if tmpl_match else text
    for attrs in re.findall(r"<slot\b([^>]*)>", tmpl, re.I):
        if re.search(r":name\s*=", attrs):
            continue
        m_name = re.search(r"\bname\s*=\s*['\"]([^'\"]+)['\"]", attrs)
        slot_name = m_name.group(1).strip() if m_name else "default"
        if slot_name and slot_name not in slots:
            slots.append(slot_name)
    return props, slots


def _infer_component_name(path: Path, text: str) -> str | None:
    if path.suffix not in COMP_EXT or path.name.endswith(".d.ts") or TEST_OR_STORY_RE.search(path.name):
        return None
    stem = path.stem
    if stem.lower() in NOISE_STEMS:
        return None
    if stem.startswith("use") and len(stem) > 3 and stem[3].isupper():
        return None
    if stem.lower() == "index":
        parent = path.parent.name
        if not parent or parent.lower() in BARREL_PARENTS or parent.lower() in NOISE_STEMS:
            return None
        return _to_pascal(parent)
    if path.suffix == ".vue":
        return _to_pascal(stem)
    if stem[0].isupper():
        return stem
    candidate = _to_pascal(stem)
    if candidate and re.search(rf"\bexport\s+(?:default\s+)?(?:const|function)\s+{re.escape(candidate)}\b", text):
        return candidate
    return None


def _scan_components_in_dir(scan_base: Path, root: Path, *, shared_only: bool, package_name: str | None = None) -> list[dict]:
    merged: dict[tuple[str, str], dict] = {}
    order: list[tuple[str, str]] = []
    for path in sorted(walk_files(scan_base)):
        if path.suffix not in COMP_EXT:
            continue
        rel_base = path.relative_to(scan_base).as_posix()
        parts = set(Path(rel_base).parts[:-1])
        if parts & NOISE_DIRS:
            continue
        if shared_only and not SHARED_COMP_DIR_RE.search(rel_base):
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")[:120_000]
        except OSError:
            continue
        comp_name = _infer_component_name(path, text)
        if not comp_name:
            continue
        if path.suffix == ".vue":
            props, slots = _extract_vue_props_and_slots(text)
            prop_types, bases = _vue_prop_types(text), []
        else:
            props, slots = _extract_react_props(text, comp_name), []
            prop_types, bases = _react_prop_types(text, comp_name)
        rel_root = path.relative_to(root).as_posix()
        is_index = path.stem.lower() == "index"
        merge_key = (path.parent.relative_to(root).as_posix(), comp_name)
        if merge_key not in merged:
            entry: dict = {"name": comp_name, "file": rel_root}
            if package_name:
                entry["package"] = package_name
            entry["props"] = list(props)
            if prop_types:
                entry["propTypes"] = dict(prop_types)
            if bases:
                entry["extends"] = list(bases)
            if slots:
                entry["slots"] = list(slots)
            merged[merge_key] = entry
            order.append(merge_key)
        else:
            entry = merged[merge_key]
            if is_index:
                entry["file"] = rel_root
            for p in props:
                if p not in entry["props"] and len(entry["props"]) < MAX_PROPS:
                    entry["props"].append(p)
            for p, t in prop_types.items():
                entry.setdefault("propTypes", {}).setdefault(p, t)
            for b in bases:
                if b not in entry.setdefault("extends", []):
                    entry["extends"].append(b)
            if slots:
                cur_slots = entry.setdefault("slots", [])
                for s in slots:
                    if s not in cur_slots:
                        cur_slots.append(s)
    return [merged[k] for k in order]


def _discover_workspace_packages(root: Path, base: Path) -> dict[str, tuple[Path, dict]]:
    found: dict[str, tuple[Path, dict]] = {}
    for pattern in ("*/package.json", "*/*/package.json"):
        for mf in sorted(root.glob(pattern)):
            pkg_dir = mf.parent.resolve()
            if pkg_dir in (root.resolve(), base.resolve()):
                continue
            rel_parts = pkg_dir.relative_to(root.resolve()).parts
            if any(p in SKIP_DIRS or p.startswith(".") for p in rel_parts):
                continue
            try:
                data = read_json(mf)
            except Exception:
                continue
            name = data.get("name")
            if isinstance(name, str) and name and name not in found:
                found[name] = (pkg_dir, data)
    return found


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("root", nargs="?", help="project root (default: current directory)")
    parser.add_argument("--package", help="sub-package of a monorepo, relative to the root")
    return parser.parse_args(argv)


def version(deps, name):
    value = deps.get(name)
    return value if isinstance(value, str) else None


def major(spec):
    match = re.search(r"(\d+)", spec or "")
    return int(match.group(1)) if match else None


def walk_files(base: Path):
    count = 0
    for current, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
        for name in files:
            count += 1
            if count > MAX_FILES:
                return
            yield Path(current) / name


def detect(base: Path, root: Path) -> dict:
    manifest_path = base / "package.json"
    if not manifest_path.exists():
        raise SkillError("PACKAGE_JSON_MISSING", f"no package.json in {base}",
                         "point at the front-end package (use --package for a monorepo)")
    pkg = read_json(manifest_path)
    deps = {**(pkg.get("devDependencies") or {}), **(pkg.get("dependencies") or {})}
    if base != root and (root / "package.json").exists():
        # Monorepo: tooling is often hoisted to the workspace root; the package's own versions win.
        top = read_json(root / "package.json")
        deps = {**(top.get("devDependencies") or {}), **(top.get("dependencies") or {}), **deps}

    framework, notes = None, []
    if "react" in deps:
        framework = {"name": "react", "version": version(deps, "react")}
    if "vue" in deps:
        vue_major = major(version(deps, "vue"))
        framework = {"name": "vue", "version": version(deps, "vue")}
        if vue_major == 2:
            notes.append("Vue 2 is not a supported target of this skill; results may need manual adjustment")
    meta = [name for name, key in (("Next.js", "next"), ("Nuxt", "nuxt"), ("Vite", "vite"), ("Remix", "@remix-run/react"),
                                   ("Umi", "umi"), ("Create React App", "react-scripts"), ("Webpack", "webpack"))
            if key in deps]
    if not framework:
        notes.append("neither react nor vue found in package.json")

    styling = sorted({n for p, n in STYLING.items() if p in deps})
    workspace_ui_entries: list[dict] = []
    if (base / "components.json").exists():
        workspace_ui_entries.append({
            "package": "shadcn/ui",
            "name": "shadcn/ui (copied components)",
            "version": None,
            "role": "copied-primitives",
        })

    app_local_components = _scan_components_in_dir(base, root, shared_only=True)
    workspace_components: list[dict] = []
    ws_packages = _discover_workspace_packages(root, base)
    seen_ws = {item["package"] for item in workspace_ui_entries}
    for dep_name, dep_spec in deps.items():
        ws_entry = ws_packages.get(dep_name)
        if not ws_entry and isinstance(dep_spec, str) and dep_spec.startswith(("file:", "link:")):
            target = (base / dep_spec.split(":", 1)[1]).resolve()
            if (target / "package.json").exists() and target.is_relative_to(root.resolve()):
                try:
                    ws_entry = (target, read_json(target / "package.json"))
                except Exception:
                    ws_entry = None
        if not ws_entry:
            continue
        ws_dir, ws_pkg = ws_entry
        ws_comps = _scan_components_in_dir(ws_dir, root, shared_only=False, package_name=dep_name)
        if ws_comps or WORKSPACE_UI_NAME_RE.search(dep_name):
            if dep_name not in seen_ws:
                workspace_ui_entries.append({
                    "package": dep_name,
                    "name": f"{dep_name} (workspace)",
                    "version": ws_pkg.get("version") or version(deps, dep_name),
                    "role": "workspace-wrapper",
                })
                seen_ws.add(dep_name)
            workspace_components.extend(ws_comps)
    # Whitelist-free discovery across source imports, node_modules `.d.ts` exports, rule files & workspaces.
    control_usage: dict = {}
    ui, icons = discover_ui_libraries(root, base, deps, ws_packages, workspace_ui_entries, control_usage)
    # Prioritize workspace UI package primitives ahead of app-level widgets so brief[:40] exposes them first.
    local_components = workspace_components + app_local_components

    css_vars, css_modules, components, tailwind_config, theme_files = {}, 0, [], None, []
    breakpoints: set[int] = set()
    has_container_queries = False
    layout_shells: list[dict] = []
    fill_evidence: list[str] = []
    capped_candidates: list[tuple[int, str, bool]] = []  # (max_w, file, is_shell)
    stepped_evidence: list[str] = []
    sider_widths: list[int] = []
    for path in walk_files(base):
        rel = path.relative_to(root).as_posix()
        is_shell = bool(SHELL_FILE_RE.search(rel)) and not TEST_OR_STORY_RE.search(path.name)
        is_page = bool(PAGE_STYLE_RE.search(rel)) and not TEST_OR_STORY_RE.search(path.name)
        if path.name.startswith("tailwind.config"):
            tailwind_config = rel
            try:
                tw_text = path.read_text(encoding="utf-8", errors="ignore")[:80_000]
                for block in TW_SCREENS_RE.findall(tw_text):
                    for px_str in re.findall(r"['\"](\d{3,4})px['\"]", block):
                        val = int(px_str)
                        if 320 <= val <= 3840:
                            breakpoints.add(val)
                if re.search(r"\bcontainer\s*:\s*\{", tw_text):
                    stepped_evidence.append(rel)
            except OSError:
                pass
        if path.suffix in STYLE_EXT:
            if ".module." in path.name:
                css_modules += 1
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")[:200_000]
            except OSError:
                continue
            for name, value in VAR_RE.findall(text):
                if len(css_vars) < 300 and name not in css_vars:
                    css_vars[name] = {"value": value.strip()[:80], "file": rel}
            file_bps = set()
            for bp_str in MEDIA_BP_RE.findall(text):
                bp_val = int(bp_str)
                if 320 <= bp_val <= 3840:
                    breakpoints.add(bp_val)
                    file_bps.add(bp_val)
            if not has_container_queries and CONTAINER_Q_RE.search(text):
                has_container_queries = True
            max_vals = [int(v) for v in MAX_W_RE.findall(text) if 640 <= int(v) <= 2560]
            capped_vals = [v for v in max_vals if v <= 1680]
            has_center = bool(CENTER_MARGIN_RE.search(text))
            if len(file_bps) >= 2 and len(set(capped_vals)) >= 2 and (is_shell or is_page):
                if rel not in stepped_evidence:
                    stepped_evidence.append(rel)
            elif capped_vals and has_center and (is_shell or is_page):
                capped_candidates.append((max(capped_vals), rel, is_shell))
            elif (is_shell or is_page) and FILL_FLOW_RE.search(text) and not (capped_vals and has_center):
                if rel not in fill_evidence:
                    fill_evidence.append(rel)
            if is_shell:
                for sw in SIDER_W_RE.findall(text):
                    sw_i = int(sw)
                    if 48 <= sw_i <= 360:
                        sider_widths.append(sw_i)
            if is_shell and len(layout_shells) < 16:
                shell_entry: dict = {"file": rel}
                m_min = MIN_W_RE.search(text)
                m_max = MAX_W_RE.search(text)
                if m_min:
                    shell_entry["minWidth"] = f"{m_min.group(1)}px"
                if m_max:
                    shell_entry["maxWidth"] = f"{m_max.group(1)}px"
                layout_shells.append(shell_entry)
        elif (is_shell or is_page) and path.suffix in COMP_EXT:
            try:
                s_txt = path.read_text(encoding="utf-8", errors="ignore")[:80_000]
                m_min = MIN_W_RE.search(s_txt)
                m_max = MAX_W_RE.search(s_txt)
                tw_max_vals = [
                    int(m.group(1)) if m.group(1) else TW_MAX_W_PX[m.group(2)]
                    for m in TW_MAX_W_RE.finditer(s_txt)
                ]
                tw_max_vals = [v for v in tw_max_vals if 640 <= v <= 1680]
                max_vals = [int(v) for v in MAX_W_RE.findall(s_txt) if 640 <= int(v) <= 1680] + tw_max_vals
                has_center = bool(CENTER_MARGIN_RE.search(s_txt) or TW_MX_AUTO_RE.search(s_txt))
                if max_vals and has_center:
                    capped_candidates.append((max(max_vals), rel, is_shell))
                elif is_shell and (FILL_FLOW_RE.search(s_txt) or re.search(r"\bflex-1\b|\bw-full\b", s_txt)):
                    if rel not in fill_evidence:
                        fill_evidence.append(rel)
                if path.suffix == ".vue":
                    for bp_str in MEDIA_BP_RE.findall(s_txt):
                        bp_val = int(bp_str)
                        if 320 <= bp_val <= 3840:
                            breakpoints.add(bp_val)
                if is_shell and len(layout_shells) < 16:
                    shell_entry = {"file": rel}
                    if m_min:
                        shell_entry["minWidth"] = f"{m_min.group(1)}px"
                    if m_max:
                        shell_entry["maxWidth"] = f"{m_max.group(1)}px"
                    elif tw_max_vals:
                        shell_entry["maxWidth"] = f"{max(tw_max_vals)}px"
                    layout_shells.append(shell_entry)
            except OSError:
                pass
        if path.suffix in CODE_EXT and re.search(r"(^|/)(components?|ui|widgets)/", rel) and len(components) < 80:
            components.append(rel)
        if re.search(r"(theme|tokens?|variables)\.(ts|js|json|css|scss|less)$", path.name, re.I) and len(theme_files) < 20:
            theme_files.append(rel)
    if css_modules:
        styling.append("CSS Modules")

    adaptation_decl = None
    declared_strategy = None
    for cand in (root / ".d2c" / "layout-adaptation.json", root / "design-cache" / "layout-adaptation.json"):
        if cand.is_file():
            adaptation_decl = cand.relative_to(root).as_posix()
            try:
                declared_strategy = ((read_json(cand).get("default") or {}).get("strategy"))
            except Exception:
                declared_strategy = None
            break

    detected_strategy = declared_strategy
    detected_max_w = None
    strategy_evidence: list[str] = []
    if not detected_strategy:
        shell_capped = [c for c in capped_candidates if c[2]]
        if stepped_evidence:
            detected_strategy = "stepped"
            strategy_evidence = stepped_evidence[:4]
        elif shell_capped and not fill_evidence:
            detected_strategy = "capped"
            detected_max_w = shell_capped[0][0]
            strategy_evidence = [c[1] for c in shell_capped[:4]]
        elif fill_evidence:
            detected_strategy = "fill"
            strategy_evidence = fill_evidence[:4]
        elif capped_candidates:
            detected_strategy = "capped"
            detected_max_w = capped_candidates[0][0]
            strategy_evidence = [c[1] for c in capped_candidates[:4]]

    layout_adaptation = {
        "detectedStrategy": detected_strategy,
        **({"detectedMaxWidth": detected_max_w} if detected_max_w else {}),
        **({"chromeWidth": sider_widths[0]} if sider_widths else {}),
        "evidence": ([adaptation_decl] if adaptation_decl else strategy_evidence),
        "breakpoints": sorted(breakpoints),
        "containerQueries": has_container_queries,
        "layoutShells": layout_shells,
        **({"declaration": adaptation_decl} if adaptation_decl else {}),
    }

    scripts = pkg.get("scripts") or {}
    dev = next((s for s in ("dev", "start", "serve") if s in scripts), None)
    lock = next((m for f, m in (("pnpm-lock.yaml", "pnpm"), ("yarn.lock", "yarn"), ("bun.lockb", "bun"),
                                ("package-lock.json", "npm")) if (base / f).exists() or (root / f).exists()), "npm")
    installed = (base / "node_modules").exists() or (root / "node_modules").exists()
    if not installed:
        notes.append("node_modules is missing: ask the user before installing dependencies")
    return {
        "root": str(root), "package": str(base.relative_to(root)) or ".", "name": pkg.get("name"),
        "framework": framework, "tooling": meta, "uiLibraries": ui, "iconLibraries": icons, "styling": styling,
        "tailwindConfig": tailwind_config, "themeFiles": theme_files,
        "layoutAdaptation": layout_adaptation,
        "cssVariables": [{"name": k, **v} for k, v in css_vars.items()],
        "componentFiles": components,
        "localComponents": local_components,
        "controlUsage": dict(sorted(control_usage.items())),
        "devCommand": f"{lock} run {dev}" if dev else None, "packageManager": lock,
        "dependenciesInstalled": installed, "notes": notes,
    }


def main(argv=None) -> int:
    args = parse_args(argv)
    root = project_root(args.root)
    base = (root / args.package).resolve() if args.package else root
    result = detect(base, root)
    write_json(work_dir(root) / "project.json", result)
    brief = {k: result[k] for k in ("framework", "tooling", "uiLibraries", "iconLibraries", "styling",
                                    "layoutAdaptation", "devCommand", "dependenciesInstalled", "notes")}
    brief["localComponents"] = result["localComponents"][:40]
    if len(result["localComponents"]) > 40:
        brief["localComponentsTotal"] = len(result["localComponents"])
    brief["cssVariables"] = len(result["cssVariables"])
    brief["componentFiles"] = len(result["componentFiles"])
    brief["full"] = ".d2c/project.json"
    print(json.dumps(brief, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    run_main(main)
