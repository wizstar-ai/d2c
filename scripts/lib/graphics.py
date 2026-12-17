"""Which design nodes are graphics (exported as files) and which are rebuilt as DOM."""
from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from .design_ir import walk
from .style_css import fmt

VECTOR_TYPES = {'VECTOR', 'BOOLEAN_OPERATION', 'STAR', 'POLYGON', 'REGULAR_POLYGON', 'ELLIPSE', 'LINE'}
ICON_NAME = re.compile(r'(^|[/\s_-])icons?([/\s_-]|$)|图标', re.I)
AMBIENT_BLUR_MIN_RADIUS = 20.0


def is_ambient_blur_shape(node) -> bool:
    """Large-blur solid/gradient ellipse or rectangle (glow): render with CSS filter:blur, never crop into SVG."""
    if node.get('type') not in ('ELLIPSE', 'RECTANGLE') or node.get('children'):
        return False
    if ICON_NAME.search(node.get('name') or ''):
        return False
    if any(p.get('type') == 'IMAGE' and p.get('visible', True) is not False for p in (node.get('fills') or [])):
        return False
    return any(
        e.get('type') == 'LAYER_BLUR' and e.get('visible', True) is not False
        and e.get('blurType') != 'PROGRESSIVE'
        and float(e.get('radius') or 0) >= AMBIENT_BLUR_MIN_RADIUS
        for e in (node.get('effects') or [])
    )


def is_css_glass_panel(node) -> bool:
    """Large rectangular VECTOR panel with translucent/blur fill: keep in CSS so underlying glow shows through."""
    if node.get('type') != 'VECTOR' or node.get('children'):
        return False
    if ICON_NAME.search(node.get('name') or ''):
        return False
    name = (node.get('name') or '').strip()
    if not re.match(r'^rectangle\b|^bg\b|^panel\b|^card\b|底板|背景|面板', name, re.I):
        return False
    box = _node_box(node)
    if not box or box['width'] < 200 or box['height'] < 120:
        return False
    fills = [p for p in (node.get('fills') or []) if isinstance(p, dict) and p.get('visible', True) is not False]
    if any(p.get('type') == 'IMAGE' for p in fills):
        return False
    has_bg_blur = any(
        isinstance(e, dict) and e.get('type') == 'BACKGROUND_BLUR' and e.get('visible', True) is not False
        and float(e.get('radius') or 0) > 0
        for e in (node.get('effects') or [])
    )
    has_translucent_fill = any(
        float(p.get('opacity', 1.0)) < 0.95
        or float(((p.get('color') or {}).get('a', 1.0))) < 0.95
        for p in fills
    )
    return has_bg_blur or has_translucent_fill


def is_simple_css_shape(node) -> bool:
    """Only intact, flat ellipses and plain horizontal rules. Old IR lacks proof, so keep its SVG."""
    kind = node.get("type")
    if kind not in ("ELLIPSE", "LINE") or node.get("children") or node.get("effects"):
        return False
    asset = node.get("asset") or {}
    if (asset.get("exportSettings") or abs(node.get("rotation") or 0) > 1e-6
            or node.get("blendMode") not in (None, "NORMAL", "PASS_THROUGH")):
        return False
    fills, strokes = node.get("fills") or [], node.get("strokes") or []
    if len(fills) + len(strokes) != 1:
        return False
    paint = (fills or strokes)[0]
    if paint.get("type") != "SOLID" or not paint.get("color") or paint.get("blendMode") not in (None, "NORMAL"):
        return False
    if kind == "LINE":
        box = node.get("source") or {}
        return bool(strokes and asset.get("plainLine") and ((node.get("border") or {}).get("strokeWeight") or 0) > 0
                    and (box.get("width") or 0) > 0 and box.get("height") is not None and 0 <= box["height"] < .001)
    arc = asset.get("arcData") or {}
    return bool(fills and arc.get("innerRadius") == 0 and arc.get("startingAngle") == 0
                and math.isclose(arc.get("endingAngle") or 0, math.tau, abs_tol=1e-6))


