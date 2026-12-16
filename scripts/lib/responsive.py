"""Multi-viewport layout-only responsive adaptation checks (ported from original responsive_check & layout_adaptation).

A Figma frame is drawn at a single baseline width, so other screen widths have no pixel reference.
This module NEVER diffs pixels or absolute coordinates on non-source viewports; instead it checks:
  1. Mapped elements remain rendered and visible (responsive-missing / responsive-element-hidden)
  2. No horizontal spill past the viewport edge unless the tier uses 'scroll' (responsive-horizontal-overflow)
  3. No new horizontal content truncation inside overflow:hidden boxes (responsive-content-clipped)
  4. Root container width & centering follow the adaptation strategy:
     - fill: stretches with wider screens / fills usable shell width (responsive-not-full-width / responsive-root-not-filling)
     - capped: caps at maxWidth and stays centered on wider screens (responsive-root-width-drift / responsive-root-not-centered)
     - stepped: matches breakpoint band maxWidth and centering
     - scale: scales proportionally to viewport width within tolerance
     - scroll: keeps >= minWidth on narrow screens while allowing horizontal page scroll (responsive-root-below-min-width)
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .common import SkillError, read_json

EDGE_TOLERANCE = 1.5
ROOT_WIDTH_TOLERANCE = 2.5
CENTER_TOLERANCE = 3.0
SCALE_TOLERANCE_PERCENT = 2.5
STRATEGIES = ("auto", "fill", "capped", "stepped", "scale", "scroll")


def parse_viewport_spec(spec: str) -> Dict[str, int]:
    try:
        w_str, h_str = spec.strip().lower().split("x")
        w, h = int(w_str), int(h_str)
        if w <= 0 or h <= 0:
            raise ValueError
        return {"width": w, "height": h}
    except ValueError:
        raise SkillError("ARGUMENT_INVALID", f"viewport in --responsive must look like 1920x1080, got {spec!r}") from None


def load_project_adaptation(root_dir: Path, url: str = "") -> Optional[Dict[str, Any]]:
    """Load optional .design-restore/layout-adaptation.json (or design-cache/layout-adaptation.json)."""
    for rel in (".design-restore/layout-adaptation.json", "design-cache/layout-adaptation.json"):
        path = root_dir / rel
        if not path.is_file():
            continue
        doc = read_json(path)
        if not isinstance(doc, dict) or not isinstance(doc.get("default"), dict):
            continue
        profile = dict(doc["default"])
        profile["matchedBy"] = "default"
        for ov in doc.get("overrides") or []:
            if isinstance(ov, dict) and ov.get("match") and str(ov["match"]) in (url or ""):
                merged = {**profile, **ov}
                merged["matchedBy"] = f"override:{ov['match']}"
                profile = merged
                break
        return profile
    return None


def planned_viewports(
    responsive_arg: Optional[str],
    source_viewport: Dict[str, int],
    root_dir: Path,
    url: str = "",
) -> List[Dict[str, Any]]:
    """Determine extra viewports to capture BEFORE launching Chromium so source + responsive run in 1 browser."""
    if not responsive_arg:
        return []
    src_w = source_viewport["width"]
    declared = load_project_adaptation(root_dir, url)
    out: List[Dict[str, Any]] = []
    if responsive_arg == "auto":
        if declared and isinstance(declared.get("tiers"), list) and declared["tiers"]:
            for t in declared["tiers"]:
                vp = t.get("viewport") or {}
                if isinstance(vp.get("width"), int) and vp["width"] != src_w:
                    out.append({
                        "name": t.get("name") or f"{vp['width']}w",
                        "viewport": {"width": int(vp["width"]), "height": int(vp.get("height") or 900)},
                    })
        else:
            candidates = (
                [("narrow", {"width": 1280, "height": 800}), ("wide", {"width": 1920, "height": 1080})]
                if src_w >= 1024
                else [("small-mobile", {"width": 320, "height": 640}), ("large-mobile", {"width": 430, "height": 932})]
            )
            for name, vp in candidates:
                if vp["width"] != src_w:
                    out.append({"name": name, "viewport": vp})
    else:
        seen_w = set()
        for chunk in str(responsive_arg).split(","):
            chunk = chunk.strip()
            if not chunk:
                continue
            vp = parse_viewport_spec(chunk)
            if vp["width"] == src_w or vp["width"] in seen_w:
                continue
            seen_w.add(vp["width"])
            out.append({"name": f"{vp['width']}x{vp['height']}", "viewport": vp})
    return out


def load_detected_project_adaptation(root_dir: Path) -> Optional[Dict[str, Any]]:
    """Load auto-detected layoutAdaptation from .design-restore/project.json written by detect_project.py."""
    path = root_dir / ".design-restore" / "project.json"
    if not path.is_file():
        return None
    try:
        doc = read_json(path)
    except Exception:
        return None
    la = doc.get("layoutAdaptation") if isinstance(doc, dict) else None
    return la if isinstance(la, dict) else None


def resolve_tiers_and_rule(
    responsive_arg: str,
    strategy_arg: str,
    source_viewport: Dict[str, int],
    baseline_obs: Dict[str, Any],
    root_dir: Path,
    url: str = "",
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Return (tiers_to_capture, default_rule) excluding the source viewport width."""
    src_w = source_viewport["width"]
    src_root_w = float((baseline_obs.get("box") or {}).get("width") or src_w)
    declared = load_project_adaptation(root_dir, url)
    detected = load_detected_project_adaptation(root_dir) or {}
    detected_strategy = detected.get("detectedStrategy")
    host_ctx = baseline_obs.get("hostContext") or {}

    if strategy_arg and strategy_arg != "auto":
        base_strategy = strategy_arg
    elif declared and declared.get("strategy") in STRATEGIES:
        base_strategy = declared["strategy"]
    elif detected_strategy in ("fill", "capped", "stepped", "scale", "scroll"):
        base_strategy = detected_strategy
    elif float(host_ctx.get("maxSiblingWidth") or 0) >= src_root_w + 80:
        base_strategy = "fill"
    else:
        # Never excuse an undeclared narrow centered block as 'capped' using its own rendered width;
        # desktop pages & embedded sections default to filling their host shell unless project rules say capped.
        base_strategy = "fill"

    base_rule: Dict[str, Any] = {
        **(declared or {}),
        "strategy": base_strategy,
    }
    if not base_rule.get("shell") and detected.get("chromeWidth"):
        base_rule["shell"] = {"chromeWidth": detected["chromeWidth"]}
    if base_strategy == "capped" and not base_rule.get("maxWidth"):
        base_rule["maxWidth"] = round(float(detected.get("detectedMaxWidth") or src_root_w), 1)
        base_rule.setdefault("centered", True)
    if base_strategy == "stepped" and not base_rule.get("breakpoints") and detected.get("breakpoints"):
        base_rule["breakpoints"] = [
            {"minViewport": int(bp), "maxWidth": int(bp)} for bp in detected["breakpoints"] if isinstance(bp, int)
        ]

    tiers: List[Dict[str, Any]] = []
    if responsive_arg == "auto":
        if declared and isinstance(declared.get("tiers"), list) and declared["tiers"]:
            for t in declared["tiers"]:
                vp = t.get("viewport") or {}
                if isinstance(vp.get("width"), int) and vp["width"] != src_w:
                    tiers.append({
                        "name": t.get("name") or f"{vp['width']}w",
                        "viewport": {"width": int(vp["width"]), "height": int(vp.get("height") or 900)},
                        "rule": {**base_rule, **{k: t[k] for k in ("strategy", "maxWidth", "minWidth", "centered", "breakpoints") if k in t}},
                    })
        else:
            if src_w >= 1024:
                candidates = [("narrow", {"width": 1280, "height": 800}), ("wide", {"width": 1920, "height": 1080})]
            else:
                candidates = [("small-mobile", {"width": 320, "height": 640}), ("large-mobile", {"width": 430, "height": 932})]
            for name, vp in candidates:
                if vp["width"] != src_w:
                    tiers.append({"name": name, "viewport": vp, "rule": dict(base_rule)})
    else:
        seen_w = set()
        for chunk in str(responsive_arg).split(","):
            chunk = chunk.strip()
            if not chunk:
                continue
            vp = parse_viewport_spec(chunk)
            if vp["width"] == src_w or vp["width"] in seen_w:
                continue
            seen_w.add(vp["width"])
            tiers.append({"name": f"{vp['width']}x{vp['height']}", "viewport": vp, "rule": dict(base_rule)})

    return tiers, base_rule


