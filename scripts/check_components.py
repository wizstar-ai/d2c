#!/usr/bin/env python3
"""Review component splitting and UI reuse in the restored Vue/React source tree, read-only."""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import figma_fetch
from lib.common import WORK_DIR_NAME, SkillError, project_root, read_json, run_main, safe_path
from lib.control_semantics import (NATIVE_TAGS, RELATED, component_category, imported_names, kebab,
                                   native_category, scan, tag_attributes)

MAX_CANDIDATES = 6
CONVENTION_MIN_FILES = 3


def rendered_components(entry: Path, root: Path, source: str, packages: list, used: set, native: dict) -> list:
    """Follow rendered relative imports and collect direct library and native controls in the same pass."""
    imports, found = scan(source)
    tags = set()
    for tag, start, end in found:
        tags.add(tag)
        if tag not in NATIVE_TAGS:
            continue
        category = native_category(tag, tag_attributes(source, end))
        if category:
            line = source.count("\n", 0, start) + 1
            native.setdefault(category, []).append(f"{entry.relative_to(root)}:{line}")

    files = set()
    for named, default, spec in imports:
        rendered = set()
        for original, local in imported_names(named, default):
            alias = kebab(local)
            if ((local[0].isupper() and local in tags)
                    or (entry.suffix == ".vue" and "-" in alias and alias in tags)):
                rendered.add(original)
        if not rendered:
            continue
        if not spec.startswith(("./", "../")):
            for package in packages:
                if spec == package or spec.startswith(package + "/"):
                    used.update(f"{package}:{name}" for name in rendered)
            continue
        base = entry.parent / spec
        extensions = (".vue", ".tsx", ".jsx", ".js")
        candidates = [base] if base.suffix else [Path(str(p) + ext) for p in (base, base / "index")
                                                for ext in extensions]
        for path in candidates:
            if path.suffix in extensions and path.is_file() and path.resolve() != entry:
                files.add(str(safe_path(path, root).relative_to(root)))
                break
    return sorted(files)


def project_inventory(root: Path) -> dict | None:
    """Reusable sources in selection order, or None when detect_project.py has not run.

    Order follows component-selection.md: rule-listed and project libraries, then workspace and local
    components, then base libraries not named in rules.
    """
    try:
        data = read_json(safe_path(Path(WORK_DIR_NAME) / "project.json", root))
    except (OSError, ValueError):
        return None
    libs = data.get("uiLibraries") if isinstance(data, dict) else None
    if not isinstance(libs, list):
        return None
    by_package, app_local = {}, []
    for comp in data.get("localComponents") or []:
        if isinstance(comp, dict) and comp.get("name"):
            (by_package.setdefault(comp["package"], []) if comp.get("package") else app_local).append(comp["name"])
    first, base = [], []
    for lib in libs:
        if not isinstance(lib, dict) or not lib.get("package"):
            continue
        pkg, exports = lib["package"], lib.get("exports") or []
        used = set(lib.get("usedComponents") or [])
        names = used | set(exports) | set(lib.get("controlExports") or []) | set(by_package.pop(pkg, []))
        # Older project.json files only kept a sample of exports.
        complete = bool(names) and ("controlExports" in lib or len(exports) < 40)
        source = {"package": pkg, "role": lib.get("role") or "library", "names": names, "used": used,
                  "complete": complete}
        (base if source["role"] == "base-library" and not lib.get("mentionedInRules") else first).append(source)
    local = [{"package": pkg, "role": "workspace", "names": set(names), "used": set(), "complete": True}
             for pkg, names in by_package.items()]
    if app_local:
        local.append({"package": "local", "role": "local", "names": set(app_local), "used": set(), "complete": True})
    usage = data.get("controlUsage") if isinstance(data.get("controlUsage"), dict) else {}
    return {"packages": [s["package"] for s in first + base], "sources": first + local + base, "usage": usage}


def reuse_candidates(category: str, sources: list, used: set) -> list:
    """Ordered candidates for one native category. Source order first, then closest category, then sibling use."""
    related = RELATED[category]
    result = []
    for source in sources:
        pkg = source["package"]
        names = source["names"] | {u.split(":", 1)[1] for u in used if u.split(":", 1)[0] == pkg}
        ranked = sorted((related.index(component_category(n)), n not in source["used"], n)
                        for n in names if component_category(n) in related)
        for _, unused, name in ranked:
            item = {"component": f"{pkg}:{name}", "source": source["role"]}
            if not unused:
                item["usedInProject"] = True
            result.append(item)
    return result[:MAX_CANDIDATES]


