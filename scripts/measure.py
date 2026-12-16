#!/usr/bin/env python3
"""Measure how closely the rendered page matches the design, and say exactly what differs.

Opens the page in a real browser, screenshots the element that implements the design root, then reports:
  - whole-image fidelity and changed-pixel ratio against reference.png, and the conclusion they imply
  - which blocks differ most
  - property differences (size, colour, font, radius, border) per design node
  - exported graphics that are missing or redrawn
  - what was fixed, kept or newly broken since the previous measurement

The conclusion (RESTORED / RESTORED_WITH_GAPS / NOT_RESTORED) is computed from the numbers with fixed
thresholds. Nothing here blocks your work; it tells you where to look next.

Usage:
  python scripts/measure.py --design .design-restore/<dir> --url http://localhost:5173/page
  python scripts/measure.py --design <dir> --url <url> --selector ".card" --viewport 1440x900
  python scripts/measure.py --design <dir> --url <url> --click "#open-modal" --selector ".modal-card"
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from lib.common import (SkillError, append_log, ensure_pillow_or_reexec, normalize_node_id, project_root,  # noqa: E402
                        read_json, run_main, safe_path, stamp, write_json)

if __name__ == "__main__":
    try:
        ensure_pillow_or_reexec(allow_reexec=True)
    except SkillError as _err:
        print(json.dumps({"status": "ERROR", "code": _err.code, "message": _err.message, "hint": _err.hint},
                         ensure_ascii=False, indent=2), file=sys.stderr)
        raise SystemExit(1) from None

from PIL import Image  # noqa: E402

from lib import diff_diagnosis, measure_report, pixels, property_diff, responsive  # noqa: E402
from lib.design_ir import walk  # noqa: E402
from lib.measure_report import build_prescriptions, build_visual_focus, render  # noqa: E402
from lib.verdict import conclude  # noqa: E402

DEVICE_WIDTHS = {320, 360, 375, 390, 393, 412, 414, 428, 430, 768, 820, 834, 1024}
CAPTURE = Path(__file__).resolve().parent / "capture.mjs"


def _split_selector_value(spec: str) -> tuple[str, str]:
    """Split 'SELECTOR=VALUE' at the first '=' outside attribute brackets [] and quotes."""
    depth = 0
    quote = None
    for idx, ch in enumerate(spec):
        if quote:
            if ch == quote and (idx == 0 or spec[idx - 1] != "\\"):
                quote = None
            continue
        if ch in ('"', "'"):
            quote = ch
        elif ch == "[":
            depth += 1
        elif ch == "]" and depth > 0:
            depth -= 1
        elif ch == "=" and depth == 0:
            sel = spec[:idx].strip()
            if not sel:
                break
            return sel, spec[idx + 1:]
    raise SkillError("ARGUMENT_INVALID", f"--fill expects SELECTOR=TEXT (got {spec!r})",
                     "example: --fill 'input[name=\"q\"]=shoes'")


class _AppendInteraction(argparse.Action):
    """Preserve the exact CLI order of interleaved --click / --hover / --fill flags."""

    def __call__(self, parser, namespace, values, option_string=None):
        items = list(getattr(namespace, "actions", None) or [])
        kind = self.const
        if kind == "fill":
            selector, text = _split_selector_value(values)
            items.append({"type": "fill", "selector": selector, "value": text})
        else:
            items.append({"type": kind, "selector": values})
        setattr(namespace, "actions", items)


def parse_args(argv=None):
    """Parse CLI options for single-design or batch browser measurement."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.set_defaults(actions=[])
    source_group = parser.add_mutually_exclusive_group(required=True)
    source_group.add_argument("--design", help="design directory written by figma_fetch.py")
    source_group.add_argument("--batch", help="JSON file path or inline JSON array of measurement cases (shares 1 Chromium launch)")
    parser.add_argument("--node-id", help="measure a specific sub-node inside an already-fetched page design")
    parser.add_argument("--url", help="page that renders the implementation (required unless --batch provides per-case url)")
    parser.add_argument("--selector", help='element to capture (default: [data-figma-node="<root id>"])')
    parser.add_argument("--viewport", help="WIDTHxHEIGHT (default: from the design size)")
    parser.add_argument("--click", dest="actions", action=_AppendInteraction, const="click", metavar="SELECTOR",
                        help="click an element before capturing (repeatable, runs in CLI order)")
    parser.add_argument("--hover", dest="actions", action=_AppendInteraction, const="hover", metavar="SELECTOR",
                        help="hover an element before capturing (repeatable, runs in CLI order)")
    parser.add_argument("--fill", dest="actions", action=_AppendInteraction, const="fill", metavar="SELECTOR=TEXT",
                        help="fill an input before capturing (repeatable, runs in CLI order)")
    parser.add_argument("--dismiss", action="append", default=[], metavar="SELECTOR",
                        help="non-fatal selector to click before actions if visible (e.g. onboarding/promo modal close)")
    parser.add_argument("--ref-bg", metavar="COLOR",
                        help="explicit backdrop colour (#rrggbb or rgb(...)) to composite transparent reference.png onto")
    parser.add_argument("--mask-nodes", action="append", default=[], metavar="ID[,ID...]",
                        help="mask dynamic media/photo node boxes from pixel diff (repeatable; yields RESTORED_WITH_GAPS)")
    parser.add_argument("--responsive", nargs="?", const="auto", default=None, metavar="W1xH1[,W2xH2...]",
                        help="also run layout-only responsive checks across extra viewports (default auto: e.g. 1280x800,1920x1080)")
    parser.add_argument("--responsive-strategy", choices=responsive.STRATEGIES, default="auto",
                        help="root width adaptation strategy for --responsive (auto, fill, capped, stepped, scale, scroll)")
    parser.add_argument("--wait-for", help="selector to wait for before capturing")
    parser.add_argument("--wait-ms", type=int, default=0, help="extra settle time after load")
    parser.add_argument("--storage-state", metavar="PATH",
                        help="Playwright storageState JSON (cookies + localStorage; auto-loads .design-restore/auth.json if present; 'none' disables)")
    parser.add_argument("--header", dest="headers", action="append", default=[], metavar="NAME:VALUE",
                        help="extra HTTP header sent ONLY to same-origin requests (repeatable, e.g. 'Authorization: Bearer ...')")
    parser.add_argument("--project", help="project root (default: current directory)")
    parser.add_argument("--channel", help="browser channel, e.g. chrome to use the installed Google Chrome")
    parser.add_argument("--executable", help="path to a Chromium executable")
    parser.add_argument("--playwright", help="path to the playwright package if it is not resolvable")
    parser.add_argument("--json", action="store_true", help="print the full report JSON instead of the summary")
    return parser.parse_args(argv)