def graphic_roots(ir, css_shapes=None) -> Dict[str, List[str]]:
    """Topmost graphic boundaries; a subtree with visible text is never flattened into an image.

    Returns:
        Mapping from each graphic root id to the ids of its subtree, including the root.
    """
    result: Dict[str, List[str]] = {}

    def visit(node, masked=False):
        if node.get('visible') is False or node.get('opacity') == 0:
            return
        descendants = list(walk([node]))
        has_text = any(n['type'] == 'TEXT' for n in descendants)
        named_icon = bool(ICON_NAME.search(node.get('name') or ''))
        masked = masked or 'mask-container' in (node.get('tags') or [])
        if not masked and not named_icon and is_simple_css_shape(node):
            if css_shapes is not None:
                css_shapes.append(node['id'])
            return
        # A page with only icons is still a layout container, not one giant icon.
        vector_tree = (
            (node.get('asset') or {}).get('vectorOnlySubtree')
            and ((node.get('layout') or {}).get('display') != 'flex' or node['type'] in ('INSTANCE', 'COMPONENT', 'GROUP'))
            and any(n['type'] in VECTOR_TYPES for n in descendants)
        )
        composite = (
            bool((node.get('asset') or {}).get('decorativeCompositeCandidate'))
            and (node.get('layout') or {}).get('display') not in ('flex', 'grid', 'flow')
        )
        # A bitmap avatar may be elliptical but is image content, not a UI glyph.
        image_leaf = (node['type'] in ('RECTANGLE', 'ELLIPSE') and not node.get('children') and not named_icon
                      and any(p.get('type') == 'IMAGE' and p.get('imageRef') and p.get('visible', True)
                              for p in node.get('fills', [])))
        ambient_blur = is_ambient_blur_shape(node)
        glass_panel = is_css_glass_panel(node)
        if not node.get('synthetic') and not has_text and not image_leaf and not ambient_blur and not glass_panel and (
                node['type'] in VECTOR_TYPES or named_icon or vector_tree or composite):
            result[node['id']] = [n['id'] for n in descendants]
            return
        for child in node.get('children', []):
            visit(child, masked)

    for root in ir['roots']:
        visit(root)
    return result


def raster_roots(ir, roots: Dict[str, List[str]]) -> set:
    """Graphic roots with bitmaps, blur effects or mixed decorative composites: export as PNG, not SVG."""
    index = {n['id']: n for n in walk(ir['roots']) if n.get('id')}
    result = set()
    for root_id, members in roots.items():
        root_node = index.get(root_id) or {}
        if (root_node.get('asset') or {}).get('decorativeCompositeCandidate'):
            result.add(root_id)
            continue
        for member in members:
            node = index.get(member) or {}
            paints = [*(node.get('fills') or []), *(node.get('strokes') or [])]
            has_bitmap = (node.get('asset') or {}).get('imageRef') or any(
                p.get('type') == 'IMAGE' and p.get('visible', True) is not False for p in paints
            )
            has_blur = any(
                e.get('type') in ('LAYER_BLUR', 'BACKGROUND_BLUR') and e.get('visible', True) is not False
                and float(e.get('radius') or 0) > 0
                for e in (node.get('effects') or [])
            )
            if has_bitmap or has_blur:
                result.add(root_id)
                break
    return result


def crop_css(transform, width: Optional[float] = None, height: Optional[float] = None) -> Optional[Dict[str, str]]:
    """Convert a Figma axis-aligned imageTransform [[sx, 0, tx], [0, sy, ty]] into CSS placement inside an overflow:hidden box."""
    if not (isinstance(transform, list) and len(transform) == 2
            and all(isinstance(row, list) and len(row) == 3 for row in transform)):
        return None
    try:
        sx, shx, tx = (float(v) for v in transform[0])
        shy, sy, ty = (float(v) for v in transform[1])
    except (TypeError, ValueError):
        return None
    if abs(shx) > 1e-4 or abs(shy) > 1e-4 or sx <= 1e-6 or sy <= 1e-6:
        return None
    if abs(sx - 1.0) <= 1e-4 and abs(sy - 1.0) <= 1e-4 and abs(tx) <= 1e-4 and abs(ty) <= 1e-4:
        return None
    if width and height and width > 0 and height > 0:
        return {
            'position': 'absolute',
            'left': f'{fmt(round(-tx / sx * width, 2))}px',
            'top': f'{fmt(round(-ty / sy * height, 2))}px',
            'width': f'{fmt(round(width / sx, 2))}px',
            'height': f'{fmt(round(height / sy, 2))}px',
        }
    return {
        'position': 'absolute',
        'left': f'{fmt(round(-tx / sx * 100, 2))}%',
        'top': f'{fmt(round(-ty / sy * 100, 2))}%',
        'width': f'{fmt(round(100 / sx, 2))}%',
        'height': f'{fmt(round(100 / sy, 2))}%',
    }


