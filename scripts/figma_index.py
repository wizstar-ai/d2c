#!/usr/bin/env python3
"""Build a lightweight catalog of Pages, Sections and Frames for requirement mapping and task splitting.

Use this when the user gives:
  1. A PRD / requirement list plus a whole Figma file URL (with or without node-id) or a large Section;
  2. A very tall full-page Frame that should be split into sub-blocks before restoring.

Outputs (in .design-restore/<fileKey>_index/ or .design-restore/<fileKey>_index_<nodeId>/):
  index.txt     compact human/agent-readable catalog: #nodeId TYPE "name" WxH children=N texts=[...]
  index.json    structured catalog tree for programmatic inspection
  thumbnails/   optional 1x PNG previews when --thumbnails <id1,id2> is passed to disambiguate drafts

Usage:
  python scripts/figma_index.py "https://www.figma.com/design/<fileKey>/<name>"
  python scripts/figma_index.py "https://www.figma.com/design/<fileKey>/<name>?node-id=99-1" --depth 3
  python scripts/figma_index.py "https://www.figma.com/design/<fileKey>/<name>" --thumbnails 10:2,10:8
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

from lib.common import (SkillError, design_dir_name, get_token, normalize_node_id, now,  # noqa: E402
                        parse_figma_url, project_root, read_json, run_main, safe_path, slug,
                        work_dir, write_json)
from lib.figma_api import FigmaClient  # noqa: E402

CONTAINER_TYPES = {"CANVAS", "SECTION", "FRAME", "COMPONENT", "COMPONENT_SET", "GROUP", "INSTANCE"}
FRAME_LIKE_TYPES = {"FRAME", "COMPONENT", "COMPONENT_SET"}


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("url", nargs="?", help="Figma file or node link (node-id is optional)")
    parser.add_argument("--file-key", help="Figma file key when URL is not given")
    parser.add_argument("--node-id", help="drill down into a specific Page, Section or large Frame")
    parser.add_argument("--depth", type=int, help="API traversal depth (default: 2 for whole file, 3 for --node-id)")
    parser.add_argument("--thumbnails", help="comma-separated candidate node ids to render 1x PNG previews")
    parser.add_argument("--project", help="project root (default: current directory)")
    parser.add_argument("--refresh", action="store_true", help="ignore cached Figma responses")
    parser.add_argument("--from-json", help="offline: saved Figma /files or /nodes JSON")
    return parser.parse_args(argv)


def resolve_target(args):
    file_key, node_id = args.file_key, args.node_id
    if args.url:
        url_key, url_node = parse_figma_url(args.url)
        file_key = file_key or url_key
        node_id = node_id or url_node
    if args.from_json and not file_key:
        file_key = "offline"
    if not file_key:
        raise SkillError("FIGMA_TARGET_MISSING", "a Figma file link (or --file-key) is required",
                         "pass https://www.figma.com/design/<fileKey>/<name>")
    return file_key, (normalize_node_id(node_id) if node_id else None)


def _node_size(node: Dict[str, Any]) -> Optional[Dict[str, int]]:
    box = node.get("absoluteBoundingBox") or {}
    size = node.get("size") or {}
    w = box.get("width") if box.get("width") is not None else size.get("x")
    h = box.get("height") if box.get("height") is not None else size.get("y")
    if isinstance(w, (int, float)) and isinstance(h, (int, float)):
        return {"width": int(round(w)), "height": int(round(h))}
    return None


def _collect_texts(node: Dict[str, Any], limit: int = 5) -> List[str]:
    found: List[str] = []
    seen = set()
    stack = [node]
    while stack and len(found) < limit:
        cur = stack.pop(0)
        if not isinstance(cur, dict) or cur.get("visible", True) is False:
            continue
        if cur.get("type") == "TEXT":
            raw = " ".join((cur.get("characters") or "").split()).strip()
            if raw:
                snippet = raw[:40] + ("…" if len(raw) > 40 else "")
                if snippet not in seen:
                    seen.add(snippet)
                    found.append(snippet)
        children = cur.get("children") or []
        if isinstance(children, list):
            stack.extend(c for c in children if isinstance(c, dict))
    return found


def _unexpanded_sections(doc: Dict[str, Any]) -> List[str]:
    ids: List[str] = []
    for page in doc.get("children") or []:
        if not isinstance(page, dict) or page.get("visible", True) is False:
            continue
        for child in page.get("children") or []:
            if isinstance(child, dict) and child.get("visible", True) is not False:
                if child.get("type") == "SECTION" and not child.get("children") and child.get("id"):
                    ids.append(child["id"])
    return ids


def _inject_sections(doc: Dict[str, Any], expanded: Dict[str, Any]) -> None:
    nodes_map = expanded.get("nodes") or {}
    for page in doc.get("children") or []:
        if not isinstance(page, dict):
            continue
        new_children = []
        for child in page.get("children") or []:
            if isinstance(child, dict) and child.get("id") in nodes_map:
                rep = (nodes_map[child["id"]] or {}).get("document")
                new_children.append(rep if isinstance(rep, dict) else child)
            else:
                new_children.append(child)
        if "children" in page:
            page["children"] = new_children


def _node_box_dict(node: Dict[str, Any]) -> Optional[Dict[str, float]]:
    box = node.get("absoluteBoundingBox") or {}
    try:
        x, y = float(box["x"]), float(box["y"])
        w, h = float(box["width"]), float(box["height"])
    except (KeyError, TypeError, ValueError):
        return None
    if w <= 0 or h <= 0:
        return None
    return {"x": x, "y": y, "width": w, "height": h}


def _attach_nearby_siblings(sub_entries: List[Dict[str, Any]], raw_children: List[Dict[str, Any]]) -> None:
    """Attach small overhanging sibling controls (e.g. external modal close buttons, floating badges)
    to their nearby primary Frame/Modal so drill-down never drops external close/anchor siblings."""
    by_id = {c.get("id"): c for c in raw_children if isinstance(c, dict) and c.get("id")}
    boxes = {cid: _node_box_dict(c) for cid, c in by_id.items()}
    entry_by_id = {e["id"]: e for e in sub_entries if e.get("id")}
    primaries = [
        (cid, boxes[cid]) for cid in entry_by_id
        if boxes.get(cid) and boxes[cid]["width"] >= 240 and boxes[cid]["height"] >= 120
    ]
    if not primaries:
        return
    for cid, cnode in by_id.items():
        sbox = boxes.get(cid)
        if not sbox:
            continue
        sw, sh = sbox["width"], sbox["height"]
        if not (16 <= sw <= 120 and 16 <= sh <= 120):
            continue
        s_area = sw * sh
        best_pid, best_dist = None, None
        for pid, pbox in primaries:
            if pid == cid:
                continue
            p_area = pbox["width"] * pbox["height"]
            if p_area <= 0 or s_area / p_area > 0.15:
                continue
            dx = max(0.0, pbox["x"] - (sbox["x"] + sw), sbox["x"] - (pbox["x"] + pbox["width"]))
            dy = max(0.0, pbox["y"] - (sbox["y"] + sh), sbox["y"] - (pbox["y"] + pbox["height"]))
            dist = (dx * dx + dy * dy) ** 0.5
            # Must sit outside (or straddling edge of) primary frame within 96px
            fully_inside = (
                sbox["x"] >= pbox["x"] and sbox["y"] >= pbox["y"]
                and sbox["x"] + sw <= pbox["x"] + pbox["width"]
                and sbox["y"] + sh <= pbox["y"] + pbox["height"]
            )
            if not fully_inside and dist <= 96.0 and (best_dist is None or dist < best_dist):
                best_pid, best_dist = pid, dist
        if best_pid:
            pbox = boxes[best_pid]
            entry_by_id[best_pid].setdefault("attachedSiblings", []).append({
                "id": cid,
                "name": cnode.get("name"),
                "size": {"width": round(sw), "height": round(sh)},
                "offsetFromTarget": {
                    "dx": round(sbox["x"] - pbox["x"]),
                    "dy": round(sbox["y"] - pbox["y"]),
                },
            })


def _summarize_tree(node: Dict[str, Any], max_container_level: int, stats: Dict[str, int],
                    level: int = 0, *, drilldown: bool = False) -> Optional[Dict[str, Any]]:
    if not isinstance(node, dict):
        return None
    if node.get("visible", True) is False:
        stats["hiddenSkipped"] += 1
        return None
    ntype = node.get("type") or "UNKNOWN"
    if ntype == "CANVAS":
        stats["pages"] += 1
    elif ntype == "SECTION":
        stats["sections"] += 1
    elif ntype in FRAME_LIKE_TYPES:
        stats["frames"] += 1

    raw_children = [c for c in (node.get("children") or []) if isinstance(c, dict)]
    visible_children = []
    for c in raw_children:
        if c.get("visible", True) is False:
            stats["hiddenSkipped"] += 1
        else:
            visible_children.append(c)

    entry: Dict[str, Any] = {
        "id": node.get("id"),
        "name": node.get("name"),
        "type": "PAGE" if ntype == "CANVAS" else ntype,
    }
    size = _node_size(node)
    if size:
        entry["size"] = size
    entry["childCount"] = len(visible_children)
    texts = _collect_texts(node) if ntype not in ("DOCUMENT", "CANVAS", "SECTION") else []
    if texts:
        entry["texts"] = texts

    # In whole-file mode, stop at the top-level Frame/Component boundary (expand Pages and nested Sections only);
    # in drill-down mode (--node-id), expand sub-blocks inside the target Frame so tall pages can be split.
    if drilldown:
        should_expand = level < max_container_level
    else:
        should_expand = level < max_container_level and ntype in ("DOCUMENT", "CANVAS", "SECTION")
    if should_expand and visible_children:
        sub = []
        for child in visible_children:
            if child.get("type") in CONTAINER_TYPES:
                item = _summarize_tree(child, max_container_level, stats, level + 1, drilldown=drilldown)
                if item:
                    sub.append(item)
        if sub:
            _attach_nearby_siblings(sub, visible_children)
            entry["children"] = sub
    return entry


def _render_lines(entries: List[Dict[str, Any]], indent: int = 0) -> List[str]:
    lines: List[str] = []
    for item in entries:
        quote = lambda v: json.dumps(v, ensure_ascii=False)
        head = f"{'  ' * indent}[{item['type']}] #{item['id']} {quote(item.get('name'))}"
        if item.get("size"):
            head += f" {item['size']['width']}x{item['size']['height']}"
        if item.get("childCount"):
            head += f" children={item['childCount']}"
        if item.get("texts"):
            head += f" texts={quote(item['texts'])}"
        if item.get("attachedSiblings"):
            sib_desc = ", ".join(
                f"#{s['id']} {quote(s.get('name'))} {s['size']['width']}x{s['size']['height']}"
                f"(dx={s['offsetFromTarget']['dx']:+d},dy={s['offsetFromTarget']['dy']:+d})"
                for s in item["attachedSiblings"]
            )
            head += f" attachedSiblings=[{sib_desc}]"
        lines.append(head)
        if item.get("children"):
            lines.extend(_render_lines(item["children"], indent + 1))
    return lines


def main(argv=None, client=None) -> int:
    args = parse_args(argv)
    root_dir = project_root(args.project)
    file_key, node_id = resolve_target(args)
    folder = f"{file_key}_index" if not node_id else f"{design_dir_name(file_key, node_id)}_index"
    out = safe_path(Path(work_dir(root_dir)) / folder, root_dir)
    out.mkdir(parents=True, exist_ok=True)

    if args.from_json:
        payload = read_json(args.from_json)
    else:
        client = client or FigmaClient(get_token(), cache_dir=work_dir(root_dir) / "cache", refresh=args.refresh)
        if node_id:
            depth = args.depth or 3
            payload = client.nodes(file_key, [node_id], depth=depth)
        else:
            depth = args.depth or 2
            payload = client.file(file_key, depth=depth)
            section_ids = _unexpanded_sections(payload.get("document") or {})
            if section_ids:
                expanded = client.nodes(file_key, section_ids, depth=2)
                _inject_sections(payload["document"], expanded)

    stats = {"pages": 0, "sections": 0, "frames": 0, "hiddenSkipped": 0}
    roots: List[Dict[str, Any]] = []
    if "nodes" in payload and isinstance(payload["nodes"], dict):
        targets = [node_id] if (node_id and node_id in payload["nodes"]) else list(payload["nodes"].keys())
        for tid in targets:
            doc = (payload["nodes"].get(tid) or {}).get("document")
            if isinstance(doc, dict):
                item = _summarize_tree(doc, max_container_level=2, stats=stats, level=0, drilldown=True)
                if item:
                    roots.append(item)
    elif isinstance(payload.get("document"), dict):
        for page in payload["document"].get("children") or []:
            item = _summarize_tree(page, max_container_level=5, stats=stats, level=0, drilldown=False)
            if item:
                roots.append(item)
    else:
        raise SkillError("FIGMA_BAD_RESPONSE", "payload contains neither document nor nodes")

    thumbnails = []
    if args.thumbnails and client:
        thumb_ids = [normalize_node_id(x) for x in args.thumbnails.split(",") if x.strip()]
        thumb_dir = safe_path(out / "thumbnails", root_dir)
        urls = client.images(file_key, thumb_ids, fmt="png", scale=1)
        for tid in thumb_ids:
            if urls.get(tid):
                target = safe_path(thumb_dir / f"{slug(tid)}.png", root_dir)
                client.download(urls[tid], target)
                thumbnails.append({"nodeId": tid, "file": str(target.relative_to(root_dir))})

    header = (
        f"# Figma Catalog — fileKey={file_key}" + (f" root={node_id}" if node_id else "") + "\n"
        "# Format: [TYPE] #nodeId \"name\" WxH children=N texts=[preview...]\n"
        "# Use this catalog to map PRD requirements to nodeIds or split a tall Frame into sub-tasks.\n"
    )
    index_txt_path = out / "index.txt"
    index_json_path = out / "index.json"
    index_txt_path.write_text(header + "\n".join(_render_lines(roots)) + "\n", encoding="utf-8")
    write_json(index_json_path, {
        "fileKey": file_key,
        "rootNodeId": node_id,
        "fileName": payload.get("name"),
        "indexedAt": now(),
        "stats": stats,
        "roots": roots,
        "thumbnails": thumbnails,
    })

    summary = {
        "status": "OK",
        "fileKey": file_key,
        "fileName": payload.get("name"),
        "rootNodeId": node_id,
        **stats,
        "thumbnails": thumbnails,
        "indexTxt": str(index_txt_path.relative_to(root_dir)),
        "indexJson": str(index_json_path.relative_to(root_dir)),
        "figmaRequests": client.requests if client else 0,
        "cacheHits": client.cache_hits if client else 0,
        "next": "read index.txt; map PRD items to specific Frame nodeIds (ask the user if ambiguous or missing), "
                "then run figma_fetch.py on each confirmed nodeId",
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    run_main(main)