def default_viewport(width: float, height: float) -> dict:
    w = int(round(width or 0))
    if w in DEVICE_WIDTHS or w >= 1100:
        view_w = w
    else:
        view_w = 1440
    return {"width": view_w, "height": max(800, min(int(round(height or 0)) + 200, 4000))}


def parse_viewport(value: str) -> dict:
    try:
        w, h = value.lower().split("x")
        return {"width": int(w), "height": int(h)}
    except ValueError:
        raise SkillError("ARGUMENT_INVALID", f"--viewport must look like 1440x900, got {value}") from None


def resolve_storage_state(raw_spec: str | None, root_dir: Path) -> Path | None:
    """Resolve storageState JSON path or auto-discover auth.json."""
    if raw_spec is not None:
        cleaned = str(raw_spec).strip()
        if not cleaned or cleaned.lower() == "none":
            return None
        path = safe_path(cleaned, root_dir)
        if not path.is_file():
            raise SkillError(
                "STORAGE_STATE_NOT_FOUND",
                f"storage state file not found: {cleaned}",
                "save a logged-in browser session once with "
                "`npx playwright open <url> --save-storage=.design-restore/auth.json`",
            )
        doc = read_json(path)
        if not isinstance(doc, dict):
            raise SkillError("STORAGE_STATE_INVALID", f"{cleaned} must be a Playwright storageState JSON object")
        return path
    auto_path = root_dir / ".design-restore" / "auth.json"
    if auto_path.is_file():
        doc = read_json(auto_path)
        if isinstance(doc, dict):
            return auto_path
    return None


def parse_extra_headers(raw_headers) -> dict[str, str]:
    """Parse repeatable 'Name: Value' headers into a validated dict."""
    out: dict[str, str] = {}
    if not raw_headers:
        return out
    if isinstance(raw_headers, dict):
        items = [(str(k), str(v)) for k, v in raw_headers.items()]
    else:
        items = []
        for entry in raw_headers:
            if ":" not in str(entry):
                raise SkillError("ARGUMENT_INVALID", f"--header expects 'Name: Value' (got {entry!r})",
                                 "example: --header 'Authorization: Bearer <token>'")
            k, v = str(entry).split(":", 1)
            items.append((k, v))
    for k, v in items:
        name, val = k.strip(), v.strip()
        if not name or any(ch in name or ch in val for ch in ("\r", "\n")):
            raise SkillError("ARGUMENT_INVALID", f"invalid HTTP header name or value in {k!r}")
        out[name] = val
    return out


def _unwrap_capture_result(result: dict, selector: str) -> dict:
    if result.get("status") == "ERROR":
        hints = {
            "PLAYWRIGHT_MISSING": "run `npm install --no-save playwright` in the skill folder (or the project), then "
                                  "`npx playwright install chromium`; or pass --channel chrome with Chrome installed",
            "BROWSER_LAUNCH_FAILED": "run `npx playwright install chromium`, or pass --channel chrome",
            "PAGE_UNREACHABLE": "start the dev server first and check the URL",
            "ACTION_TARGET_NOT_FOUND": "check the --click / --hover / --fill selector and ensure the trigger is rendered",
            "ACTION_TARGET_AMBIGUOUS": "make the --click / --hover / --fill selector match a single unique element",
        }
        raise SkillError(result.get("code", "CAPTURE_FAILED"), result.get("message", ""), hints.get(result.get("code"), ""))
    if result.get("status") == "SELECTOR":
        found = result.get("count")
        raise SkillError("SELECTOR_NOT_FOUND" if not found else "SELECTOR_AMBIGUOUS",
                         f"{selector} matched {found} elements, expected exactly 1",
                         'add data-figma-node="<root id>" to the element that implements the design root, '
                         "or pass --selector")
    return result


def capture(options: dict) -> dict:
    return capture_batch([options])[0]


def capture_batch(jobs: list[dict]) -> list[dict]:
    if not jobs:
        return []
    node = shutil.which("node")
    if not node:
        raise SkillError("NODE_MISSING", "Node.js is required for browser capture", "install Node.js 18+")
    first = jobs[0]
    payload = {
        "batch": jobs,
        "projectRoot": first.get("projectRoot"),
        "channel": first.get("channel"),
        "executablePath": first.get("executablePath"),
        "playwrightModule": first.get("playwrightModule"),
    }
    try:
        done = subprocess.run([node, str(CAPTURE)], input=json.dumps(payload), capture_output=True, text=True,
                              timeout=max(180, 60 * len(jobs)))
    except subprocess.TimeoutExpired:
        raise SkillError("CAPTURE_TIMEOUT", "the browser did not finish within timeout",
                         "check that the page loads; use --wait-for for slow content") from None
    line = (done.stdout or "").strip().splitlines()[-1:] or [""]
    try:
        result = json.loads(line[0])
    except ValueError:
        raise SkillError("CAPTURE_FAILED", (done.stderr or done.stdout or "no output").strip()[:400]) from None
    if result.get("status") == "ERROR":
        _unwrap_capture_result(result, first.get("selector") or "")
    raw_list = result.get("results") if result.get("status") == "BATCH" else [result]
    return [_unwrap_capture_result(r, jobs[idx].get("selector") or "") for idx, r in enumerate(raw_list)]