def image_fills(ir, graphic_ids: set) -> List[dict]:
    """Nodes rebuilt as DOM that carry a bitmap fill (photos, avatars, backgrounds)."""
    found = []
    for node in walk(ir['roots']):
        if node.get('id') in graphic_ids:
            continue
        box = (node.get('layout') or {}).get('absoluteBoundingBox') or {}
        for paint in node.get('fills') or []:
            if paint.get('type') == 'IMAGE' and paint.get('imageRef'):
                entry = {'nodeId': node['id'], 'name': node.get('name'), 'imageRef': paint['imageRef'],
                         'scaleMode': paint.get('scaleMode')}
                if paint.get('imageTransform'):
                    entry['imageTransform'] = paint['imageTransform']
                    crop = crop_css(paint['imageTransform'], box.get('width'), box.get('height'))
                    if crop:
                        entry['cropCss'] = crop
                found.append(entry)
                break
    return found


def _node_box(node: dict) -> Optional[Dict[str, float]]:
    raw = node.get('source') or (node.get('layout') or {}).get('absoluteBoundingBox') or {}
    try:
        x, y = float(raw['x']), float(raw['y'])
        w, h = float(raw['width']), float(raw['height'])
    except (KeyError, TypeError, ValueError):
        return None
    if w <= 0 or h <= 0:
        return None
    return {'x': x, 'y': y, 'width': w, 'height': h}


def _boxes_overlap(a: Dict[str, float], b: Dict[str, float], margin: float = 0.0) -> bool:
    return not (
        a['x'] + a['width'] + margin < b['x']
        or b['x'] + b['width'] + margin < a['x']
        or a['y'] + a['height'] + margin < b['y']
        or b['y'] + b['height'] + margin < a['y']
    )


def _overlap_area(a: Dict[str, float], b: Dict[str, float]) -> float:
    x1 = max(a['x'], b['x'])
    y1 = max(a['y'], b['y'])
    x2 = min(a['x'] + a['width'], b['x'] + b['width'])
    y2 = min(a['y'] + a['height'], b['y'] + b['height'])
    if x2 <= x1 or y2 <= y1:
        return 0.0
    return (x2 - x1) * (y2 - y1)


def _union_box(boxes: List[Dict[str, float]]) -> Dict[str, float]:
    x1 = min(b['x'] for b in boxes)
    y1 = min(b['y'] for b in boxes)
    x2 = max(b['x'] + b['width'] for b in boxes)
    y2 = max(b['y'] + b['height'] for b in boxes)
    return {'x': round(x1, 2), 'y': round(y1, 2), 'width': round(x2 - x1, 2), 'height': round(y2 - y1, 2)}


def _is_scattered_decor_leaf(node: dict, parent_box: Dict[str, float], g_internals: Set[str]) -> Optional[dict]:
    """Direct absolute-positioned bitmap decoration leaf eligible for spatial clustering."""
    nid = node.get('id')
    if not nid or nid in g_internals or node.get('synthetic'):
        return None
    if node.get('visible') is False or node.get('opacity') == 0:
        return None
    if node.get('children') or node.get('type') not in ('RECTANGLE', 'ELLIPSE'):
        return None
    if ICON_NAME.search(node.get('name') or '') or is_ambient_blur_shape(node):
        return None
    layout = node.get('layout') or {}
    if layout.get('position') != 'absolute' or layout.get('classification') == 'background':
        return None
    paint = next(
        (p for p in (node.get('fills') or [])
         if isinstance(p, dict) and p.get('type') == 'IMAGE' and p.get('imageRef') and p.get('visible', True) is not False),
        None,
    )
    if not paint:
        return None
    box = _node_box(node)
    if not box:
        return None
    parent_area = parent_box['width'] * parent_box['height']
    if parent_area <= 0:
        return None
    if (box['width'] * box['height']) / parent_area > 0.25:
        return None
    if box['width'] > parent_box['width'] * 0.65 or box['height'] > parent_box['height'] * 0.65:
        return None
    return {
        'nodeId': nid,
        'name': node.get('name') or nid,
        'box': box,
        'imageRef': paint['imageRef'],
        'scaleMode': paint.get('scaleMode'),
        'imageTransform': paint.get('imageTransform'),
        'opacity': float(node.get('opacity', 1.0)) * float(paint.get('opacity', 1.0)),
    }