def main(argv=None):
    """Compare design hints to implementation evidence. Warnings never set the visual verdict."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project")
    parser.add_argument("--design", required=True)
    parser.add_argument("--entry", required=True, help="Vue or React page source file")
    args = parser.parse_args(argv)
    root = project_root(args.project)
    directory = safe_path(args.design, root)
    entry = safe_path(args.entry, root)
    if not entry.is_file():
        raise SkillError("ENTRY_NOT_FOUND", "provide a page source file with --entry")
    plan_path = directory / "component-plan.json"
    if plan_path.is_file():
        plan = read_json(plan_path)
    else:
        # Older cached bundles have all the same design facts. No Figma request is necessary.
        node = read_json(directory / "design.json")["roots"][0]
        ids = {g["nodeId"] for g in read_json(directory / "graphics.json")["graphics"]}
        plan = figma_fetch.component_plan(node, ids)
    # Review the local render tree once, including nested cards. No project-wide source scan.
    entry_name = str(entry.relative_to(root))
    sections = {s["nodeId"] for s in plan.get("sections", [])}
    inventory = project_inventory(root)
    packages = inventory["packages"] if inventory else []
    used, native = set(), {}
    pending, visited, long_files, shared_sections = [entry_name], set(), {}, {}
    while pending:
        name = pending.pop()
        if name in visited:
            continue
        visited.add(name)
        path = root / name
        source = path.read_text(encoding="utf-8")
        count = len(source.splitlines())
        if count > 350:
            long_files[name] = count
        children = rendered_components(path, root, source, packages, used, native)
        pending.extend(children)
        # Only literal anchors on native elements count. Passing ids to a child is valid.
        if len(children) <= 1 and len(sections) >= 2:
            markup = re.sub(r"<!--.*?-->|/\*.*?\*/", "", source, flags=re.S)
            markers = re.findall(r"""<[a-z]\w*\s[^>]*?\bdata-figma-node=["']([^"']+)["']""", markup)
            hits = sections.intersection(markers)
            if len(hits) >= 2:
                shared_sections[name] = sorted(hits)
    files = sorted(visited - {entry_name})
    warnings = []
    if plan["splitRecommended"] and (not files or shared_sections):
        warnings.append("COMPONENT_SPLIT_REVIEW")
    if long_files:
        warnings.append("COMPONENT_SIZE_REVIEW")
    sources = inventory["sources"] if inventory else []
    usage = inventory["usage"] if inventory else {}
    candidates, convention, ambiguous = {}, {}, []
    for category in sorted(native):
        stats = usage.get(category) or {}
        # The project already writes this control natively and never through a component.
        if not stats.get("component") and int(stats.get("native") or 0) >= CONVENTION_MIN_FILES:
            convention[category] = stats
            continue
        found = reuse_candidates(category, sources, used)
        if found:
            candidates[category] = found
            roles = {}
            for item in found:
                roles.setdefault(item["source"], set()).add(item["component"].split(":", 1)[0])
            if any(len(pkgs) > 1 for role, pkgs in roles.items() if role not in ("local", "workspace")):
                ambiguous.append(category)
    reviewed = [c for c in native if c not in convention]
    incomplete = [s["package"] for s in sources if not s["complete"]]
    unresolved = [c for c in reviewed if c not in candidates]
    if candidates or (unresolved and incomplete):
        warnings.append("COMPONENT_REUSE_REVIEW")
    next_step = "Check sections, props and events. Verify aliases, auto-imports and dynamic components manually."
    if inventory is None:
        next_step = "Run detect_project.py to check UI reuse. " + next_step
    if unresolved and incomplete:
        next_step = (f"Re-run detect_project.py or check exports of {', '.join(incomplete)} "
                     f"for {', '.join(sorted(unresolved))}. ") + next_step
    if ambiguous:
        next_step = (f"Several libraries offer {', '.join(ambiguous)}. Use the one sibling pages use "
                     "on this platform. ") + next_step
    if candidates:
        next_step = ("Check nativeLocations against reuseCandidates in order. Reuse a fitting control, or keep "
                     "native and state why (e.g. a visual card, not a control). ") + next_step
    print(json.dumps({"entry": str(entry.relative_to(root)), "localComponents": files,
                      "uiLibraries": packages if inventory is not None else None,
                      "usedLibraryComponents": sorted(used), "reuseCandidates": candidates,
                      "ambiguousCategories": ambiguous, "projectConvention": convention,
                      "nativeControls": {tag: len(locations) for tag, locations in native.items()},
                      "nativeLocations": native,
                      "longFiles": long_files, "sectionsToReview": shared_sections,
                      "splitRecommended": plan["splitRecommended"], "warnings": warnings,
                      "next": next_step}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    run_main(main)