def blocks_of(root) -> list:
    """Children of the root (and grandchildren when the root has few), as root-relative boxes."""
    origin = (root.get("layout") or {}).get("absoluteBoundingBox") or {}
    def boxed(nodes):
        out = []
        for n in nodes:
            b = (n.get("layout") or {}).get("absoluteBoundingBox")
            if b and b.get("width", 0) >= 8 and b.get("height", 0) >= 8:
                out.append({"nodeId": n["id"], "name": n.get("name"),
                            "box": [b["x"] - origin["x"], b["y"] - origin["y"], b["width"], b["height"]]})
        return out
    level = boxed(root.get("children") or [])
    if len(level) < 3:
        level += boxed([g for c in root.get("children") or [] for g in (c.get("children") or [])])
    return level


def text_boxes(target_root, scale):
    origin = (target_root.get("layout") or {}).get("absoluteBoundingBox") or {}
    boxes = []
    for n in walk([target_root]):
        b = (n.get("layout") or {}).get("absoluteBoundingBox")
        if n.get("type") == "TEXT" and b:
            boxes.append(tuple(int(round(v * scale)) for v in
                               (b["x"] - origin["x"], b["y"] - origin["y"], b["width"], b["height"])))
    return boxes


def design_fonts(target_root) -> list:
    return sorted({(n.get("typography") or {}).get("fontFamily") for n in walk([target_root])
                   if (n.get("typography") or {}).get("fontFamily")})


def resolve_masked_nodes(raw_specs: list[str], target_root: dict, root_id: str, scale: float):
    wanted: list[str] = []
    for raw in raw_specs or []:
        for part in str(raw).split(","):
            part = part.strip()
            if not part:
                continue
            nid = normalize_node_id(part)
            if nid and nid not in wanted:
                wanted.append(nid)
    if not wanted:
        return [], set(), []
    by_id = {n["id"]: n for n in walk([target_root]) if n.get("id")}
    origin = (target_root.get("layout") or {}).get("absoluteBoundingBox") or {"x": 0, "y": 0}
    masked_nodes: list[dict] = []
    masked_subtree_ids: set[str] = set()
    mask_boxes: list[tuple[int, int, int, int]] = []
    for mid in wanted:
        if mid == root_id:
            raise SkillError("MASK_ROOT_FORBIDDEN", f"cannot mask the measured root node {root_id} itself",
                             "pass only specific dynamic image/media child node IDs to --mask-nodes")
        node = by_id.get(mid)
        if node is None:
            raise SkillError("MASK_NODE_NOT_IN_DESIGN",
                             f"masked node {mid} is not inside measured root {root_id}",
                             "pick dynamic media node IDs from outline.txt inside the measured subtree")
        masked_nodes.append({"nodeId": mid, "name": node.get("name")})
        for sub in walk([node]):
            if sub.get("id"):
                masked_subtree_ids.add(sub["id"])
        b = (node.get("layout") or {}).get("absoluteBoundingBox")
        if b and (b.get("width") or 0) > 0 and (b.get("height") or 0) > 0:
            mask_boxes.append(tuple(int(round(v * scale)) for v in (
                b["x"] - origin["x"], b["y"] - origin["y"], b["width"], b["height"]
            )))
    return masked_nodes, masked_subtree_ids, mask_boxes


def previous_report(measure_dir: Path, current: Path, target_node_id: str | None = None):
    runs = sorted(p for p in measure_dir.glob("*/report.json") if p.parent != current)
    for path in reversed(runs):
        doc = read_json(path)
        prev_target = (doc.get("measurement") or {}).get("targetNodeId")
        if target_node_id is None or prev_target in (None, target_node_id):
            return doc
    return None


