"""Whitelist-free UI component library discovery for any React / Vue 3 project.

Instead of relying on a hardcoded list of open-source UI packages (which misses every private
company design system such as `@org/ecom-design` or arbitrarily named internal libraries like
`@acme/nebula`), this module discovers UI libraries from four objective signals:

  1. Source imports: packages from which project source files import PascalCase UI primitives.
  2. Package exports: static `.d.ts` / entry export scanning inside `node_modules/<pkg>` for
     packages declaring React/Vue peerDeps (or matching component/design naming).
  3. Project rule files: `AGENTS.md` / `CLAUDE.md` / `.cursorrules` mentioning installed packages.
  4. Monorepo workspace UI packages.

Zero external dependencies; runs purely via filesystem reads in tens of milliseconds.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple

from lib.common import read_json
from lib.control_semantics import IMPORT_PATTERN, component_category, file_control_usage

# Common UI primitive names used as structural evidence that a package is a UI component library
# (not a fixed list of package names — works for any private or open-source library).
UI_PRIMITIVE_NAMES: Set[str] = {
    "Button", "IconButton", "Modal", "Dialog", "Drawer", "Sheet", "Input", "InputNumber",
    "NumberInput", "Textarea", "TextArea", "Select", "Cascader", "Switch", "Toggle", "Checkbox",
    "Radio", "Form", "Table", "Tabs", "Tab", "Tag", "Chip", "Badge", "Alert", "Banner",
    "Tooltip", "Popover", "Dropdown", "Menu", "Card", "Avatar", "Pagination", "DatePicker",
    "TimePicker", "Upload", "Slider", "Progress", "Spin", "Spinner", "Loading", "Skeleton",
    "Empty", "Breadcrumb", "Steps", "Stepper", "Collapse", "Accordion", "Tree", "Divider",
    "Space", "Flex", "Row", "Col", "Grid", "Layout", "ConfigProvider", "ThemeProvider",
    "DesignSystemProvider", "Message", "Notification", "Toast", "Popconfirm", "Segmented",
}

# Packages that are definitely build/utility/runtime/icon/router/state libraries, never UI component kits.
# Optional display labels for readability only — NEVER used as a filter or whitelist.
_FRIENDLY_NAMES: Dict[str, str] = {
    "antd": "Ant Design", "ant-design-vue": "Ant Design Vue", "element-plus": "Element Plus",
    "@mui/material": "Material UI", "naive-ui": "Naive UI", "vuetify": "Vuetify",
    "vant": "Vant", "primevue": "PrimeVue", "quasar": "Quasar",
    "@chakra-ui/react": "Chakra UI", "@mantine/core": "Mantine",
    "@arco-design/web-react": "Arco Design", "@arco-design/web-vue": "Arco Design Vue",
    "tdesign-react": "TDesign", "tdesign-vue-next": "TDesign Vue",
}

NON_UI_EXACT: Set[str] = {
    "react", "react-dom", "react-router", "react-router-dom", "vue", "vue-router", "pinia",
    "vuex", "redux", "react-redux", "@reduxjs/toolkit", "zustand", "jotai", "recoil", "mobx",
    "axios", "lodash", "lodash-es", "dayjs", "moment", "date-fns", "classnames", "clsx",
    "framer-motion", "echarts", "d3", "three", "chart.js", "recharts", "swr", "ahooks",
    "@tanstack/react-query", "@tanstack/react-table", "zod", "yup", "formik", "react-hook-form",
    "i18next", "react-i18next", "vue-i18n", "next", "nuxt", "vite", "webpack", "umi",
    "typescript", "eslint", "prettier", "vitest", "jest", "playwright", "@playwright/test",
}
NON_UI_PREFIXES: Tuple[str, ...] = (
    "@types/", "@babel/", "@vitejs/", "@rollup/", "@esbuild/", "@swc/", "@eslint/",
    "@typescript-eslint/", "@testing-library/", "eslint-", "prettier-", "stylelint-",
    "postcss-", "babel-", "webpack-", "vite-plugin-", "rollup-plugin-",
)
UI_PKG_NAME_RE = re.compile(
    r"(?:^|/|-)(?:ui|design|design-system|components?|widgets?|kit|antd|mui|element-plus|"
    r"naive-ui|vuetify|vant|primevue|quasar|chakra|mantine|arco|tdesign|radix|headlessui)(?:-|$)",
    re.I,
)
ICON_PKG_NAME_RE = re.compile(r"(?:^|/|-)(?:icons?|iconify|lucide|heroicons|tabler|phosphor)(?:-|$)", re.I)

IMPORT_RE = re.compile(IMPORT_PATTERN, re.S)
EXPORT_NAMED_RE = re.compile(r"""export\s+(?:declare\s+)?(?:const|let|var|function|class)\s+([A-Z][A-Za-z0-9_]*)""")
EXPORT_BLOCK_RE = re.compile(r"""export\s+(?!type\s*\{)\{([^}]{1,1200})\}(?:\s*from\s*['"]([^'"]+)['"])?""", re.S)
EXPORT_STAR_RE = re.compile(r"""export\s+\*\s+from\s+['"]([^'"]+)['"]""")
SCOPED_PKG_RE = re.compile(r"(?:@[a-z0-9_.-]+/)?[a-z0-9][a-z0-9_.-]*")
PASCAL_RE = re.compile(r"^[A-Z][A-Za-z0-9_]{1,40}$")
RULE_FILENAMES = ("AGENTS.md", "CLAUDE.md", ".cursorrules", ".github/copilot-instructions.md")

SKIP_DIRS = {"node_modules", ".git", "dist", "build", ".next", ".nuxt", "coverage", ".d2c", "out"}
SRC_EXTS = {".tsx", ".jsx", ".vue", ".ts", ".js"}


def _pkg_name_from_specifier(spec: str) -> Optional[str]:
    """Extract npm package name from an import specifier, or None for relative/alias paths."""
    if not spec or spec.startswith((".", "/", "@/" , "~/", "#", "node:")):
        return None
    if spec.startswith("@"):
        parts = spec.split("/")
        return f"{parts[0]}/{parts[1]}" if len(parts) >= 2 else None
    return spec.split("/", 1)[0]


def _is_non_ui_package(pkg: str) -> bool:
    low = pkg.lower()
    if low in NON_UI_EXACT:
        return True
    return any(low.startswith(pref) for pref in NON_UI_PREFIXES)


def scan_source_imports(base: Path, max_files: int = 1200,
                        controls: Optional[Dict[str, Dict[str, int]]] = None) -> Dict[str, Dict[str, object]]:
    """Scan project source files to find which external packages export PascalCase UI components in real use.

    When `controls` is given, the same pass counts files per control category that render it natively
    or through a component, e.g. `{"action": {"native": 4, "component": 0}}`.
    """
    usage: Dict[str, Dict[str, object]] = {}
    seen = 0
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for fname in sorted(filenames):
            if seen >= max_files:
                return usage
            ext = os.path.splitext(fname)[1].lower()
            if ext not in SRC_EXTS:
                continue
            seen += 1
            fpath = Path(dirpath) / fname
            try:
                text = fpath.read_text(encoding="utf-8", errors="ignore")[:80_000]
            except OSError:
                continue
            if controls is not None and ext in (".tsx", ".jsx", ".vue", ".js"):
                native, components = file_control_usage(text, ext == ".vue")
                for kind, categories in (("native", native), ("component", components)):
                    for category in categories:
                        stats = controls.setdefault(category, {"native": 0, "component": 0})
                        stats[kind] += 1
            for m in IMPORT_RE.finditer(text):
                named_block, default_sym, spec = m.group(1), m.group(2), m.group(3)
                pkg = _pkg_name_from_specifier(spec)
                if not pkg or _is_non_ui_package(pkg):
                    continue
                syms: List[str] = []
                if default_sym and PASCAL_RE.match(default_sym):
                    syms.append(default_sym)
                if named_block:
                    for raw in named_block.split(","):
                        part = raw.strip()
                        if not part or part.startswith("type "):
                            continue
                        orig = re.split(r"\s+as\s+", part)[0].strip()
                        if PASCAL_RE.match(orig):
                            syms.append(orig)
                if not syms:
                    continue
                rec = usage.setdefault(pkg, {"importCount": 0, "components": set()})
                rec["importCount"] = int(rec["importCount"]) + 1
                rec["components"].update(syms)
    return usage


def scan_rule_mentioned_packages(root: Path, base: Path, deps: Dict[str, str]) -> List[str]:
    """Extract installed dependency package names mentioned in AGENTS.md / CLAUDE.md in order of appearance."""
    dep_set = set(deps.keys())
    found: List[str] = []
    checked_dirs = [base] if base == root else [base, root]
    for d in checked_dirs:
        for rel in RULE_FILENAMES:
            path = d / rel
            if not path.is_file():
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")[:40_000]
            except OSError:
                continue
            for m in SCOPED_PKG_RE.finditer(text):
                cand = m.group(0)
                if cand in dep_set and cand not in found and not _is_non_ui_package(cand):
                    found.append(cand)
    return found


def _resolve_node_modules_pkg(root: Path, base: Path, pkg: str) -> Optional[Path]:
    """Locate `node_modules/<pkg>` starting from package dir up to repo root."""
    for start in (base, root):
        cand = start / "node_modules" / pkg
        if (cand / "package.json").is_file():
            return cand
    return None


def _resolve_dts_entry(pkg_dir: Path, pkg_json: dict) -> Optional[Path]:
    """Find the primary `.d.ts` (or `.ts`) entry file of an installed npm package."""
    candidates: List[str] = []
    for key in ("types", "typings"):
        val = pkg_json.get(key)
        if isinstance(val, str) and val.strip():
            candidates.append(val.strip())
    exports = pkg_json.get("exports")
    if isinstance(exports, dict):
        dot = exports.get(".") if "." in exports else exports
        if isinstance(dot, dict):
            for k in ("types", "import", "default"):
                v = dot.get(k)
                if isinstance(v, str):
                    candidates.append(v)
                elif isinstance(v, dict) and isinstance(v.get("types"), str):
                    candidates.append(v["types"])
    for fallback in ("dist/index.d.ts", "es/index.d.ts", "lib/index.d.ts", "types/index.d.ts", "index.d.ts"):
        candidates.append(fallback)
    for rel in candidates:
        p = (pkg_dir / rel.lstrip("./")).resolve()
        if p.is_file() and p.suffix in (".ts", ".mts", ".cts", ".js", ".mjs"):
            return p
    return None


def _resolve_relative_ts(current_file: Path, rel_spec: str) -> Optional[Path]:
    if not rel_spec.startswith("."):
        return None
    target = (current_file.parent / rel_spec)
    for cand in (
        target,
        target.with_suffix(".d.ts"),
        target.with_suffix(".ts"),
        target / "index.d.ts",
        target / "index.ts",
    ):
        if cand.is_file():
            return cand
    return None


def _collect_exports_from_file(path: Path, depth: int, visited: Set[Path], out: Set[str], limit: int = 80) -> None:
    if depth < 0 or path in visited or len(out) >= limit:
        return
    visited.add(path)
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")[:120_000]
    except OSError:
        return
    for m in EXPORT_NAMED_RE.finditer(text):
        sym = m.group(1)
        if not sym.endswith(("Props", "Type", "Types", "Context", "Ref", "Instance", "Options", "Config")):
            out.add(sym)
    for m in EXPORT_BLOCK_RE.finditer(text):
        block = m.group(1)
        for raw in block.split(","):
            part = raw.strip()
            if not part or part.startswith("type "):
                continue
            pieces = re.split(r"\s+as\s+", part)
            sym = pieces[-1].strip()
            if sym == "default" and len(pieces) > 1:
                sym = pieces[-1].strip()
            if PASCAL_RE.match(sym) and not sym.endswith(("Props", "Type", "Types", "Context", "Ref")):
                out.add(sym)
    if depth > 0 and len(out) < limit:
        for m in EXPORT_STAR_RE.finditer(text):
            sub = _resolve_relative_ts(path, m.group(1))
            if sub:
                _collect_exports_from_file(sub, depth - 1, visited, out, limit)


def extract_package_exports(pkg_dir: Path, pkg_json: dict, limit: int = 60) -> Tuple[List[str], List[str]]:
    """Exported PascalCase names from a package's `.d.ts` entry (up to 2 hops).

    Returns a short sample for reading and every control-like export for reuse review, since large kits
    export far more than the sample keeps.
    """
    entry = _resolve_dts_entry(pkg_dir, pkg_json)
    if not entry:
        return [], []
    found: Set[str] = set()
    _collect_exports_from_file(entry, depth=2, visited=set(), out=found, limit=400)
    # Prioritize recognizable UI primitives first, then alphabetical.
    primitives = sorted(s for s in found if s in UI_PRIMITIVE_NAMES)
    others = sorted(s for s in found if s not in UI_PRIMITIVE_NAMES)
    return (primitives + others)[:limit], sorted(s for s in found if component_category(s))


def _has_ui_peer_dep(pkg_json: dict) -> bool:
    peers = {**(pkg_json.get("peerDependencies") or {}), **(pkg_json.get("dependencies") or {})}
    return any(k in peers for k in ("react", "react-dom", "vue"))


def _ver_str(deps: Dict[str, str], pkg: str) -> str:
    return str(deps.get(pkg) or "")


def _major(ver: Optional[str]) -> Optional[int]:
    m = re.search(r"(\d+)", ver or "")
    return int(m.group(1)) if m else None


def discover_ui_libraries(
    root: Path,
    base: Path,
    deps: Dict[str, str],
    ws_packages: Dict[str, Tuple[Path, dict]],
    workspace_ui_entries: List[dict],
    control_usage: Optional[Dict[str, Dict[str, int]]] = None,
) -> Tuple[List[dict], List[dict]]:
    """Discover all UI component libraries and icon libraries without any hardcoded package whitelist.

    Returns ``(ui_libraries, icon_libraries)`` sorted by project priority (rule-mentioned &
    workspace/design-system & high-usage libraries first, underlying base libraries after).
    Pass ``control_usage`` to also collect per-category native/component usage from the same scan.
    """
    src_usage = scan_source_imports(base, controls=control_usage)
    rule_pkgs = scan_rule_mentioned_packages(root, base, deps)
    rule_rank = {pkg: idx for idx, pkg in enumerate(rule_pkgs)}

    ui_by_pkg: Dict[str, dict] = {item["package"]: item for item in workspace_ui_entries}
    icons: List[dict] = []
    seen_icons: Set[str] = set()

    # Consider every installed dependency AND every external package actually imported in src/
    candidates: List[str] = list(dict.fromkeys(list(deps.keys()) + list(src_usage.keys())))
    for pkg in candidates:
        if pkg in ws_packages or _is_non_ui_package(pkg):
            continue
        ver = _ver_str(deps, pkg)
        usage_rec = src_usage.get(pkg) or {}
        import_count = int(usage_rec.get("importCount") or 0)
        used_syms = sorted(usage_rec.get("components") or set())
        used_primitives = [s for s in used_syms if s in UI_PRIMITIVE_NAMES]
        in_rules = pkg in rule_rank

        # Icon libraries: keep separate from UI component kits unless explicitly mentioned as UI kit
        if ICON_PKG_NAME_RE.search(pkg) and not used_primitives and not in_rules:
            if pkg not in seen_icons:
                icons.append({"package": pkg, "name": pkg, "version": ver or None,
                              **({"importCount": import_count} if import_count else {})})
                seen_icons.add(pkg)
            continue

        # Inspect installed node_modules/<pkg> for ANY dependency (zero package-name whitelist):
        # reading a tiny package.json is O(1) and lets us discover arbitrarily named private kits
        # like `@corp/aurora` even before the first import is written.
        looks_like_ui_name = bool(UI_PKG_NAME_RE.search(pkg))
        pkg_dir = _resolve_node_modules_pkg(root, base, pkg)
        pkg_json: dict = {}
        has_ui_peer = False
        if pkg_dir:
            try:
                pkg_json = read_json(pkg_dir / "package.json")
            except Exception:
                pkg_json = {}
            has_ui_peer = _has_ui_peer_dep(pkg_json)

        should_parse_exports = (
            in_rules or looks_like_ui_name or len(used_primitives) >= 1
            or import_count >= 2 or has_ui_peer
        )
        exports, control_exports = (extract_package_exports(pkg_dir, pkg_json) if (pkg_dir and should_parse_exports)
                                    else ([], []))
        export_primitives = [s for s in exports if s in UI_PRIMITIVE_NAMES]

        # Qualification (strictly whitelist-free):
        # 1. Mentioned in AGENTS.md/CLAUDE.md AND (has UI exports, UI imports, UI name, or UI peerDep)
        # 2. Actually imported in src/ with >= 1 UI primitive (e.g. Button, Modal, Drawer, Switch...)
        # 3. Installed node_modules package with React/Vue peerDep and >= 3 exported UI primitives
        # 4. Dependency whose name clearly denotes a UI/design library (even before node_modules install)
        qualified = (
            (in_rules and (bool(export_primitives) or bool(used_primitives) or looks_like_ui_name or has_ui_peer))
            or len(used_primitives) >= 1
            or (has_ui_peer and len(export_primitives) >= 3)
            or (pkg in deps and looks_like_ui_name and (not pkg_dir or len(export_primitives) >= 2))
        )
        if not qualified:
            continue

        # Role classification: scoped private/design-system packages vs generic base libraries
        is_base = pkg in {"antd", "ant-design-vue", "element-plus", "naive-ui", "vuetify", "vant", "primevue",
                          "quasar", "@mui/material", "@chakra-ui/react", "@mantine/core",
                          "@arco-design/web-react", "@arco-design/web-vue", "tdesign-react", "tdesign-vue-next",
                          "antd-mobile", "react-vant", "@nutui/nutui", "@nutui/nutui-react", "@varlet/ui",
                          "tdesign-mobile-react", "tdesign-mobile-vue", "zarm", "@douyinfe/semi-ui"}
        role = "base-library" if is_base else "design-system"

        entry: dict = {
            "package": pkg,
            "name": _FRIENDLY_NAMES.get(pkg) or pkg_json.get("name") or pkg,
            "version": pkg_json.get("version") or ver or None,
            "role": role,
        }
        maj = _major(entry["version"])
        if (pkg == "antd" and maj is not None and maj >= 5) or (pkg == "ant-design-vue" and maj is not None and maj >= 4):
            entry["cssWhere"] = True
        if in_rules:
            entry["mentionedInRules"] = True
        if import_count:
            entry["importCount"] = import_count
        if used_syms:
            entry["usedComponents"] = used_syms[:20]
        if exports:
            entry["exports"] = exports[:40]
        if control_exports:
            entry["controlExports"] = control_exports
        ui_by_pkg[pkg] = entry

    # Also enrich workspace UI entries with rule/import stats
    for pkg, entry in ui_by_pkg.items():
        if pkg in rule_rank:
            entry["mentionedInRules"] = True
        u = src_usage.get(pkg)
        if u and not entry.get("importCount"):
            entry["importCount"] = int(u["importCount"])
            entry["usedComponents"] = sorted(u["components"])[:20]

    def _priority_key(item: dict):
        pkg = item["package"]
        # 1) Mentioned in AGENTS.md / CLAUDE.md (in exact rule order)
        # 2) Workspace wrapper / project design-system ahead of generic base-library
        # 3) Higher real source importCount first
        in_rule_order = rule_rank.get(pkg, 999)
        role_rank = {"workspace-wrapper": 0, "design-system": 1, "copied-primitives": 2, "base-library": 3}.get(
            item.get("role", ""), 4
        )
        return (0 if in_rule_order < 999 else 1, in_rule_order, role_rank, -int(item.get("importCount") or 0), pkg)

    ordered_ui = sorted(ui_by_pkg.values(), key=_priority_key)
    ordered_icons = sorted(icons, key=lambda x: (-int(x.get("importCount") or 0), x["package"]))
    return ordered_ui, ordered_icons
