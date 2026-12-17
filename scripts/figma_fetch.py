#!/usr/bin/env python3
"""Read a Figma node and compile it into design facts an agent can implement from.

Outputs (in .d2c/<fileKey>_<nodeId>/):
  design.json    compiled design IR (layout, typography, paints, borders, effects, components)
  outline.txt    one line per node with text, box and ready-to-use CSS values
  skeleton.html  deterministic HTML + CSS blueprint (exact widths, 2D grids, overlays, all data-figma-node markers)
  palette.json   colors, text styles, radii, gaps and shadows used, most frequent first
  graphics.json  nodes to export as files instead of rebuilding in CSS, plus bitmap fills
  component-plan.json  candidate sections and repeated items to extract into local components
  reference.png  rendered reference at 2x, the target that measure.py compares against

Usage:
  python scripts/figma_fetch.py "https://www.figma.com/design/<fileKey>/<name>?node-id=1-23"
  python scripts/figma_fetch.py --from-json nodes.json --reference ref.png   # offline, no token
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from lib import outline, skeleton  # noqa: E402
from lib.asset_names import suggest_names  # noqa: E402
from lib.common import (SkillError, design_dir_name, get_token, now, parse_figma_url, project_root,  # noqa: E402
                        read_json, run_main, safe_path, work_dir, write_json)
from lib.design_ir import build_ir, walk  # noqa: E402
from lib.figma_api import FigmaClient  # noqa: E402
from lib.graphics import decorative_clusters, graphic_roots, image_fills, raster_roots  # noqa: E402
from lib.property_diff import interactive_roles_map  # noqa: E402

REFERENCE_SCALE = 2


def parse_args(argv=None):
    """Parse CLI arguments for fetching and compiling a Figma node."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("url", nargs="?", help="Figma link that contains node-id")
    parser.add_argument("--file-key")
    parser.add_argument("--node-id", help="e.g. 1:23 or 1-23")
    parser.add_argument("--project", help="project root (default: current directory)")
    parser.add_argument("--refresh", action="store_true", help="ignore cached Figma responses")
    parser.add_argument("--no-reference", action="store_true", help="skip rendering reference.png")
    parser.add_argument("--from-json", help="offline: a saved Figma /nodes response instead of the API")
    parser.add_argument("--reference", help="offline: an existing reference PNG rendered at 2x")
    return parser.parse_args(argv)


def resolve_target(args):
    """Resolve and normalize the target (file_key, node_id) pair from CLI arguments."""
    file_key, node_id = args.file_key, args.node_id
    if args.url:
        file_key, url_node = parse_figma_url(args.url)
        node_id = node_id or url_node
    if args.from_json and not node_id:
        payload = read_json(args.from_json)
        nodes = list((payload.get("nodes") or {}).keys())
        node_id = nodes[0] if nodes else None
        file_key = file_key or payload.get("fileKey") or "offline"
    if not file_key or not node_id:
        raise SkillError("FIGMA_TARGET_MISSING", "a Figma link with node-id (or --file-key and --node-id) is required",
                         "in Figma, right-click the frame > Copy link to selection")
    from lib.common import normalize_node_id
    return file_key, normalize_node_id(node_id)


def _collect_subblocks(root: dict, root_area: float, graphic_ids: set) -> list:
    """Drill through full-page shell wrappers (>=65% of page area) so mid-level business regions surface."""
    blocks = []

    def visit(container: dict, depth: int) -> None:
        for child in container.get("children") or []:
            if not isinstance(child, dict) or child.get("id") in graphic_ids:
                continue
            sub_nodes = list(walk([child]))
            if len(sub_nodes) < 4:
                continue
            cbox = child.get("source") or {}
            cw, ch = float(cbox.get("width") or 0), float(cbox.get("height") or 0)
            c_area = cw * ch
            if depth < 3 and root_area > 0 and c_area >= root_area * 0.65 and child.get("children"):
                visit(child, depth + 1)
                continue
            first_text = next(
                ((n.get("characters") or "").strip().replace("\n", " ")[:48]
                 for n in sub_nodes if n.get("type") == "TEXT" and (n.get("characters") or "").strip()),
                None,
            )
            entry = {
                "nodeId": child.get("id"),
                "name": child.get("name"),
                "size": f"{round(cw)}x{round(ch)}",
                "nodes": len(sub_nodes),
            }
            if first_text:
                entry["previewText"] = first_text
            blocks.append(entry)

    visit(root, 0)
    return blocks