def _usable_width(viewport: Dict[str, int], shell: Optional[Dict[str, Any]]) -> float:
    sh = shell or {}
    usable = float(viewport["width"]) - float(sh.get("chromeWidth") or 0) - 2.0 * float(sh.get("horizontalPadding") or 0)
    if sh.get("maxWidth"):
        usable = min(usable, float(sh["maxWidth"]))
    return usable


def _elements_by_id(obs: Dict[str, Any], root_id: str) -> Dict[str, Dict[str, Any]]:
    mapping: Dict[str, Dict[str, Any]] = {}
    for item in obs.get("descendants") or []:
        nid = item.get("nodeId")
        if nid and nid not in mapping:
            mapping[nid] = item
    if root_id and root_id not in mapping and obs.get("box"):
        b = obs["box"]
        mapping[root_id] = {
            "nodeId": root_id,
            "bounds": {"x": 0.0, "y": 0.0, "width": b.get("width", 0), "height": b.get("height", 0)},
            "viewportBounds": {"x": b.get("x", 0.0), "y": b.get("y", 0.0), "width": b.get("width", 0), "height": b.get("height", 0)},
            "clipped": False,
        }
    return mapping


def check_tier(
    baseline: Dict[str, Any],
    observed: Dict[str, Any],
    viewport: Dict[str, int],
    root_id: str,
    *,
    source_viewport: Dict[str, int],
    rule: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Compare one responsive tier observation against the source-viewport baseline (layout-only, never pixel diff)."""
    rule = rule or {"strategy": "fill"}
    strategy = rule.get("strategy") or "fill"
    scrolls = strategy == "scroll"
    vp_w = float(viewport["width"])

    before_map = _elements_by_id(baseline, root_id)
    after_map = _elements_by_id(observed, root_id)
    issues: List[Dict[str, Any]] = []

    missing = sorted(nid for nid in before_map if nid not in after_map)
    if missing:
        issues.append({"kind": "responsive-missing", "viewport": viewport, "nodeIds": missing})

    checked = 0
    overflow_reported = False
    root_box = observed.get("box") or {}
    if not scrolls and isinstance(root_box.get("width"), (int, float)):
        rx = float(root_box.get("x") or 0.0)
        rw = float(root_box["width"])
        if rx < -EDGE_TOLERANCE or rx + rw > vp_w + EDGE_TOLERANCE:
            issues.append({
                "nodeId": root_id, "kind": "responsive-horizontal-overflow", "viewport": viewport,
                "actual": {"left": round(rx, 1), "right": round(rx + rw, 1), "viewportWidth": vp_w},
            })
            overflow_reported = True

    for nid, elem in after_map.items():
        vb = elem.get("viewportBounds") or elem.get("bounds") or {}
        w, h = vb.get("width"), vb.get("height")
        x = vb.get("x", 0.0)
        if not isinstance(w, (int, float)):
            continue
        checked += 1
        if nid in before_map and (w <= 0 or (isinstance(h, (int, float)) and h <= 0)):
            prev_b = before_map[nid].get("viewportBounds") or before_map[nid].get("bounds") or {}
            if (prev_b.get("width") or 0) > 0:
                issues.append({"nodeId": nid, "kind": "responsive-element-hidden", "viewport": viewport})
                continue
        if not scrolls and not overflow_reported and (x < -EDGE_TOLERANCE or x + w > vp_w + EDGE_TOLERANCE):
            issues.append({
                "nodeId": nid, "kind": "responsive-horizontal-overflow", "viewport": viewport,
                "actual": {"left": round(float(x), 1), "right": round(float(x + w), 1), "viewportWidth": vp_w},
            })
        if elem.get("clipped") and not (before_map.get(nid) or {}).get("clipped"):
            issues.append({"nodeId": nid, "kind": "responsive-content-clipped", "viewport": viewport})

    # Root strategy assertions
    src_root_w = float((baseline.get("box") or {}).get("width") or 0.0)
    cur_root_w = float(root_box.get("width") or 0.0)
    cur_root_x = float(root_box.get("x") or 0.0)
    left_gutter = cur_root_x
    right_gutter = vp_w - (cur_root_x + cur_root_w)

    if cur_root_w > 0:
        if strategy == "fill":
            if rule.get("shell"):
                expected_min = _usable_width(viewport, rule.get("shell"))
                if cur_root_w < expected_min - ROOT_WIDTH_TOLERANCE:
                    issues.append({
                        "nodeId": root_id, "kind": "responsive-root-not-filling", "viewport": viewport,
                        "actual": {"width": round(cur_root_w, 1)}, "expected": {"minWidth": round(expected_min, 1)},
                    })
            elif vp_w > float(source_viewport["width"]) + EDGE_TOLERANCE and src_root_w > 0:
                if cur_root_w <= src_root_w + EDGE_TOLERANCE:
                    issues.append({
                        "nodeId": root_id, "kind": "responsive-not-full-width", "viewport": viewport,
                        "actual": {"sourceWidth": round(src_root_w, 1), "wideWidth": round(cur_root_w, 1)},
                    })
        elif strategy == "capped":
            max_w = rule.get("maxWidth") or (rule.get("shell") or {}).get("maxWidth")
            if isinstance(max_w, (int, float)) and vp_w >= float(max_w):
                if abs(cur_root_w - float(max_w)) > ROOT_WIDTH_TOLERANCE:
                    issues.append({
                        "nodeId": root_id, "kind": "responsive-root-width-drift", "viewport": viewport,
                        "actual": {"width": round(cur_root_w, 1)}, "expected": {"width": float(max_w)},
                    })
                if rule.get("centered", True) and abs(left_gutter - right_gutter) > CENTER_TOLERANCE:
                    issues.append({
                        "nodeId": root_id, "kind": "responsive-root-not-centered", "viewport": viewport,
                        "actual": {"left": round(left_gutter, 1), "right": round(right_gutter, 1)},
                    })
        elif strategy == "stepped":
            bps = sorted(rule.get("breakpoints") or [], key=lambda b: -float(b.get("minViewport") or 0))
            band = next((b for b in bps if vp_w >= float(b.get("minViewport") or 0)), None)
            if band and isinstance(band.get("maxWidth"), (int, float)):
                if abs(cur_root_w - float(band["maxWidth"])) > ROOT_WIDTH_TOLERANCE:
                    issues.append({
                        "nodeId": root_id, "kind": "responsive-root-width-drift", "viewport": viewport,
                        "actual": {"width": round(cur_root_w, 1)}, "expected": {"width": float(band["maxWidth"])},
                    })
                if rule.get("centered", True) and abs(left_gutter - right_gutter) > CENTER_TOLERANCE:
                    issues.append({
                        "nodeId": root_id, "kind": "responsive-root-not-centered", "viewport": viewport,
                        "actual": {"left": round(left_gutter, 1), "right": round(right_gutter, 1)},
                    })
        elif strategy == "scroll":
            min_w = rule.get("minWidth")
            if isinstance(min_w, (int, float)) and cur_root_w < float(min_w) - ROOT_WIDTH_TOLERANCE:
                issues.append({
                    "nodeId": root_id, "kind": "responsive-root-below-min-width", "viewport": viewport,
                    "actual": {"width": round(cur_root_w, 1)}, "expected": {"minWidth": float(min_w)},
                })
        elif strategy == "scale":
            if src_root_w > 0 and source_viewport["width"] > 0:
                expected_scale = vp_w / float(source_viewport["width"])
                actual_scale = cur_root_w / src_root_w
                if abs(actual_scale - expected_scale) / max(1e-6, expected_scale) * 100.0 > SCALE_TOLERANCE_PERCENT:
                    issues.append({
                        "nodeId": root_id, "kind": "responsive-root-scale-drift", "viewport": viewport,
                        "actual": {"scale": round(actual_scale, 4)}, "expected": {"scale": round(expected_scale, 4)},
                    })

    return {"viewport": viewport, "strategy": strategy, "checked": checked, "issues": issues}
