"""Freeform (non-Auto-Layout) container analysis: visual layer ordering, 2D Grid / Flex inference, and overlay positioning.

Designers frequently leave frames without Auto Layout (and with reversed layer order). Without deterministic
geometry analysis, non-visual or smaller models either invert top-to-bottom DOM order, misguess column widths,
or collapse 2D grids. Every rule here derives strictly from node facts (bounds, constraints, effects, types).
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from .figma_fidelity import px as _px

Node = Dict[str, Any]

ROTATION_TOLERANCE_RAD = 0.009  # ~0.5 deg
OVERLAP_RATIO = 0.30
BACKGROUND_COVER_RATIO = 0.90
BACKGROUND_LOW_OPACITY = 0.50
AMBIENT_BLUR_RADIUS = 20.0
DECORATIVE_WIDTH_RATIO = 1.50
ATOMIC_CONTAINER_PX = 100.0
CLIP_CONTAINER_PX = 200.0
GRID_TOLERANCE_PX = 3.0
LEAF_SHAPE_TYPES = frozenset({"RECTANGLE", "ELLIPSE", "LINE", "REGULAR_POLYGON", "STAR", "POLYGON"})


def _box(node: Node) -> Tuple[float, float, float, float]:
    src = node.get("source") or {}
    abb = (node.get("layout") or {}).get("absoluteBoundingBox") or {}
    x = src.get("x") if src.get("x") is not None else (abb.get("x") or 0.0)
    y = src.get("y") if src.get("y") is not None else (abb.get("y") or 0.0)
    w = src.get("width") if src.get("width") is not None else (abb.get("width") or 0.0)
    h = src.get("height") if src.get("height") is not None else (abb.get("height") or 0.0)
    return float(x or 0), float(y or 0), float(w or 0), float(h or 0)


def _has_text(node: Node) -> bool:
    if node.get("type") == "TEXT":
        return True
    return any(_has_text(c) for c in (node.get("children") or []) if isinstance(c, dict))


def _has_image_fill(node: Node) -> bool:
    return any(
        isinstance(f, dict) and f.get("type") == "IMAGE" and f.get("visible", True) is not False
        for f in (node.get("fills") or [])
    )


def _has_visible_box_paint(node: Node) -> bool:
    for f in (node.get("fills") or []):
        if isinstance(f, dict) and f.get("visible", True) is not False and f.get("type") != "IMAGE":
            return True
    border = node.get("border") or {}
    for s in (border.get("strokes") or node.get("strokes") or []):
        if isinstance(s, dict) and s.get("visible", True) is not False:
            return True
    return False


def _clear_composite_flag(node: Node) -> None:
    asset = node.get("asset")
    if isinstance(asset, dict):
        asset["decorativeCompositeCandidate"] = False


def should_skip_classifier(node: Node) -> bool:
    """Return True when a container is atomic, small-clipped, or a pure vector composite."""
    _, _, w, h = _box(node)
    if w <= ATOMIC_CONTAINER_PX and h <= ATOMIC_CONTAINER_PX:
        return True
    if node.get("clipsContent") and w <= CLIP_CONTAINER_PX and h <= CLIP_CONTAINER_PX:
        return True
    visible_boxes = [
        c for c in (node.get("children") or [])
        if isinstance(c, dict) and c.get("visible") is not False
        and c.get("type") in {"FRAME", "INSTANCE", "COMPONENT"}
    ]
    if len(visible_boxes) >= 4:
        return False
    asset = node.get("asset") or {}
    if not _has_text(node) and (asset.get("vectorOnlySubtree") or asset.get("decorativeCompositeCandidate")):
        return True
    return False


def _is_background(child: Node, horizontal: str, vertical: str, pw: float, ph: float) -> bool:
    if horizontal == "LEFT_RIGHT" and vertical == "TOP_BOTTOM":
        return True
    _, _, w, h = _box(child)
    covers = pw > 0 and ph > 0 and w >= pw * BACKGROUND_COVER_RATIO and h >= ph * BACKGROUND_COVER_RATIO
    if covers and not _has_text(child):
        children = [c for c in (child.get("children") or []) if isinstance(c, dict)]
        if not children:
            return True
        if all(c.get("type") in {"RECTANGLE", "ELLIPSE", "VECTOR", "LINE"} and not c.get("children") for c in children):
            if not any(_has_image_fill(c) for c in children):
                return True
    return (child.get("opacity", 1.0) or 0) < BACKGROUND_LOW_OPACITY and covers


def _is_decorative(child: Node, pw: float) -> bool:
    for eff in child.get("effects") or []:
        if (isinstance(eff, dict) and eff.get("type") == "LAYER_BLUR"
                and eff.get("blurType") != "PROGRESSIVE"
                and float(eff.get("radius") or 0) >= AMBIENT_BLUR_RADIUS):
            return True
    _, _, w, _ = _box(child)
    if pw > 0 and w > pw * DECORATIVE_WIDTH_RATIO and not child.get("clipsContent"):
        return True
    if child.get("type") == "GROUP":
        children = [c for c in (child.get("children") or []) if isinstance(c, dict)]
        if children and all(c.get("type") == "VECTOR" for c in children):
            return True
    return False


def _classify_single(child: Node, pw: float, ph: float, behind_content: bool = True) -> str:
    layout = child.get("layout") or {}
    constraints = layout.get("constraints") or {}
    horizontal = constraints.get("horizontal", "LEFT")
    vertical = constraints.get("vertical", "TOP")

    if _is_decorative(child, pw):
        return "decorative"
    # Full-panel background plates sitting behind content in Figma's layer stack stay in 'background'
    # even when flipped 180 deg (rotation=pi), given SCALE constraints, or marked ABSOLUTE; full-bleed
    # layers placed ABOVE content (e.g. modal dimmers) fall through to 'overlap' so they stay on top.
    if behind_content and _is_background(child, horizontal, vertical, pw, ph):
        return "background"
    if layout.get("positionSource") == "layoutPositioning":
        return "overlap"
    if abs(float(child.get("rotation") or 0)) > ROTATION_TOLERANCE_RAD:
        return "preserve_absolute"
    if horizontal in {"RIGHT", "SCALE"} or vertical in {"BOTTOM", "SCALE"}:
        return "preserve_absolute"
    if _is_background(child, horizontal, vertical, pw, ph):
        return "overlap"
    if child.get("type") in LEAF_SHAPE_TYPES and not child.get("children") and not _has_image_fill(child):
        return "preserve_absolute"
    return "_candidate"


def _overlap_area(a: Node, b: Node) -> float:
    ax, ay, aw, ah = _box(a)
    bx, by, bw, bh = _box(b)
    left, top = max(ax, bx), max(ay, by)
    right, bottom = min(ax + aw, bx + bw), min(ay + ah, by + bh)
    if right <= left or bottom <= top:
        return 0.0
    return (right - left) * (bottom - top)


def classify_children(parent: Node, children: List[Node]) -> Dict[str, List[Node]]:
    """Partition freeform children into background, decorative, content, overlap, and preserve_absolute buckets."""
    _, _, pw, ph = _box(parent)
    buckets: Dict[str, List[Node]] = {
        "background": [], "decorative": [], "content": [], "overlap": [], "preserve_absolute": [],
    }
    candidates: List[Node] = []
    seen_content = False
    for child in children:
        cat = _classify_single(child, pw, ph, behind_content=not seen_content)
        if cat == "_candidate":
            candidates.append(child)
            if _has_text(child) or child.get("children"):
                seen_content = True
        else:
            buckets[cat].append(child)

    demoted = set()
    for i, a in enumerate(candidates):
        _, _, aw, ah = _box(a)
        area_a = aw * ah
        for j in range(i + 1, len(candidates)):
            b = candidates[j]
            _, _, bw, bh = _box(b)
            area_b = bw * bh
            min_area = min(area_a, area_b)
            if min_area <= 0:
                continue
            if _overlap_area(a, b) / min_area <= OVERLAP_RATIO:
                continue
            # Prefer keeping the main text-bearing or larger container in content flow, and float the smaller badge/cap.
            a_text, b_text = _has_text(a), _has_text(b)
            if a_text and not b_text:
                demoted.add(id(b))
            elif b_text and not a_text:
                demoted.add(id(a))
            elif area_a >= area_b * 2:
                demoted.add(id(b))
            elif area_b >= area_a * 2:
                demoted.add(id(a))
            else:
                demoted.add(id(a))
                demoted.add(id(b))

    for child in candidates:
        if id(child) in demoted:
            buckets["overlap"].append(child)
        else:
            buckets["content"].append(child)
    return buckets


def _try_grid(parent: Node, nodes: List[Node]) -> Optional[Dict[str, Any]]:
    """Detect 1D or 2D equal-size card grids (e.g. 5 columns x 2 rows)."""
    if len(nodes) < 2:
        return None
    boxes = [_box(n) for n in nodes]
    ws, hs = [b[2] for b in boxes], [b[3] for b in boxes]
    if min(ws) <= 0 or min(hs) <= 0:
        return None
    if max(ws) - min(ws) > GRID_TOLERANCE_PX or max(hs) - min(hs) > GRID_TOLERANCE_PX:
        return None

    # Cluster into rows by Y coordinate
    by_y = sorted(zip(boxes, nodes), key=lambda item: (item[0][1], item[0][0]))
    rows: List[List[Tuple[Tuple[float, float, float, float], Node]]] = []
    for box, node in by_y:
        if not rows or abs(box[1] - rows[-1][0][0][1]) > GRID_TOLERANCE_PX:
            rows.append([(box, node)])
        else:
            rows[-1].append((box, node))
    for row in rows:
        row.sort(key=lambda item: item[0][0])

    cols = len(rows[0])
    if cols < 2:
        return None
    if len(rows) > 1:
        if any(len(r) != cols for r in rows[:-1]) or not (1 <= len(rows[-1]) <= cols):
            return None
        # Columns in every row must align horizontally with row 0
        for r in rows[1:]:
            for c_idx, (box, _) in enumerate(r):
                if abs(box[0] - rows[0][c_idx][0][0]) > GRID_TOLERANCE_PX:
                    return None

    col_gaps = [rows[0][i][0][0] - (rows[0][i - 1][0][0] + rows[0][i - 1][0][2]) for i in range(1, cols)]
    if any(g < -GRID_TOLERANCE_PX for g in col_gaps) or (max(col_gaps) - min(col_gaps) > GRID_TOLERANCE_PX):
        return None
    row_gaps = [rows[r][0][0][1] - (rows[r - 1][0][0][1] + rows[r - 1][0][0][3]) for r in range(1, len(rows))]
    if row_gaps and (any(g < -GRID_TOLERANCE_PX for g in row_gaps) or (max(row_gaps) - min(row_gaps) > GRID_TOLERANCE_PX)):
        return None

    col_w = round(sum(ws) / len(ws))
    row_h = round(sum(hs) / len(hs))
    col_gap = max(0, round(sum(col_gaps) / len(col_gaps)))
    row_gap = max(0, round(sum(row_gaps) / len(row_gaps))) if row_gaps else 0

    px, py, pw, ph = _box(parent)
    pad_left = max(0, round(rows[0][0][0][0] - px))
    pad_top = max(0, round(rows[0][0][0][1] - py))
    right_edge = rows[0][-1][0][0] + rows[0][-1][0][2]
    bottom_edge = rows[-1][0][0][1] + rows[-1][0][0][3]
    pad_right = max(0, round((px + pw) - right_edge)) if pw > 0 else 0
    pad_bottom = max(0, round((py + ph) - bottom_edge)) if ph > 0 else 0

    content_span = cols * col_w + (cols - 1) * col_gap
    is_fluid_grid = (
        pw > 0
        and pad_left <= 64
        and pad_right <= 64
        and (content_span + pad_left + pad_right) >= pw * 0.80
    )

    parent_css: Dict[str, str] = {
        "display": "grid",
        "grid-template-columns": (
            f"repeat({cols}, minmax(0, 1fr))" if is_fluid_grid else f"repeat({cols}, {_px(col_w)})"
        ),
        "position": "relative",
        "box-sizing": "border-box",
    }
    if is_fluid_grid:
        parent_css["width"] = "100%"
    if col_gap > 0:
        parent_css["column-gap"] = _px(col_gap)
    if row_gap > 0:
        parent_css["row-gap"] = _px(row_gap)
    if any((pad_top, pad_right, pad_bottom, pad_left)):
        parent_css["padding"] = f"{_px(pad_top)} {_px(pad_right)} {_px(pad_bottom)} {_px(pad_left)}"

    ordered_nodes = [node for row in rows for _, node in row]
    child_item_css = (
        {"width": "100%", "min-width": "0", "height": _px(row_h)}
        if is_fluid_grid
        else {"width": _px(col_w), "height": _px(row_h)}
    )
    children_css = {node.get("id", str(i)): dict(child_item_css)
                    for i, node in enumerate(ordered_nodes)}
    return {"display": "grid", "ordered": ordered_nodes, "parentCss": parent_css, "childrenCss": children_css}


def _try_row_flow(parent: Node, nodes: List[Node]) -> Optional[Dict[str, Any]]:
    """Detect side-by-side non-overlapping columns of unequal width (e.g. left 512px + right 736px)."""
    if not (2 <= len(nodes) <= 12):
        return None
    ordered = sorted(nodes, key=lambda n: _box(n)[0])
    boxes = [_box(n) for n in ordered]
    for i in range(1, len(boxes)):
        if boxes[i][0] < boxes[i - 1][0] + boxes[i - 1][2] - 1.0:
            return None
    # Verify they actually sit on the same horizontal band (vertical projections overlap)
    top_max = max(b[1] for b in boxes)
    bot_min = min(b[1] + b[3] for b in boxes)
    if bot_min <= top_max:
        return None

    px, py, pw, _ = _box(parent)
    pad_l = max(0, round(boxes[0][0] - px))
    right_edge = boxes[-1][0] + boxes[-1][2]
    pad_r = max(0, round((px + pw) - right_edge)) if pw > 0 else 0
    row_span = right_edge - boxes[0][0]
    gaps = [max(0, round(boxes[i][0] - (boxes[i - 1][0] + boxes[i - 1][2]))) for i in range(1, len(boxes))]
    uniform_gap = gaps and (max(gaps) - min(gaps) <= 4)
    avg_gap = round(sum(gaps) / len(gaps)) if gaps else 0

    fills_row = pw > 0 and pad_l <= 64 and pad_r <= 64 and (row_span + pad_l + pad_r) >= pw * 0.80
    all_panels = fills_row and all(b[2] >= 180 for b in boxes)
    two_ctrl_split = (
        not all_panels
        and fills_row
        and len(boxes) == 2
        and ((boxes[0][2] < 200 and boxes[1][2] >= 220) or (boxes[1][2] < 200 and boxes[0][2] >= 220))
    )
    many_small_chips = len(boxes) >= 5 and all(b[2] <= 88 for b in boxes)

    parent_css: Dict[str, str] = {
        "display": "flex", "flex-direction": "row", "align-items": "flex-start",
        "position": "relative", "box-sizing": "border-box",
    }
    if many_small_chips:
        parent_css["flex-wrap"] = "wrap"
        parent_css["row-gap"] = "8px"

    if all_panels or two_ctrl_split:
        parent_css["width"] = "100%"
        if uniform_gap and avg_gap > 0:
            parent_css["gap"] = _px(avg_gap)
        if pad_l > 0 or pad_r > 0:
            parent_css["padding"] = f"0px {_px(pad_r)} 0px {_px(pad_l)}"

    children_css: Dict[str, Dict[str, str]] = {}
    for idx, (box, node) in enumerate(zip(boxes, ordered)):
        x, y, w, h = box
        ml = round(x - px) if idx == 0 else round(x - (boxes[idx - 1][0] + boxes[idx - 1][2]))
        mt = round(y - py)
        if all_panels:
            css: Dict[str, str] = {"flex": f"{round(w)} 1 0%", "min-width": "0"}
            if not uniform_gap and idx > 0 and ml > 0:
                css["margin-left"] = _px(ml)
        elif two_ctrl_split:
            is_wide = w >= 220
            css = {"flex": "1 1 0%", "min-width": "0"} if is_wide else {"width": _px(round(w)), "flex-shrink": "0"}
            if not uniform_gap and idx > 0 and ml > 0:
                css["margin-left"] = _px(ml)
        else:
            css = {"width": _px(round(w)), "flex-shrink": "0"}
            if ml > 0:
                css["margin-left"] = _px(ml)
        if h > 0 and (node.get("layout") or {}).get("display") not in ("flex", "grid"):
            css["height"] = _px(round(h))
        if mt > 0:
            css["margin-top"] = _px(mt)
        children_css[node.get("id", str(idx))] = css
    return {"display": "flow", "ordered": ordered, "parentCss": parent_css, "childrenCss": children_css}


def _try_column_flow(parent: Node, nodes: List[Node]) -> Optional[Dict[str, Any]]:
    """Detect vertically stacked non-overlapping sections."""
    if not nodes:
        return None
    ordered = sorted(nodes, key=lambda n: _box(n)[1])
    boxes = [_box(n) for n in ordered]
    for i in range(1, len(boxes)):
        if boxes[i][1] < boxes[i - 1][1] + boxes[i - 1][3] - 1.0:
            return None

    px, py, pw, _ = _box(parent)
    parent_css: Dict[str, str] = {
        "display": "flex", "flex-direction": "column",
        "position": "relative", "box-sizing": "border-box",
    }
    children_css: Dict[str, Dict[str, str]] = {}
    for idx, (box, node) in enumerate(zip(boxes, ordered)):
        x, y, w, h = box
        mt = max(0, round(y - py if idx == 0 else y - (boxes[idx - 1][1] + boxes[idx - 1][3])))
        left = x - px
        right = pw - left - w
        css: Dict[str, str] = {}
        if mt > 0:
            css["margin-top"] = _px(mt)
        node_fp = ((node.get("layout") or {}).get("flowParentCss") or {})
        fluid_child = (
            bool(node.get("synthetic"))
            or node_fp.get("width") == "100%"
            or (
                node.get("type") not in {"TEXT", "VECTOR"}
                and pw > 0
                and -4 <= left <= 48
                and -4 <= right <= 48
                and w >= pw * 0.82
            )
        )
        if fluid_child:
            ml, mr = max(0, round(left)), max(0, round(right))
            if node.get("synthetic") or (ml == 0 and mr == 0):
                css["width"] = "100%"
                css["min-width"] = "0"
            else:
                css["width"] = "auto"
                css["min-width"] = "0"
                css["align-self"] = "stretch"
                if ml > 0:
                    css["margin-left"] = _px(ml)
                if mr > 0:
                    css["margin-right"] = _px(mr)
        else:
            if w > 0:
                css["width"] = _px(round(w))
            centered = pw > 0 and w < pw * 0.98 and abs(left - right) <= max(4.0, pw * 0.04)
            if centered:
                css["align-self"] = "center"
            elif round(left) > 0:
                css["margin-left"] = _px(round(left))
        if (
            h > 0
            and not node.get("synthetic")
            and (node.get("layout") or {}).get("display") not in ("flex", "grid")
            and node.get("type") != "TEXT"
        ):
            css["height"] = _px(round(h))
        children_css[node.get("id", str(idx))] = css
    return {"display": "flow", "ordered": ordered, "parentCss": parent_css, "childrenCss": children_css}


def _try_row_bands(parent: Node, content: List[Node]) -> Optional[Dict[str, Any]]:
    """Split a mixed 2D freeform canvas (e.g. top headline + bottom side-by-side panels) into horizontal row bands."""
    if len(content) < 3:
        return None
    px, py, pw, _ = _box(parent)
    if pw <= 0:
        return None
    by_y = sorted(content, key=lambda n: (_box(n)[1], _box(n)[0]))
    bands: List[List[Node]] = []
    band_bottom = 0.0
    for node in by_y:
        _, ny, _, nh = _box(node)
        if not bands or ny >= band_bottom - 2.0:
            bands.append([node])
            band_bottom = ny + nh
        else:
            bands[-1].append(node)
            band_bottom = max(band_bottom, ny + nh)
    if len(bands) < 2:
        return None

    band_nodes: List[Node] = []
    for b_idx, band in enumerate(bands):
        if len(band) == 1:
            band_nodes.append(band[0])
            continue
        b_top = min(_box(n)[1] for n in band)
        b_bot = max(_box(n)[1] + _box(n)[3] for n in band)
        b_box = {"x": px, "y": b_top, "width": pw, "height": max(1.0, b_bot - b_top)}
        syn: Node = {
            "id": f"{parent.get('id', 'root')}__band{b_idx}",
            "name": f"Row Band {b_idx + 1}",
            "type": "FRAME",
            "synthetic": True,
            "visible": True,
            "source": dict(b_box),
            "layout": {
                "absoluteBoundingBox": dict(b_box),
                "sizing": {
                    "horizontal": {"mode": "FILL", "value": pw},
                    "vertical": {"mode": "HUG", "value": b_box["height"]},
                },
            },
            "children": list(band),
        }
        sub_inf = _try_grid(syn, band) or _try_row_flow(syn, band)
        if sub_inf is None:
            return None
        syn_layout = _ensure_layout(syn)
        syn_layout["display"] = sub_inf["display"]
        syn_layout["flowParentCss"] = sub_inf["parentCss"]
        syn["children"] = sub_inf["ordered"]
        for item in sub_inf["ordered"]:
            item_layout = _ensure_layout(item)
            item_layout["classification"] = "content"
            item_layout["position"] = "flow"
            item_layout["flowCss"] = dict(sub_inf["childrenCss"].get(item.get("id"), {}))
        band_nodes.append(syn)

    return _try_column_flow(parent, band_nodes)


def _group_orphan_panel_plates(parent: Node, children: List[Node], visit_fn) -> List[Node]:
    """Wrap siblings sitting spatially inside an ungrouped panel background RECTANGLE/FRAME into that panel."""
    _, _, pw, ph = _box(parent)
    p_area = pw * ph
    if p_area <= 0 or len(children) < 3:
        return children

    candidate_plates: List[Tuple[float, int, Node]] = []
    for idx, ch in enumerate(children):
        if ch.get("visible") is False or (ch.get("opacity", 1.0) or 0) <= 0:
            continue
        if ch.get("type") not in {"RECTANGLE", "FRAME"} or (ch.get("children") or []):
            continue
        if abs(float(ch.get("rotation") or 0)) > ROTATION_TOLERANCE_RAD:
            continue
        if _is_decorative(ch, pw) or _has_image_fill(ch) or not _has_visible_box_paint(ch):
            continue
        _, _, cw, ch_h = _box(ch)
        c_area = cw * ch_h
        if cw < 160 or ch_h < 100:
            continue
        ratio = c_area / p_area
        if 0.06 <= ratio <= 0.85:
            candidate_plates.append((c_area, idx, ch))

    if not candidate_plates:
        return children

    candidate_plates.sort(key=lambda item: item[0])
    captured_ids = set()
    promoted_plates = []
    for c_area, _, plate in candidate_plates:
        if id(plate) in captured_ids:
            continue
        cx, cy, cw, ch_h = _box(plate)
        inside: List[Node] = []
        for sib in children:
            if sib is plate or id(sib) in captured_ids:
                continue
            if sib.get("visible") is False or (sib.get("opacity", 1.0) or 0) <= 0:
                continue
            if _is_decorative(sib, pw):
                continue
            sx, sy, sw, sh = _box(sib)
            if sw <= 0 or sh <= 0 or (sw * sh) >= c_area * 0.90:
                continue
            scx, scy = sx + sw * 0.5, sy + sh * 0.5
            if not (cx <= scx <= cx + cw and cy <= scy <= cy + ch_h):
                continue
            if sx >= cx - 14 and sy >= cy - 14 and (sx + sw) <= (cx + cw + 14) and (sy + sh) <= (cy + ch_h + 14):
                inside.append(sib)
        has_meaningful = len(inside) >= 2 or any(_has_text(s) or bool(s.get("children")) for s in inside)
        if not has_meaningful:
            continue
        plate["type"] = "FRAME"
        plate["children"] = inside
        _clear_composite_flag(plate)
        asset = plate.get("asset")
        if isinstance(asset, dict):
            asset["vectorOnlySubtree"] = False
        for s in inside:
            captured_ids.add(id(s))
        promoted_plates.append(plate)

    if not promoted_plates:
        return children
    for plate in promoted_plates:
        visit_fn(plate)
    return [c for c in children if id(c) not in captured_ids]


def _ensure_layout(node: Node) -> Dict[str, Any]:
    layout = node.get("layout")
    if not isinstance(layout, dict):
        layout = {}
        node["layout"] = layout
    return layout


def _ensure_flow_css(node: Node) -> Dict[str, str]:
    layout = _ensure_layout(node)
    fc = layout.get("flowCss")
    if not isinstance(fc, dict):
        fc = {}
        layout["flowCss"] = fc
    return fc


def _mark_absolute(node: Node, category: str) -> None:
    layout = _ensure_layout(node)
    layout["position"] = "absolute"
    if layout.get("positionSource") != "layoutPositioning":
        layout["positionSource"] = f"classifier-{category}"
    layout["classification"] = category


def enrich_freeform_layouts(roots: List[Node]) -> None:
    """In-place: visually reorder reversed freeform children, infer 2D Grid / Flex flow, and anchor overlays."""

    def visit(node: Node) -> None:
        children = [c for c in (node.get("children") or []) if isinstance(c, dict)]
        for child in children:
            visit(child)
        if not children:
            return
        layout = _ensure_layout(node)
        if layout.get("display") == "flex":
            # Auto Layout container: order is already visual; only mark explicit ABSOLUTE children.
            return
        if should_skip_classifier(node):
            for child in children:
                _mark_absolute(child, "atomic")
            return

        px, py, _, _ = _box(node)
        children = _group_orphan_panel_plates(node, children, visit)
        orig_idx = {id(c): idx for idx, c in enumerate(children)}
        buckets = classify_children(node, children)
        for cat in ("background", "decorative", "overlap", "preserve_absolute"):
            for item in buckets[cat]:
                _mark_absolute(item, cat)

        content = buckets["content"]
        inferred = (
            _try_grid(node, content)
            or _try_row_flow(node, content)
            or _try_column_flow(node, content)
            or _try_row_bands(node, content)
        )
        if inferred:
            _clear_composite_flag(node)
            layout["display"] = inferred["display"]
            layout["flowParentCss"] = inferred["parentCss"]
            ordered_content = inferred["ordered"]
            for item in ordered_content:
                item_layout = _ensure_layout(item)
                item_layout["classification"] = "content"
                item_layout["position"] = "flow"
                item_layout["flowCss"] = dict(inferred["childrenCss"].get(item.get("id"), {}))
        else:
            # Mixed 2D freeform canvas fallback:
            # sort visually top-to-bottom, left-to-right, and keep exact parent-relative coordinates.
            ordered_content = sorted(content, key=lambda c: (round((_box(c)[1] - py) / 8.0), round(_box(c)[0] - px, 1)))
            for item in ordered_content:
                _mark_absolute(item, "freeform")
            if layout.get("position") != "absolute":
                layout["flowParentCss"] = {"position": "relative"}

        def _real_content_nodes(items_list: List[Node]) -> List[Node]:
            flat: List[Node] = []
            for it in items_list:
                if it.get("synthetic"):
                    flat.extend(ch for ch in (it.get("children") or []) if isinstance(ch, dict) and id(ch) in orig_idx)
                elif id(it) in orig_idx:
                    flat.append(it)
            return flat

        # Split overlap / preserve_absolute layers into underlays (originally BELOW content in Figma's
        # painter order, e.g. card watermark illustrations) vs overlays (originally ABOVE content, e.g.
        # snow caps on top of buttons), preserving their relative Figma order within each half.
        float_ids = {id(x) for x in (buckets["overlap"] + buckets["preserve_absolute"])}
        float_layers = [c for c in children if id(c) in float_ids]
        underlays: List[Node] = []
        overlays: List[Node] = []
        real_ordered = _real_content_nodes(ordered_content)
        if real_ordered:
            first_c_idx = min(orig_idx[id(c)] for c in real_ordered)
            for item in float_layers:
                idx = orig_idx[id(item)]
                overlapped = [c for c in real_ordered if _overlap_area(item, c) > 0]
                ref_idx = min(orig_idx[id(c)] for c in overlapped) if overlapped else first_c_idx
                if idx < ref_idx:
                    underlays.append(item)
                else:
                    overlays.append(item)
        else:
            overlays = float_layers

        # In CSS, `position: absolute` (z-index: auto) paints ABOVE `position: static` in-flow flex/grid items
        # even when placed earlier in DOM. Whenever absolute background/underlay layers coexist with in-flow
        # content, promote in-flow content to `position: relative; z-index: 1` and true overlays to `z-index: 2`.
        has_under_abs = bool(buckets["background"] or buckets["decorative"] or underlays)
        if inferred and ordered_content and has_under_abs:
            for item in ordered_content:
                fc = _ensure_flow_css(item)
                fc.setdefault("position", "relative")
                fc.setdefault("z-index", "1")
            for ov in overlays:
                fc = _ensure_flow_css(ov)
                fc.setdefault("z-index", "2")

        node["children"] = (
            buckets["background"]
            + buckets["decorative"]
            + underlays
            + ordered_content
            + overlays
        )

    for root in roots:
        visit(root)