def component_plan(root: dict, graphic_ids: set, blocks: list | None = None) -> dict:
    """Suggest business boundaries, independent of the preview's size and ten-item display limit."""
    if blocks is None:
        box = root.get("source") or (root.get("layout") or {}).get("absoluteBoundingBox") or {}
        blocks = _collect_subblocks(root, (box.get("width") or 0) * (box.get("height") or 0), graphic_ids)
    repeated = []
    excluded = set(interactive_roles_map(root)) | graphic_ids

    def children(parent):
        # Layout inference can place siblings in synthetic rows. Those are not business boundaries.
        for child in parent.get("children") or []:
            if child.get("synthetic"):
                excluded.add(child["id"])
                yield from children(child)
            else:
                yield child

    def visit(parent):
        # Group only siblings. Different strings, ratings and icon counts can be data in one item.
        groups = {}
        content = 0
        for child in children(parent):
            nid = child["id"]
            if nid in excluded:
                continue
            if child["type"] == "TEXT" or any(p.get("type") == "IMAGE" for p in child.get("fills") or []):
                content += 1
            if not child.get("children"):
                continue
            count = visit(child)
            content += count
            if count < 2:
                continue
            comp = child.get("component") or {}
            main = comp.get("componentSetName") or comp.get("componentId")
            label = re.sub(r"[\s_-]*\d+$", "", child.get("name") or "").lower()
            shape = tuple("graphic" if c["id"] in graphic_ids else c["type"] for c in child["children"])
            groups.setdefault(main or (label, shape), []).append(child)
        for siblings in groups.values():
            if len(siblings) > 1:
                ids = [n["id"] for n in siblings]
                repeated.append({"parentId": parent["id"], "nodeIds": ids, "name": siblings[0].get("name")})
                excluded.update(ids)
        return content

    visit(root)
    sections = [b for b in blocks if b["nodeId"] not in excluded and b.get("previewText")]
    return {"rootId": root["id"], "sections": sections, "repeatedGroups": repeated,
            "splitRecommended": bool(repeated or len(sections) >= 2)}


def describe(ir, graphics, fills, root, sub_blocks=None):
    """Build a concise JSON summary of the compiled node bundle and sub-block hints."""
    nodes = list(walk(ir["roots"]))
    box = outline.root_box(ir) or {}
    root_w, root_h = float(box.get("width") or 0), float(box.get("height") or 0)
    def _instance_label(n: dict) -> str:
        comp = n.get("component") or {}
        main = comp.get("componentSetName") or comp.get("componentName")
        return f"{n.get('name')} (main: {main})" if main and main != n.get("name") else n.get("name")

    instances = sorted({_instance_label(n) for n in nodes if n.get("type") == "INSTANCE"})
    root_layout_mode = (root.get("layout") or {}).get("layoutMode") or "NONE"
    root_auto_layout = root_layout_mode in ("HORIZONTAL", "VERTICAL")
    out = {
        "nodeId": root.get("id"),
        "name": root.get("name"),
        "size": {"width": box.get("width"), "height": box.get("height")},
        "rootAutoLayout": root_auto_layout,
        "nodes": len(nodes),
        "texts": sum(1 for n in nodes if n.get("type") == "TEXT"),
        "graphics": len(graphics),
        "bitmapFills": len(fills),
        "componentInstances": instances[:40],
        "warnings": ir["metadata"]["warnings"],
        "hiddenNodesSkipped": len(ir["metadata"]["hiddenNodesFiltered"]),
    }
    if len(nodes) > 50 and sub_blocks is None:
        sub_blocks = _collect_subblocks(root, root_w * root_h, {g["nodeId"] for g in graphics})
    if len(nodes) > 50 and sub_blocks:
        out["suggestedSubBlocks"] = sub_blocks[:10]
    if root_w >= 1000 and root_h >= 900 and len(nodes) > 50:
        out["sceneBoardHint"] = (
            "Full-page scene board detected: if the PRD/user only covers one sub-region or modal inside this page, "
            "run figma_fetch.py & export_assets.py directly on that sub-block's nodeId (see suggestedSubBlocks) "
            "— or pass --node-id <subNodeId> to measure.py — so skeleton.html stays small and focused."
        )
    return out