def prepare_figma_task(args, root_dir: Path):
    if not args.url:
        raise SkillError("ARGUMENT_INVALID", "--url is required to measure a page")
    design_dir = safe_path(args.design, root_dir)
    design = read_json(design_dir / "design.json")
    reference_path = design_dir / "reference.png"
    if not reference_path.exists():
        raise SkillError("REFERENCE_MISSING", f"{reference_path} not found", "rerun figma_fetch.py without --no-reference")
    page_root = design["roots"][0]
    page_origin = (page_root.get("layout") or {}).get("absoluteBoundingBox") or {"x": 0, "y": 0}
    if args.node_id:
        root_id = normalize_node_id(args.node_id)
        root = next((n for n in walk(design["roots"]) if n.get("id") == root_id), None)
        if root is None:
            raise SkillError("NODE_NOT_IN_DESIGN", f"node {root_id} is not in {design_dir / 'design.json'}",
                             "pick a sub-node id from outline.txt or fetch that node directly with figma_fetch.py")
    else:
        root = page_root
        root_id = page_root["id"]
    box = (root.get("layout") or {}).get("absoluteBoundingBox") or {}
    sub_offset_x = (box.get("x") or 0) - (page_origin.get("x") or 0)
    sub_offset_y = (box.get("y") or 0) - (page_origin.get("y") or 0)
    scale = float((design.get("meta") or {}).get("referenceScale") or 2)
    masked_nodes, masked_subtree_ids, mask_boxes = resolve_masked_nodes(args.mask_nodes, root, root_id, scale)
    page_box = (page_root.get("layout") or {}).get("absoluteBoundingBox") or box
    viewport = parse_viewport(args.viewport) if args.viewport else default_viewport(
        max(box.get("width") or 0, page_box.get("width") or 0), box.get("height")
    )
    selector = args.selector or f'[data-figma-node="{root_id}"], [data-figma-node-id="{root_id}"]'

    storage_path = resolve_storage_state(getattr(args, "storage_state", None), root_dir)
    extra_headers = parse_extra_headers(getattr(args, "headers", None))

    measure_dir = design_dir / "measure"
    run_dir = measure_dir / stamp()
    suffix = 1
    while run_dir.exists():
        suffix += 1
        run_dir = measure_dir / f"{stamp()}-{suffix}"
    run_dir.mkdir(parents=True)
    actual_path = run_dir / "actual.png"

    auth_job_fields = {
        **({"storageState": str(storage_path)} if storage_path else {}),
        **({"extraHTTPHeaders": extra_headers} if extra_headers else {}),
    }
    dismiss_list = [str(s) for s in (getattr(args, "dismiss", None) or []) if str(s).strip()]
    explicit_ref_bg = getattr(args, "ref_bg", None)
    if explicit_ref_bg and not pixels.parse_css_color(explicit_ref_bg):
        raise SkillError("ARGUMENT_INVALID", f"--ref-bg must be #rrggbb or rgb(...), got {explicit_ref_bg!r}")

    source_job = {
        "url": args.url, "selector": selector, "viewport": viewport, "dpr": scale, "screenshot": str(actual_path),
        "dismiss": dismiss_list, "actions": args.actions, "waitFor": args.wait_for, "waitMs": args.wait_ms,
        "projectRoot": str(root_dir), "channel": args.channel, "executablePath": args.executable,
        "playwrightModule": args.playwright, "designFonts": design_fonts(root), **auth_job_fields,
    }
    planned_resp = (
        responsive.planned_viewports(args.responsive, viewport, root_dir, args.url)
        if args.responsive is not None else []
    )
    jobs = [source_job]
    resp_shots: dict[int, Path] = {}
    for item in planned_resp:
        tvp = item["viewport"]
        t_shot = run_dir / f"responsive-{tvp['width']}.png"
        resp_shots[tvp["width"]] = t_shot
        jobs.append({
            "url": args.url, "selector": selector, "viewport": tvp, "dpr": 1.0,
            "screenshot": None, "fullPageScreenshot": str(t_shot),
            "dismiss": dismiss_list, "actions": args.actions, "waitFor": args.wait_for, "waitMs": args.wait_ms,
            "projectRoot": str(root_dir), "channel": args.channel, "executablePath": args.executable,
            "playwrightModule": args.playwright, "designFonts": [], **auth_job_fields,
        })

    def finalize(results: list[dict], browser_launches: int = 1) -> dict:
        observed = results[0]
        resp_obs_by_w = {
            item["viewport"]["width"]: results[idx + 1]
            for idx, item in enumerate(planned_resp)
        }
        raw_ref_img = Image.open(reference_path)
        if root_id != page_root["id"]:
            crop_px = pixels.crop_box([sub_offset_x, sub_offset_y, box.get("width") or 0, box.get("height") or 0],
                                      scale, raw_ref_img.size)
            if not crop_px:
                raise SkillError("SUBNODE_EMPTY_BOUNDS", f"node {root_id} bounds lie outside reference.png")
            raw_ref_img = raw_ref_img.crop(crop_px)
        ref_has_alpha = pixels.has_transparency(raw_ref_img)
        background, ref_bg_source, ref_bg_warning = pixels.resolve_reference_background(
            explicit_ref_bg, observed.get("backdropBackground"), observed.get("background"), ref_has_alpha,
        )
        reference = pixels.flatten(raw_ref_img, background)
        actual = pixels.flatten(Image.open(actual_path), background)
        problems = []
        if pixels.is_blank(actual):
            problems.append("the captured element is a single flat colour (nothing rendered, or wrong element)")
        size_delta = {"width": round(observed["box"]["width"] - (box.get("width") or 0), 1),
                      "height": round(observed["box"]["height"] - (box.get("height") or 0), 1)}
        ref_aligned, act_aligned, padded = pixels.align(reference, actual, background)
        raw_visual = pixels.metrics(ref_aligned, act_aligned)
        if mask_boxes:
            keep_mask, mask_coverage = pixels.exclusion_mask(ref_aligned.size, mask_boxes)
            if mask_coverage >= 0.95:
                problems.append(
                    f"--mask-nodes covers {mask_coverage:.0%} of the measured area (>= 95%), leaving too little UI to measure"
                )
            visual = pixels.metrics(ref_aligned, act_aligned, keep_mask=keep_mask)
        else:
            keep_mask, mask_coverage = None, 0.0
            visual = raw_visual
        spatial_grid = pixels.spatial_grid_3x3(ref_aligned, act_aligned, keep_mask=keep_mask)
        tboxes = text_boxes(root, scale)
        ref_no_text, act_no_text = pixels.mask(ref_aligned, tboxes), pixels.mask(act_aligned, tboxes)
        masked = pixels.metrics(ref_no_text, act_no_text, keep_mask=keep_mask)
        diff_bands = diff_diagnosis.row_band_diagnosis(ref_no_text, act_no_text, scale=scale, keep_mask=keep_mask)
        diff_img = pixels.heatmap(ref_aligned, act_aligned, keep_mask=keep_mask)
        diff_path = run_dir / "diff.png"
        compare_path = run_dir / "compare.png"
        diff_img.save(diff_path)
        pixels.compose_comparison(ref_aligned, act_aligned, diff_img).save(compare_path)

        subtree_ids = {n.get("id") for n in walk([root]) if n.get("id")}
        blocks = pixels.regions(ref_aligned, act_aligned, blocks_of(root), scale, keep_mask=keep_mask)
        listing = read_json(design_dir / "graphics.json") if (design_dir / "graphics.json").exists() else {"graphics": []}
        scoped_graphics = [
            {**g, "box": [g["box"][0] - sub_offset_x, g["box"][1] - sub_offset_y, g["box"][2], g["box"][3]]}
            for g in listing.get("graphics", [])
            if g.get("nodeId") in subtree_ids and g.get("nodeId") not in masked_subtree_ids
        ]
        graphic_checks = pixels.graphics(ref_aligned, act_aligned, scoped_graphics, scale, background)
        props = property_diff.compare(design, root_id, observed["descendants"])
        observed_node_ids = {d.get("figmaNode") for d in observed.get("descendants") or [] if d.get("figmaNode")}
        covered_cluster_members = {
            mid
            for cl in (listing.get("decorativeClusters") or [])
            if cl.get("clusterId") in observed_node_ids
            for mid in (cl.get("memberIds") or [])
        }
        ignored_image_ids = masked_subtree_ids | covered_cluster_members
        if ignored_image_ids and props.get("unmatchedImages"):
            props["unmatchedImages"] = [u for u in props["unmatchedImages"] if u["nodeId"] not in ignored_image_ids]
        if covered_cluster_members and props.get("unmatchedMajor"):
            props["unmatchedMajor"] = [u for u in props["unmatchedMajor"] if u["nodeId"] not in covered_cluster_members]

        host_ctx = observed.get("hostContext") or {}
        max_sib_w = float(host_ctx.get("maxSiblingWidth") or 0.0)
        parent_cw = float(host_ctx.get("parentContentWidth") or 0.0)
        actual_w = float(observed["box"]["width"] or 0.0)
        design_w = float(box.get("width") or 0.0)
        declared_la = responsive.load_project_adaptation(root_dir, args.url) or {}
        detected_la = responsive.load_detected_project_adaptation(root_dir) or {}
        explicit_capped = (
            args.responsive_strategy == "capped"
            or declared_la.get("strategy") == "capped"
            or (args.responsive_strategy == "auto" and not declared_la.get("strategy")
                and detected_la.get("detectedStrategy") == "capped")
        )
        host_mismatch_msg = None
        if not explicit_capped and max_sib_w >= actual_w + 80.0:
            sib_label = host_ctx.get("maxSiblingSelector") or "sibling"
            host_mismatch_msg = (
                f"HOST_WIDTH_MISMATCH: measured block width is {actual_w:g}px while sibling module "
                f"({sib_label}) in the same host container spans {max_sib_w:g}px — do NOT lock container "
                "`width` or `max-width` to the Figma frame width; use `width: 100%; min-width: 0` to align with host siblings."
            )
        panel_overflows = observed.get("panelOverflows") or []
        panel_ov_msg = None
        if panel_overflows:
            sample_po = ", ".join(
                f"{p.get('childNodeId') or p['childPath']} overflows {p.get('panelNodeId') or p['panelPath']} "
                f"by +{max(p.get('overflowRightPx', 0), p.get('overflowLeftPx', 0)):g}px"
                for p in panel_overflows[:3]
            )
            panel_ov_msg = (
                f"PANEL_OVERFLOW: {len(panel_overflows)} in-flow element(s) protrude outside their styled panel border "
                f"({sample_po}) — wrap inner chip rows (`flex-wrap: wrap`) and give wide action buttons "
                "`flex: 1 1 0%; min-width: 0; max-width: 100%`."
            )

        fills_host_parent = (
            parent_cw > 0
            and abs(actual_w - parent_cw) <= max(16.0, parent_cw * 0.06)
            and (abs(parent_cw - float(viewport["width"])) > 16.0 or abs(float(viewport["width"]) - design_w) > 16.0)
        )
        non_horizontal_diffs = [
            d for d in (props.get("differences") or [])
            if d.get("property") not in ("width", "x")
        ]
        fluid_host_adapted = (
            not explicit_capped
            and not host_mismatch_msg
            and not panel_ov_msg
            and abs(size_delta["width"]) > 16.0
            and abs(size_delta["height"]) <= pixels.SIZE_TOLERANCE_PX
            and fills_host_parent
        )
        if fluid_host_adapted:
            props["differences"] = non_horizontal_diffs

        eff_size_delta = {"width": 0.0 if fluid_host_adapted else size_delta["width"], "height": size_delta["height"]}
        prescriptions = build_prescriptions(visual, eff_size_delta, props)
        if panel_ov_msg:
            prescriptions.insert(0, panel_ov_msg)
        if host_mismatch_msg:
            prescriptions.insert(0, host_mismatch_msg)
        visual_focus = build_visual_focus(visual, blocks, graphic_checks, props)

        if (design_dir / "assets.json").exists():
            assets_doc = read_json(design_dir / "assets.json")
            expected_bitmaps = sum(
                1 for a in (assets_doc.get("assets") or [])
                if a.get("nodeId") in subtree_ids and a.get("nodeId") not in masked_subtree_ids
                and (a.get("kind") == "bitmap-fill" or str(a.get("file", "")).endswith(".png"))
            )
        else:
            expected_bitmaps = sum(
                1 for f in (listing.get("bitmapFills") or [])
                if f.get("nodeId") in subtree_ids and f.get("nodeId") not in masked_subtree_ids
            )
        rendered_imgs = int(observed.get("renderedImageCount") or 0)
        asset_unused_msg = None
        if expected_bitmaps >= 3 and rendered_imgs < max(1, expected_bitmaps // 3):
            asset_unused_msg = (
                f"ASSET_UNUSED: design subtree has {expected_bitmaps} bitmap/PNG image nodes, but only "
                f"{rendered_imgs} <img>/url() elements rendered in DOM — do NOT replace exported design images "
                "with Emoji or empty placeholder boxes (even when mocking API data); import files from asset_manifest.txt."
            )
            prescriptions.insert(0, asset_unused_msg)

        unmeasured = []
        if masked_nodes:
            labels = ", ".join(f'{m["nodeId"]} "{m["name"]}"' if m.get("name") else m["nodeId"] for m in masked_nodes)
            unmeasured.append(
                f"{len(masked_nodes)} dynamic node(s) masked from pixel diff (--mask-nodes: {labels}; {mask_coverage:.1%} area)"
            )
        broken_fonts = sorted({f["family"] for f in observed.get("fonts", []) if f.get("status") == "error"})
        if broken_fonts:
            unmeasured.append(f"fonts failed to load: {', '.join(broken_fonts)}")
        missing_fonts = sorted(f for f, ok in (observed.get("fontAvailability") or {}).items() if not ok)
        if missing_fonts:
            unmeasured.append(f"design fonts not available in the page (text renders with a fallback, so text "
                              f"size/weight/line differences may come from the font): {', '.join(missing_fonts)}")
        failed_images = [r for r in observed.get("failedRequests", []) if r.get("type") in ("image", "font", "stylesheet")]
        if failed_images:
            unmeasured.append(f"{len(failed_images)} image/font/stylesheet requests failed")
        if props["unmatched"]:
            unmeasured.append(f"{len(props['unmatched'])} of {props['designItems']} design items not located in the page "
                              "(property check skipped for them; add data-figma-node)")

        issues = []
        extra_failures: list[str] = []
        overhang_clips = observed.get("overhangClipped") or []
        overhang_msg = None
        if overhang_clips:
            sample_oh = ", ".join(
                f"{o.get('nodeId') or o['path']} clipped by {o['clippedBy']} (-{o['cutPx']:g}px)"
                for o in overhang_clips[:3]
            )
            overhang_msg = (
                f"OVERHANG_CLIPPED: {len(overhang_clips)} overhanging element(s) are sliced by an ancestor "
                f"`overflow: hidden` ({sample_oh}) — set `overflow: visible` on the clipping wrapper/modal shell."
            )
        if overhang_msg:
            issues.append(overhang_msg)
            prescriptions.append(
                "overhanging decoration/button is sliced by an ancestor `overflow: hidden` (e.g. UI library Modal/Card wrapper): "
                "set `overflow: visible` on the clipping shell so top/side overhanging elements render intact."
            )
        if host_mismatch_msg:
            issues.append(host_mismatch_msg)
            extra_failures.append(host_mismatch_msg)
        if panel_ov_msg:
            issues.append(panel_ov_msg)
            extra_failures.append(panel_ov_msg)
        if asset_unused_msg:
            issues.append(asset_unused_msg)
        if props.get("deadControls"):
            dc = props["deadControls"]
            sample_dc = ", ".join(f"{d['name']} ({d['nodeId']} [{d['role']}])" for d in dc[:5])
            issues.append(
                f"INTERACTION WARNING: {len(dc)} interactive design control(s) rendered as dead static <div>/<span> "
                f"without <input>/<button> semantics or pointer interactivity: {sample_dc}"
            )
        if (not fluid_host_adapted and abs(size_delta["width"]) > pixels.SIZE_TOLERANCE_PX) or abs(size_delta["height"]) > pixels.SIZE_TOLERANCE_PX:
            issues.append(f"root size differs from design by {size_delta['width']:+g} x {size_delta['height']:+g} px")
        issues += [f"graphic {g['name']} ({g['nodeId']}) differs: {g['inkChangedRatio']:.0%} of its drawn pixels changed "
                   "(missing, redrawn, or misplaced)"
                   for g in graphic_checks if g["status"] != "ok"]
        if observed.get("pageErrors"):
            issues.append(f"{len(observed['pageErrors'])} uncaught page errors")
        if ref_bg_warning:
            issues.append(ref_bg_warning)

        fluid_host_waived = (
            fluid_host_adapted
            and not asset_unused_msg
            and not non_horizontal_diffs
            and not props.get("missingTexts")
            and not props.get("unmatchedMajor")
            and not observed.get("pageErrors")
            and all(g["status"] == "ok" for g in graphic_checks)
        )
        if fluid_host_adapted:
            unmeasured.insert(
                0,
                f"fluid layout adapted to host container width ({actual_w:g}px vs {design_w:g}px Figma baseline); "
                "horizontal pixel diff is diagnostic-only",
            )

        responsive_report = None
        if args.responsive is not None:
            tiers, base_rule = responsive.resolve_tiers_and_rule(
                args.responsive, args.responsive_strategy, viewport, observed, root_dir, args.url
            )
            tier_checks = []
            resp_files: dict[str, str] = {}
            for tier in tiers:
                tvp = tier["viewport"]
                t_obs = resp_obs_by_w[tvp["width"]]
                t_shot = resp_shots[tvp["width"]]
                res = responsive.check_tier(
                    observed, t_obs, tvp, root_id, source_viewport=viewport, rule=tier["rule"]
                )
                shot_rel = str(t_shot.relative_to(root_dir))
                resp_files[str(tvp["width"])] = shot_rel
                tier_checks.append({"tier": tier["name"], "screenshot": shot_rel, **res})
            flat_resp_issues = [iss for c in tier_checks for iss in c["issues"]]
            responsive_report = {
                "status": "FAIL" if flat_resp_issues else ("PASS" if tier_checks else "NOT_APPLICABLE"),
                "strategy": base_rule["strategy"],
                "tiers": [{"name": c["tier"], "viewport": c["viewport"], "strategy": c["strategy"],
                           "screenshot": c["screenshot"], "issues": len(c["issues"])} for c in tier_checks],
                "issues": flat_resp_issues,
                "checks": tier_checks,
            }
            if flat_resp_issues:
                by_vp: dict[str, list[str]] = {}
                for iss in flat_resp_issues:
                    vp_label = f"{iss['viewport']['width']}x{iss['viewport']['height']}"
                    if iss["kind"] not in by_vp.setdefault(vp_label, []):
                        by_vp[vp_label].append(iss["kind"])
                summary_str = "; ".join(f"{vp} ({', '.join(ks)})" for vp, ks in by_vp.items())
                msg = f"responsive layout failed: {summary_str}"
                issues.append(msg)
                extra_failures.append(msg)
                kinds_all = {iss["kind"] for iss in flat_resp_issues}
                if "responsive-not-full-width" in kinds_all or "responsive-root-not-filling" in kinds_all:
                    prescriptions.append(
                        "responsive width locked to design frame: replace hardcoded page `width: 1440px` / `max-width` "
                        "with `width: 100%; min-width: 0` so the page fills wider screens (1920+) per layout-rules.md."
                    )
                if "responsive-horizontal-overflow" in kinds_all or "responsive-content-clipped" in kinds_all:
                    prescriptions.append(
                        "responsive horizontal overflow/clipping on narrower viewport: replace fixed pixel grid columns "
                        "(e.g. `repeat(N, 336px)`) with `repeat(N, minmax(0, 1fr))` and add `min-width: 0` to flex/grid items."
                    )

        verdict = conclude(
            not problems, problems, visual, unmeasured,
            extra_failures=extra_failures, fluid_host_waived=fluid_host_waived,
        )
        history = diff_diagnosis.load_run_history(measure_dir, run_dir, root_id)
        previous = history[-1] if history else None
        delta = None
        if previous:
            delta = {"fidelity": round(visual["fidelity"] - previous["visual"]["fidelity"], 4),
                     "changedPixelRatio": round(visual["changedPixelRatio"] - previous["visual"]["changedPixelRatio"], 4),
                     "previousConclusion": previous["conclusion"],
                     **property_diff.delta(props, previous.get("properties") or {})}
        convergence = diff_diagnosis.evaluate_convergence(history, visual, props, verdict["conclusion"])
        if diff_bands.get("hint") and visual.get("changedPixelRatio", 0) > pixels.CHANGED_PIXEL_RATIO_MAXIMUM:
            prescriptions.append(f"row-band diff ({diff_bands['pattern']}): {diff_bands['hint']}")
        if convergence.get("recommendation"):
            prescriptions.insert(0, f"CONVERGENCE [{convergence['status']}]: {convergence['recommendation']}")

        visual_block = {**visual, "textMasked": masked, "spatialGrid3x3": spatial_grid, "diffBands": diff_bands}
        if masked_nodes:
            visual_block["maskedNodes"] = [m["nodeId"] for m in masked_nodes]
            visual_block["maskCoverage"] = mask_coverage
            visual_block["unmasked"] = raw_visual

        report = {
            "schemaVersion": "measure/v1",
            **verdict,
            "thresholds": {"fidelityMinimum": pixels.FIDELITY_MINIMUM,
                           "changedPixelRatioMaximum": pixels.CHANGED_PIXEL_RATIO_MAXIMUM,
                           "pixelThreshold": pixels.PIXEL_THRESHOLD},
            "visual": visual_block,
            "measurement": {"valid": not problems, "problems": problems, "targetNodeId": root_id, "url": args.url,
                            "selector": selector, "actions": args.actions,
                            "maskedNodes": [m["nodeId"] for m in masked_nodes],
                            "viewport": viewport, "dpr": scale,
                            "referenceSize": list(reference.size), "actualSize": list(actual.size),
                            "rootSizeDelta": size_delta, "padded": padded, "background": observed.get("background"),
                            "backdropBackground": observed.get("backdropBackground"),
                            "referenceBackground": pixels.format_hex(background),
                            "referenceBackgroundSource": ref_bg_source,
                            "dismissed": observed.get("dismissed") or [],
                            "renderedImageCount": rendered_imgs, "browserLaunches": browser_launches,
                            **({"auth": {
                                "storageState": str(storage_path.relative_to(root_dir)) if storage_path else None,
                                "headerNames": sorted(extra_headers.keys()),
                            }} if (storage_path or extra_headers) else {})},
            "issues": issues,
            "prescriptions": prescriptions,
            "visualFocus": visual_focus,
            "unmeasured": unmeasured,
            "blocks": blocks[:8],
            "properties": {**props, "summary": property_diff.summary(props)},
            "graphics": graphic_checks,
            **({"responsive": responsive_report} if responsive_report is not None else {}),
            "page": {"consoleErrors": observed.get("consoleErrors", [])[:10], "pageErrors": observed.get("pageErrors", [])[:10],
                     "failedRequests": observed.get("failedRequests", [])[:10]},
            "delta": delta,
            "convergence": convergence,
            "files": {
                "compare": str(compare_path.relative_to(root_dir)),
                "diff": str(diff_path.relative_to(root_dir)),
                "actual": str(actual_path.relative_to(root_dir)),
                "reference": str(reference_path.relative_to(root_dir)),
                "report": str((run_dir / "report.json").relative_to(root_dir)),
            },
        }
        write_json(run_dir / "report.json", report)
        append_log(root_dir, {"event": "measure", "design": str(design_dir.relative_to(root_dir)), "url": args.url,
                              "conclusion": report["conclusion"], "fidelity": visual["fidelity"],
                              "changedPixelRatio": visual["changedPixelRatio"],
                              "report": str((run_dir / "report.json").relative_to(root_dir))})
        return report

    return jobs, finalize


def _case_namespace(case: dict, base_args) -> argparse.Namespace:
    if not isinstance(case, dict) or not case.get("design"):
        raise SkillError("ARGUMENT_INVALID", "each --batch case must be an object with 'design'")
    actions = list(case.get("actions") or [])
    for kind in ("click", "hover", "fill"):
        val = case.get(kind)
        if not val:
            continue
        items = val if isinstance(val, list) else [val]
        for raw in items:
            if kind == "fill":
                sel, txt = _split_selector_value(str(raw))
                actions.append({"type": "fill", "selector": sel, "value": txt})
            else:
                actions.append({"type": kind, "selector": str(raw)})
    raw_resp = case.get("responsive")
    resp_val = "auto" if raw_resp is True else (str(raw_resp) if raw_resp else None)
    raw_mask = case.get("maskNodes") or case.get("mask_nodes") or []
    mask_list = [raw_mask] if isinstance(raw_mask, str) else list(raw_mask)
    base_hdrs = parse_extra_headers(getattr(base_args, "headers", None))
    case_hdrs = parse_extra_headers(case.get("headers") or case.get("header"))
    merged_hdrs = [f"{k}: {v}" for k, v in {**base_hdrs, **case_hdrs}.items()]
    ss_spec = case.get("storageState") if "storageState" in case else (
        case.get("storage_state") if "storage_state" in case else getattr(base_args, "storage_state", None)
    )
    raw_dismiss = case.get("dismiss") or []
    case_dismiss = [raw_dismiss] if isinstance(raw_dismiss, str) else list(raw_dismiss)
    merged_dismiss = list(getattr(base_args, "dismiss", None) or []) + case_dismiss
    ref_bg = (case.get("referenceBackground") or case.get("refBg") or case.get("ref_bg")
              or getattr(base_args, "ref_bg", None))
    return argparse.Namespace(
        design=case.get("design"),
        node_id=case.get("nodeId") or case.get("node_id"),
        url=case.get("url") or base_args.url,
        selector=case.get("selector"),
        viewport=case.get("viewport"),
        actions=actions,
        dismiss=merged_dismiss,
        ref_bg=ref_bg,
        mask_nodes=mask_list,
        responsive=resp_val,
        responsive_strategy=case.get("responsiveStrategy") or case.get("responsive_strategy") or "auto",
        wait_for=case.get("waitFor") or case.get("wait_for"),
        wait_ms=int(case.get("waitMs") or case.get("wait_ms") or 0),
        storage_state=ss_spec,
        headers=merged_hdrs,
        project=base_args.project,
        channel=case.get("channel") or base_args.channel,
        executable=case.get("executable") or base_args.executable,
        playwright=case.get("playwright") or base_args.playwright,
        json=base_args.json,
    )


def run_batch(args, root_dir: Path) -> int:
    """Measure multiple Figma designs/states inside one shared Chromium launch."""
    raw = args.batch.strip()
    if raw.startswith("["):
        try:
            cases = json.loads(raw)
        except ValueError as exc:
            raise SkillError("ARGUMENT_INVALID", f"invalid inline --batch JSON: {exc}") from None
    else:
        cpath = Path(raw) if Path(raw).is_absolute() else (root_dir / raw)
        if not cpath.is_file():
            raise SkillError("ARGUMENT_INVALID", f"--batch file not found: {cpath}")
        cases = read_json(cpath)
    if not isinstance(cases, list) or not cases:
        raise SkillError("ARGUMENT_INVALID", "--batch must be a non-empty JSON array of cases")

    all_jobs: list[dict] = []
    finalizers = []
    for idx, case in enumerate(cases, 1):
        c_args = _case_namespace(case, args)
        cid = str(case.get("id") or f"C{idx}")
        jobs, fin = prepare_figma_task(c_args, root_dir)
        start = len(all_jobs)
        all_jobs.extend(jobs)
        finalizers.append((cid, c_args, start, len(all_jobs), fin))

    all_results = capture_batch(all_jobs)
    summaries = []
    for cid, c_args, start, end, fin in finalizers:
        rep = fin(all_results[start:end], 1)
        vis = rep.get("visual") or {}
        summaries.append({
            "id": cid,
            "target": c_args.design,
            "url": c_args.url,
            "conclusion": rep["conclusion"],
            "fidelity": vis.get("fidelity"),
            "changedPixelRatio": vis.get("changedPixelRatio"),
            "unmeasured": rep.get("unmeasured") or [],
            "files": rep.get("files") or {},
        })

    out_doc = {"status": "OK", "browserLaunches": 1, "total": len(summaries), "results": summaries}
    if args.json:
        print(json.dumps(out_doc, ensure_ascii=False, indent=2))
    else:
        lines = [f"batch measured {len(summaries)} case(s) in 1 shared Chromium launch ({len(all_jobs)} page captures):"]
        for s in summaries:
            score = f"fidelity {s['fidelity']:.3f} / changed {s['changedPixelRatio']:.3f}"
            comp = (s.get("files") or {}).get("compare") or (s.get("files") or {}).get("actual") or ""
            lines.append(f"  [{s['id']}] {s['conclusion']} ({score}) -> {comp}")
        print("\n".join(lines))
    return 0


def main(argv=None) -> int:
    """CLI entry point for single-design or batch browser restoration measurement."""
    args = parse_args(argv)
    root_dir = project_root(args.project)
    if args.batch:
        return run_batch(args, root_dir)
    if not args.url:
        raise SkillError("ARGUMENT_INVALID", "--url is required when measuring --design")
    jobs, finalize = prepare_figma_task(args, root_dir)
    results = capture_batch(jobs)
    report = finalize(results, 1)
    print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else measure_report.render(report))
    return 0


if __name__ == "__main__":
    run_main(main)