def _cluster_indices(boxes: List[Dict[str, float]], margin: float) -> List[List[int]]:
    n = len(boxes)
    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(n):
        for j in range(i + 1, n):
            if _boxes_overlap(boxes[i], boxes[j], margin=margin):
                ri, rj = find(i), find(j)
                if ri != rj:
                    parent[rj] = ri

    groups: Dict[int, List[int]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    return [sorted(idxs) for idxs in groups.values() if len(idxs) >= 2]


def _conflicts_with_semantics(
    union: Dict[str, float],
    text_boxes: List[Dict[str, float]],
    flow_boxes: List[Dict[str, float]],
) -> bool:
    for tb in text_boxes:
        tb_area = tb['width'] * tb['height']
        if tb_area > 0 and _overlap_area(union, tb) / tb_area > 0.08:
            return True
    for fb in flow_boxes:
        fb_area = fb['width'] * fb['height']
        if fb_area > 0 and _overlap_area(union, fb) / fb_area > 0.25:
            return True
    return False


def decorative_clusters(ir, g_roots: Optional[Dict[str, List[str]]] = None) -> List[dict]:
    """Group ungrouped sibling absolute bitmap decorations into composite clusters.

    Solves the common Figma pattern where designers place decorative illustrations, snowflakes,
    and snow strips as ungrouped sibling RECTANGLEs directly under a card/modal container.
    Never merges across text or interactive flow content.
    """
    g_roots = g_roots if g_roots is not None else graphic_roots(ir)
    g_internals = {m for r, ms in g_roots.items() for m in ms if m != r}
    all_text_boxes: List[Dict[str, float]] = []
    for n in walk(ir.get('roots') or []):
        if n.get('type') == 'TEXT' and n.get('visible') is not False and n.get('opacity') != 0:
            tb = _node_box(n)
            if tb:
                all_text_boxes.append(tb)

    clusters: List[dict] = []

    def visit(parent: dict):
        pid = parent.get('id')
        if not pid or pid in g_roots or pid in g_internals:
            return
        if parent.get('visible') is False or parent.get('opacity') == 0:
            return
        children = [c for c in (parent.get('children') or []) if isinstance(c, dict)]
        if not children:
            return
        p_box = _node_box(parent)
        if p_box and not parent.get('synthetic'):
            candidates: List[Tuple[int, dict]] = []
            flow_boxes: List[Dict[str, float]] = []
            for idx, child in enumerate(children):
                leaf = _is_scattered_decor_leaf(child, p_box, g_internals)
                if leaf:
                    leaf['zIndex'] = idx
                    candidates.append((idx, leaf))
                else:
                    cl = child.get('layout') or {}
                    if cl.get('position') != 'absolute' and child.get('visible') is not False:
                        fb = _node_box(child)
                        if fb:
                            flow_boxes.append(fb)
            if len(candidates) >= 2:
                cand_items = [c[1] for c in candidates]
                cand_boxes = [c['box'] for c in cand_items]
                cluster_seq = 0
                for group in _cluster_indices(cand_boxes, margin=64.0):
                    sub_groups = [group]
                    union = _union_box([cand_boxes[i] for i in group])
                    if _conflicts_with_semantics(union, all_text_boxes, flow_boxes):
                        # Tighten proximity margin before giving up.
                        tight = _cluster_indices([cand_boxes[i] for i in group], margin=20.0)
                        sub_groups = [[group[k] for k in tg] for tg in tight]
                    for sg in sub_groups:
                        if len(sg) < 2:
                            continue
                        members = [cand_items[i] for i in sg]
                        union = _union_box([m['box'] for m in members])
                        if _conflicts_with_semantics(union, all_text_boxes, flow_boxes):
                            continue
                        if union['width'] > p_box['width'] * 0.75 or union['height'] > p_box['height'] * 0.75:
                            continue
                        cid = f'{pid}__decor{cluster_seq}'
                        cluster_seq += 1
                        clusters.append({
                            'clusterId': cid,
                            'parentId': pid,
                            'name': f'decor-cluster-{cluster_seq}',
                            'box': union,
                            'memberIds': [m['nodeId'] for m in members],
                            'members': members,
                        })
        for child in children:
            visit(child)

    for root in ir.get('roots') or []:
        visit(root)
    return clusters


def compose_decorative_cluster(
    cluster: dict,
    member_files: Dict[str, Path],
    out_path: Path,
    scale: int = 2,
) -> Optional[Path]:
    """Composite member bitmap files into a single transparent RGBA PNG at `scale`x resolution."""
    from PIL import Image

    union = cluster['box']
    cw = max(1, round(union['width'] * scale))
    ch = max(1, round(union['height'] * scale))
    canvas = Image.new('RGBA', (cw, ch), (0, 0, 0, 0))
    drawn = 0
    for member in sorted(cluster.get('members') or [], key=lambda m: m.get('zIndex', 0)):
        fpath = member_files.get(member['nodeId'])
        if not fpath or not Path(fpath).exists():
            continue
        mbox = member['box']
        tw = max(1, round(mbox['width'] * scale))
        th = max(1, round(mbox['height'] * scale))
        with Image.open(fpath) as raw:
            img = raw.convert('RGBA')
            iw, ih = img.size
            tf = member.get('imageTransform')
            if (isinstance(tf, list) and len(tf) == 2
                    and all(isinstance(r, list) and len(r) == 3 for r in tf)):
                try:
                    sx, shx, tx = (float(v) for v in tf[0])
                    shy, sy, ty = (float(v) for v in tf[1])
                except (TypeError, ValueError):
                    sx = sy = 1.0
                    shx = shy = tx = ty = 0.0
                if abs(shx) <= 1e-4 and abs(shy) <= 1e-4 and sx > 1e-6 and sy > 1e-6:
                    x0 = max(0, min(iw, round(tx * iw)))
                    y0 = max(0, min(ih, round(ty * ih)))
                    x1 = max(x0 + 1, min(iw, round((tx + sx) * iw)))
                    y1 = max(y0 + 1, min(ih, round((ty + sy) * ih)))
                    img = img.crop((x0, y0, x1, y1))
            elif member.get('scaleMode') == 'FIT':
                img.thumbnail((tw, th), Image.LANCZOS)
                fitted = Image.new('RGBA', (tw, th), (0, 0, 0, 0))
                fitted.alpha_composite(img, ((tw - img.size[0]) // 2, (th - img.size[1]) // 2))
                img = fitted
            else:
                # Default FILL (object-fit: cover)
                src_ratio = iw / max(1, ih)
                dst_ratio = tw / max(1, th)
                if abs(src_ratio - dst_ratio) > 0.01:
                    if src_ratio > dst_ratio:
                        new_w = max(1, round(ih * dst_ratio))
                        left = (iw - new_w) // 2
                        img = img.crop((left, 0, left + new_w, ih))
                    else:
                        new_h = max(1, round(iw / dst_ratio))
                        top = (ih - new_h) // 2
                        img = img.crop((0, top, iw, top + new_h))
            if img.size != (tw, th):
                img = img.resize((tw, th), Image.LANCZOS)
            opacity = float(member.get('opacity', 1.0))
            if 0.0 <= opacity < 0.999:
                r, g, b, a = img.split()
                a = a.point(lambda p: round(p * opacity))
                img = Image.merge('RGBA', (r, g, b, a))
            dx = round((mbox['x'] - union['x']) * scale)
            dy = round((mbox['y'] - union['y']) * scale)
            canvas.alpha_composite(img, (dx, dy))
            drawn += 1
    if drawn < 2:
        return None
    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path, format='PNG')
    return out_path


def crop_image_by_transform(
    src_path: Path,
    out_path: Path,
    image_transform,
    width: float,
    height: float,
    scale: int = 2,
) -> Optional[Path]:
    """Pre-crop a single bitmap fill using Figma's axis-aligned imageTransform into an exact `scale`x PNG."""
    if not crop_css(image_transform, width, height):
        return None
    if not width or not height or width <= 0 or height <= 0:
        return None
    from PIL import Image

    sx, _shx, tx = (float(v) for v in image_transform[0])
    _shy, sy, ty = (float(v) for v in image_transform[1])
    tw = max(1, round(float(width) * scale))
    th = max(1, round(float(height) * scale))
    with Image.open(src_path) as raw:
        img = raw.convert('RGBA')
        iw, ih = img.size
        x0 = max(0, min(iw, round(tx * iw)))
        y0 = max(0, min(ih, round(ty * ih)))
        x1 = max(x0 + 1, min(iw, round((tx + sx) * iw)))
        y1 = max(y0 + 1, min(ih, round((ty + sy) * ih)))
        cropped = img.crop((x0, y0, x1, y1))
        if cropped.size != (tw, th):
            cropped = cropped.resize((tw, th), Image.LANCZOS)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        cropped.save(out_path, format='PNG')
    return out_path