def compile_node_bundle(root_dir: Path, file_key: str, node_id: str, entry: dict, payload_meta: dict | None = None):
    """Compile one Figma node entry into design.json, outline.txt, skeleton.html, palette.json and graphics.json."""
    if not entry or not isinstance(entry.get("document"), dict):
        raise SkillError("FIGMA_NOT_FOUND", f"node {node_id} is not in the response",
                         "check the node-id; the frame may have been deleted or moved to another file")
    ir = build_ir({"nodes": {node_id: entry}})
    if not ir["roots"]:
        raise SkillError("FIGMA_NODE_HIDDEN", f"node {node_id} is hidden in Figma", "pick a visible frame")
    root = ir["roots"][0]

    out = safe_path(Path(work_dir(root_dir)) / design_dir_name(file_key, node_id), root_dir)
    out.mkdir(parents=True, exist_ok=True)

    css_ids = []
    roots = graphic_roots(ir, css_ids)
    rasters = raster_roots(ir, roots)
    members = {m for ms in roots.values() for m in ms}
    index = {n["id"]: n for n in walk(ir["roots"])}
    origin = outline.root_box(ir) or {"x": 0, "y": 0}
    graphics, css_shapes = [], []
    for graphic_id in [*roots, *css_ids]:
        node = index[graphic_id]
        box = (node.get("layout") or {}).get("absoluteBoundingBox") or {}
        is_css = graphic_id not in roots
        if is_css and node["type"] == "LINE":
            # The geometric height of a divider is zero. Measure the actual painted stroke.
            box = node["source"].get("absoluteRenderBounds") or {**box, "height": node["border"]["strokeWeight"]}
        target = css_shapes if is_css else graphics
        target.append({
            "nodeId": graphic_id, "name": node.get("name"), "type": node.get("type"),
            "format": "css" if is_css else ("png" if graphic_id in rasters else "svg"),
            "box": [box.get("x", 0) - origin["x"], box.get("y", 0) - origin["y"], box.get("width"), box.get("height")],
            "componentInstance": node.get("type") == "INSTANCE",
        })
    fills = image_fills(ir, members)
    clusters = decorative_clusters(ir, roots)

    pmeta = payload_meta or {}
    meta = {"fileKey": file_key, "nodeId": node_id, "fetchedAt": now(),
            "figma": {k: pmeta.get(k) for k in ("name", "lastModified", "version") if pmeta.get(k)},
            "referenceScale": REFERENCE_SCALE}
    write_json(out / "design.json", {**ir, "meta": meta})
    (out / "outline.txt").write_text(outline.render(ir), encoding="utf-8")
    (out / "skeleton.html").write_text(skeleton.render_skeleton(ir), encoding="utf-8")
    write_json(out / "palette.json", outline.palette(ir))
    listing = {"graphics": graphics, "cssShapes": css_shapes, "bitmapFills": fills, "decorativeClusters": clusters}
    suggestions = suggest_names(ir, listing)
    write_json(out / "graphics.json", listing)
    area = (origin.get("width") or 0) * (origin.get("height") or 0)
    blocks = _collect_subblocks(root, area, set(roots))
    plan = component_plan(root, set(roots), blocks)
    write_json(out / "component-plan.json", plan)
    summary = describe(ir, graphics, fills, root, blocks)
    summary["componentPlan"] = {"splitRecommended": plan["splitRecommended"],
                                "sections": len(plan["sections"]), "repeatedGroups": len(plan["repeatedGroups"])}
    summary["assetNamesToReview"] = sum(item["needsNameReview"] for item in suggestions.values())
    return out, summary


def update_reference_scale(out_dir: Path, actual_scale: float) -> None:
    """Update `meta.referenceScale` in an already-written design.json when reference rendering degrades scale."""
    dpath = out_dir / "design.json"
    if not dpath.is_file():
        return
    doc = read_json(dpath)
    meta = doc.setdefault("meta", {})
    if meta.get("referenceScale") != actual_scale:
        meta["referenceScale"] = actual_scale
        write_json(dpath, doc)


def fetch_reference_with_fallback(client: FigmaClient, file_key: str, node_id: str, out_dir: Path,
                                  preferred_scale: float = REFERENCE_SCALE) -> float:
    """Render and download `reference.png`, falling back from 2x to 1x if an oversized frame exceeds 2x limits."""
    reference = out_dir / "reference.png"
    scales = [preferred_scale, 1] if preferred_scale > 1 else [preferred_scale]
    last_err: SkillError | None = None
    for idx, sc in enumerate(scales):
        has_fallback = idx + 1 < len(scales)
        try:
            urls = client.images(file_key, [node_id], fmt="png", scale=sc, fast_degrade=has_fallback)
            url = urls.get(node_id)
            if not url:
                raise SkillError("FIGMA_RENDER_FAILED", "Figma returned no reference image for the node")
            client.download(url, reference)
            update_reference_scale(out_dir, sc)
            return sc
        except SkillError as err:
            last_err = err
            if has_fallback and (err.code == "FIGMA_RENDER_FAILED"
                                 or getattr(err, "http_status", None) in (0, 400, 408, 413, 500, 502, 503, 504)):
                client.layered_fallbacks += 1
                continue
            raise
    raise last_err or SkillError("FIGMA_RENDER_FAILED", "Figma returned no reference image for the node")


def main(argv=None, client: FigmaClient | None = None) -> int:
    """CLI entry point: fetch or load a Figma node, compile IR artifacts, and print summary."""
    args = parse_args(argv)
    root_dir = project_root(args.project)
    file_key, node_id = resolve_target(args)

    if args.from_json:
        payload = read_json(args.from_json)
    else:
        client = client or FigmaClient(get_token(), cache_dir=work_dir(root_dir) / "cache", refresh=args.refresh)
        payload = client.nodes(file_key, [node_id])
    entry = (payload.get("nodes") or {}).get(node_id)
    out, desc = compile_node_bundle(root_dir, file_key, node_id, entry, payload)

    reference = out / "reference.png"
    if args.reference:
        shutil.copyfile(args.reference, reference)
    elif client and not args.no_reference:
        fetch_reference_with_fallback(client, file_key, node_id, out, REFERENCE_SCALE)

    summary = {"status": "OK", "designDir": str(out.relative_to(root_dir)), **desc,
               "reference": reference.exists(),
               "figmaRequests": client.requests if client else 0, "cacheHits": client.cache_hits if client else 0,
               **({"layeredFallbacks": client.layered_fallbacks} if (client and client.layered_fallbacks) else {}),
               "next": "read component-plan.json, outline.txt and skeleton.html; plan separate business files; "
                       "run detect_project.py; review graphics.json names against reference.png, supply ambiguous "
                       "names in asset-names.json, then export with export_assets.py"}
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    run_main(main)
