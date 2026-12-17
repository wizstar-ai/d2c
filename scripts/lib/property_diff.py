"""Property diff: design values against computed styles of the rendered page. Reports only, never blocks.

Elements are paired by their data-figma-node attribute first, then text nodes by their characters and styled
boxes by overlapping bounds, so untagged markup still yields per-property findings. Matches are heuristic.
"""
from __future__ import annotations

import re

from .design_ir import walk
from .graphics import graphic_roots

BOX_TYPES = ('FRAME', 'RECTANGLE', 'ELLIPSE', 'INSTANCE', 'COMPONENT')
MIN_OVERLAP = 0.5
TOLERANCE = {'position': 2, 'size': 2, 'fontSize': 0.5, 'lineHeight': 1, 'radius': 1, 'borderWidth': 0.5,
             'channel': 6, 'alpha': 0.03}


def _rgba(value):
    """Parse a computed CSS color; None for anything that is not rgb()/rgba()."""
    match = re.match(r'rgba?\(([^)]+)\)', value or '')
    if not match:
        return None
    parts = [float(p) for p in re.split(r'[\s,/]+', match[1].strip()) if p]
    return (*parts[:3], parts[3] if len(parts) > 3 else 1.0)


def _figma_rgba(paints):
    """First visible SOLID paint; the IR already folds paint opacity into color.a."""
    for paint in paints or []:
        if paint.get('type') == 'SOLID' and paint.get('visible', True) is not False:
            color = paint.get('color') or {}
            return (color.get('r', 0) * 255, color.get('g', 0) * 255, color.get('b', 0) * 255, color.get('a', 1))
    return None


def _figma_gradient_stops(paints) -> list:
    """Color stops of the first visible GRADIENT_* paint as [(r, g, b, a), ...]."""
    for paint in paints or []:
        ptype = paint.get('type') or ''
        if ptype.startswith('GRADIENT_') and paint.get('visible', True) is not False:
            stops = []
            for stop in paint.get('gradientStops') or []:
                c = (stop or {}).get('color')
                if isinstance(c, dict):
                    stops.append((c.get('r', 0) * 255, c.get('g', 0) * 255, c.get('b', 0) * 255, c.get('a', 1)))
            if len(stops) >= 2:
                return stops
    return []


def _parse_css_colors(value) -> list:
    out = []
    for raw in re.findall(r'rgba?\([^)]+\)', value or ''):
        parsed = _rgba(raw)
        if parsed:
            out.append(parsed)
    return out


def _stops_match(expected_stops: list, actual_colors: list, channel_tol: float = 28.0, alpha_tol: float = 0.2) -> bool:
    if not actual_colors:
        return False
    for target in (expected_stops[0], expected_stops[-1]):
        if not any(
            max(abs(a - b) for a, b in zip(target[:3], cand[:3])) <= channel_tol
            and abs(target[3] - cand[3]) <= alpha_tol
            for cand in actual_colors
        ):
            return False
    return True


def _px(value):
    match = re.match(r'(-?[\d.]+)px', value or '')
    return float(match[1]) if match else None


def _css(rgba):
    return 'rgba({:.0f},{:.0f},{:.0f},{:.2f})'.format(*rgba) if rgba else None


def _color_differs(expected, actual):
    if expected is None or actual is None:
        return False
    return (max(abs(a - b) for a, b in zip(expected[:3], actual[:3])) > TOLERANCE['channel']
            or abs(expected[3] - actual[3]) > TOLERANCE['alpha'])


def _overlap(a, b, pad=3):
    """Intersection over union of two root-relative boxes, each padded so 1px dividers still overlap."""
    a = {'x': a['x'] - pad, 'y': a['y'] - pad, 'width': a['width'] + 2 * pad, 'height': a['height'] + 2 * pad}
    b = {'x': b['x'] - pad, 'y': b['y'] - pad, 'width': b['width'] + 2 * pad, 'height': b['height'] + 2 * pad}
    width = min(a['x'] + a['width'], b['x'] + b['width']) - max(a['x'], b['x'])
    height = min(a['y'] + a['height'], b['y'] + b['height']) - max(a['y'], b['y'])
    if width <= 0 or height <= 0:
        return 0.0
    inter = width * height
    return inter / (a['width'] * a['height'] + b['width'] * b['height'] - inter)


def _has_image_fill(paints) -> bool:
    return any(p.get('type') == 'IMAGE' and p.get('visible', True) is not False for p in (paints or []))


def design_items(facts, root_id) -> list:
    """Visible text and styled boxes of the root subtree with root-relative bounds; graphics are excluded.

    Args:
        facts: Design IR.
        root_id: Root whose subtree is compared.

    Returns:
        Text and box items, each with its IR node and root-relative bounds.
    """
    root = next((n for n in walk(facts['roots']) if n['id'] == root_id), None)
    if root is None:
        return []
    origin = (root.get('layout') or {}).get('absoluteBoundingBox') or {}
    graphics = {key for members in graphic_roots(facts).values() for key in members}
    items = []

    def visit(node):
        if node.get('visible') is False or node.get('opacity') == 0 or node.get('id') in graphics:
            return
        if not node.get('synthetic'):
            box = (node.get('layout') or {}).get('absoluteBoundingBox')
            if box and origin:
                bounds = {'x': box['x'] - origin['x'], 'y': box['y'] - origin['y'],
                          'width': box['width'], 'height': box['height']}
                border = node.get('border') or {}
                if node['type'] == 'TEXT' and (node.get('characters') or '').strip():
                    items.append({'kind': 'text', 'node': node, 'bounds': bounds,
                                  'text': re.sub(r'\s+', '', node['characters'])})
                elif node['type'] in BOX_TYPES and node['id'] != root_id and (
                        node['type'] in ('INSTANCE', 'COMPONENT') or _figma_rgba(node.get('fills'))
                        or _figma_gradient_stops(node.get('fills'))
                        or _has_image_fill(node.get('fills'))
                        or _figma_rgba(border.get('strokes')) or border.get('cornerRadius')):
                    items.append({'kind': 'box', 'node': node, 'bounds': bounds,
                                  'hasImage': _has_image_fill(node.get('fills'))})
        for child in node.get('children', []):
            visit(child)

    visit(root)
    return items


def _match(item, elements):
    """Return (element, how): node id first, then exact text, then the best overlapping box."""
    node_id = item['node']['id']
    for element in elements:
        if element.get('nodeId') == node_id:
            return element, 'node-id'
    def distance(element):
        a, b = item['bounds'], element['bounds']
        return abs(a['x'] - b['x']) + abs(a['y'] - b['y'])
    if item['kind'] == 'text':
        same = [e for e in elements if e.get('text') == item['text']]
        if same:
            return min(same, key=distance), 'text'
        same_full = [e for e in elements if e.get('fullText') == item['text']]
        if same_full:
            return min(same_full, key=lambda e: (distance(e), e['bounds']['width'] * e['bounds']['height'])), 'text'
        return None, None
    scored = [(_overlap(item['bounds'], e['bounds']), e) for e in elements]
    scored = [(score, e) for score, e in scored if score >= MIN_OVERLAP]
    if not scored:
        return None, None
    best = max(score for score, _ in scored)
    close = [e for score, e in scored if score >= best - 0.1]
    # Nested wrappers often share a box. A design fill is drawn by the wrapper that paints a background;
    # otherwise the innermost (last in document order) carries the styles.
    if _figma_rgba(item['node'].get('fills')) or _figma_gradient_stops(item['node'].get('fills')):
        painted = [
            e for e in close
            if (_rgba((e.get('style') or {}).get('backgroundColor')) or (0, 0, 0, 0))[3] > 0
            or bool((e.get('style') or {}).get('backgroundImage'))
        ]
        close = painted or close
    return close[-1], 'geometry'


def _dominant_segment(typography) -> dict:
    segs = (typography or {}).get('segments') or []
    if not segs:
        return {}
    return max(segs, key=lambda s: len((s.get('text') or '').strip()))


def _color_tuple(color_dict):
    if not isinstance(color_dict, dict):
        return None
    return (color_dict.get('r', 0) * 255, color_dict.get('g', 0) * 255,
            color_dict.get('b', 0) * 255, color_dict.get('a', 1))


def _text_diffs(item, element):
    node, found, style, bounds = item['node'], [], element.get('style') or {}, element['bounds']
    typography = node.get('typography') or {}
    dom = _dominant_segment(typography)
    size, dom_size, actual = typography.get('fontSize'), dom.get('fontSize'), _px(style.get('fontSize'))
    if size and actual is not None and abs(size - actual) >= TOLERANCE['fontSize']:
        if not (dom_size and abs(dom_size - actual) < TOLERANCE['fontSize']):
            found.append(('fontSize', f'{size:g}px', style['fontSize']))
    weight, dom_weight = typography.get('fontWeight'), dom.get('fontWeight')
    allowed_weights = {str(int(w)) for w in (weight, dom_weight) if w}
    if weight and str(style.get('fontWeight')) not in allowed_weights:
        found.append(('fontWeight', str(int(weight)), style.get('fontWeight')))
    line, dom_line, actual = typography.get('lineHeightPx'), dom.get('lineHeightPx'), _px(style.get('lineHeight'))
    if line and actual is not None and abs(line - actual) >= TOLERANCE['lineHeight']:
        if not (dom_line and abs(dom_line - actual) < TOLERANCE['lineHeight']):
            found.append(('lineHeight', f'{line:g}px', style['lineHeight']))
    expected, dom_color, actual_rgba = _figma_rgba(node.get('fills')), _color_tuple(dom.get('color')), _rgba(style.get('color'))
    if _color_differs(expected, actual_rgba) and (dom_color is None or _color_differs(dom_color, actual_rgba)):
        found.append(('color', _css(expected), style.get('color')))
    # Font substitution and inline line boxes change text extents, so compare the alignment anchor and the
    # vertical centre instead of the raw edges. The horizontal anchor reads the glyph extent when captured:
    # a full-width block has the same box whatever its text-align, so only the glyphs show a centring defect.
    align = {'CENTER': 0.5, 'RIGHT': 1.0}.get(typography.get('textAlignHorizontal'), 0.0)
    # An input draws its value inside a wider field box, so only its vertical centre is comparable.
    field = (element.get('path') or '').split(' > ')[-1].startswith(('input', 'textarea'))
    for axis, side, ratio in (('x', 'width', align), ('y', 'height', 0.5))[field:]:
        measured = (element.get('textBounds') or bounds) if axis == 'x' else bounds
        want = item['bounds'][axis] + item['bounds'][side] * ratio
        delta = measured[axis] + measured[side] * ratio - want
        if abs(delta) >= TOLERANCE['position']:
            found.append((axis, f'{want:g}', f'{want + delta:g} ({delta:+.0f}px)', delta))
    return found


def _box_diffs(item, element):
    node, found, style, bounds = item['node'], [], element.get('style') or {}, element['bounds']
    for key in ('width', 'height'):
        delta = bounds[key] - item['bounds'][key]
        if abs(delta) >= TOLERANCE['size']:
            found.append((key, f"{item['bounds'][key]:g}px", f'{bounds[key]:g}px ({delta:+.0f}px)', delta))
    fill = _figma_rgba(node.get('fills'))
    grad_stops = _figma_gradient_stops(node.get('fills')) if fill is None else []
    if fill is not None and _color_differs(fill, _rgba(style.get('backgroundColor'))):
        found.append(('background', _css(fill), style.get('backgroundColor')))
    elif grad_stops:
        bg_img = style.get('backgroundImage') or ''
        actual_stops = _parse_css_colors(bg_img) if 'gradient' in bg_img else []
        bg_solid = _rgba(style.get('backgroundColor'))
        candidates = actual_stops or ([bg_solid] if bg_solid and bg_solid[3] > 0 else [])
        if not _stops_match(grad_stops, candidates):
            expected_label = f"gradient({_css(grad_stops[0])} -> {_css(grad_stops[-1])})"
            actual_label = bg_img if bg_img else (style.get('backgroundColor') or 'none')
            found.append(('background', expected_label, actual_label[:120]))
    border = node.get('border') or {}
    # Per-side weights override strokeWeight (a row divider is strokeWeight 0 with bottom 0.5);
    # only a stroke whose every side is zero draws nothing.
    weight = border.get('strokeWeight', 1)
    sides = {side: border.get(f'stroke{side.title()}Weight') for side in ('top', 'right', 'bottom', 'left')}
    sides = {side: weight if value is None else value for side, value in sides.items()}
    stroke = _figma_rgba(border.get('strokes')) if any(sides.values()) else None
    # An inset box-shadow is an accepted way to draw an inside stroke without changing the box.
    shadow = style.get('boxShadow') not in (None, 'none')
    if stroke and len(set(sides.values())) > 1:
        # Evidence without per-side values carries the top side only; read it as all four.
        css_widths = style.get('borderWidths') or [style.get('borderWidth')] * 4
        css_styles = style.get('borderStyles') or [style.get('borderStyle')] * 4
        missing = [side for (side, value), width, line in zip(sides.items(), css_widths, css_styles)
                   if value and not shadow and not ((_px(width) or 0) > 0 and line not in (None, 'none'))]
        if missing:
            found.append(('borderSides', ', '.join(f'{side} {sides[side]:g}px' for side in missing), 'none'))
    elif stroke and 'inset' not in (style.get('boxShadow') or ''):
        width = _px(style.get('borderWidth')) if style.get('borderStyle') not in (None, 'none') else 0
        if abs((weight or 1) - (width or 0)) >= TOLERANCE['borderWidth']:
            found.append(('borderWidth', f'{weight or 1:g}px', style.get('borderWidth')))
        elif _color_differs(stroke, _rgba(style.get('borderColor'))):
            found.append(('borderColor', _css(stroke), style.get('borderColor')))
    radius, actual = border.get('cornerRadius'), _px(style.get('borderRadius'))
    if radius and actual is not None and abs(radius - actual) >= TOLERANCE['radius']:
        found.append(('borderRadius', f'{radius:g}px', style['borderRadius']))
    return found


def _overhang_containers(facts, root_id) -> list:
    """Containers with clipsContent=False whose visible children protrude outside their bounds (> 2px)."""
    root = next((n for n in walk(facts['roots']) if n['id'] == root_id), None)
    if root is None:
        return []
    origin = (root.get('layout') or {}).get('absoluteBoundingBox') or {}
    out = []

    def unclipped_descendants(node):
        for ch in node.get('children') or []:
            if not isinstance(ch, dict) or ch.get('visible') is False or ch.get('opacity') == 0:
                continue
            yield ch
            if not ch.get('clipsContent'):
                yield from unclipped_descendants(ch)

    for node in walk([root]):
        if node.get('synthetic') or node.get('visible') is False or node.get('opacity') == 0:
            continue
        if node.get('type') not in ('FRAME', 'GROUP', 'INSTANCE', 'COMPONENT') or node.get('clipsContent'):
            continue
        pbox = (node.get('layout') or {}).get('absoluteBoundingBox')
        if not pbox or not origin:
            continue
        over_x = over_y = 0.0
        for ch in unclipped_descendants(node):
            cbox = (ch.get('layout') or {}).get('absoluteBoundingBox')
            if not cbox:
                continue
            over_x = max(over_x, pbox['x'] - cbox['x'], (cbox['x'] + cbox['width']) - (pbox['x'] + pbox['width']))
            over_y = max(over_y, pbox['y'] - cbox['y'], (cbox['y'] + cbox['height']) - (pbox['y'] + pbox['height']))
        if max(over_x, over_y) > 2.0:
            bounds = {'x': pbox['x'] - origin['x'], 'y': pbox['y'] - origin['y'],
                      'width': pbox['width'], 'height': pbox['height']}
            out.append({'node': node, 'bounds': bounds, 'overX': over_x, 'overY': over_y})
    return out


_INPUT_NAME_RE = re.compile(
    r"(?:\b(?:text\s*input|search\s*(?:box|bar|input|field)|prompt\s*(?:box|bar|input|field)?|"
    r"input\s*(?:box|field|bar)?|textarea)\b|输入框|搜索框|提问框|多行输入|搜索栏)",
    re.I,
)
_GROUP_EXCLUDE_RE = re.compile(
    r"(?:\b(?:buttons|btn\s*group|button\s*(?:group|bar|row)|tabs|tab\s*(?:bar|list|group|nav)|"
    r"actions|toolbar|controls)\b|按钮组|标签栏|操作栏)",
    re.I,
)
_TAB_NAME_RE = re.compile(r"(?:\btab(?:\s*item|\s*pill|\s*btn|\s*active|\s*default)?\b|标签项|选项卡)", re.I)
_SELECT_NAME_RE = re.compile(r"(?:\b(?:select|dropdown|combobox|picker)\b|下拉框|下拉选择|选择器)", re.I)
_BUTTON_NAME_RE = re.compile(
    r"(?:\b(?:button|btn|cta|submit|send|view\s*all|see\s*all|load\s*more)\b|按钮|发送|提交|查看全部|立即生成)",
    re.I,
)


def _own_interactive_kind(node: dict) -> str | None:
    if node.get("synthetic") or node.get("visible") is False or node.get("opacity") == 0:
        return None
    ntype = node.get("type") or ""
    if ntype in ("TEXT", "VECTOR", "BOOLEAN_OPERATION", "LINE", "STAR", "REGULAR_POLYGON", "ELLIPSE"):
        return None
    box = (node.get("layout") or {}).get("absoluteBoundingBox") or node.get("source") or {}
    w, h = float(box.get("width") or 0), float(box.get("height") or 0)
    if w < 16 or h < 16:
        return None
    comp = node.get("component") or {}
    label = f"{node.get('name') or ''} {comp.get('componentName') or ''}".strip()
    if not label or _GROUP_EXCLUDE_RE.search(label):
        return None
    if 20 <= h <= 220 and _INPUT_NAME_RE.search(label):
        return "input"
    if h > 96 or w > 520:
        return None
    if _TAB_NAME_RE.search(label):
        return "tab"
    if _SELECT_NAME_RE.search(label):
        return "select"
    if _BUTTON_NAME_RE.search(label):
        return "button"
    return None


def interactive_roles_map(root: dict) -> dict[str, str]:
    """Return {nodeId: 'input' | 'button' | 'tab' | 'select'} for leaf interactive controls."""
    roles: dict[str, str] = {}

    def visit(node: dict) -> tuple[bool, bool]:
        """Return (has_input_descendant, has_clickable_descendant)."""
        if node.get("visible") is False or node.get("opacity") == 0:
            return False, False
        child_has_input = False
        child_has_click = False
        for ch in node.get("children") or []:
            if isinstance(ch, dict):
                ci, cc = visit(ch)
                child_has_input = child_has_input or ci
                child_has_click = child_has_click or cc
        own = _own_interactive_kind(node)
        nid = node.get("id")
        if own == "input" and not child_has_input and nid:
            roles[nid] = "input"
            return True, child_has_click
        if own in ("button", "tab", "select") and not child_has_input and not child_has_click and nid:
            roles[nid] = own
            return child_has_input, True
        return child_has_input, child_has_click

    visit(root)
    return roles


def _detect_dead_controls(facts: dict, root_id: str, descendants: list) -> list[dict]:
    root = next((n for n in walk(facts.get("roots") or []) if n.get("id") == root_id), None)
    if not root or not descendants:
        return []
    origin = (root.get("layout") or {}).get("absoluteBoundingBox") or {}
    roles = interactive_roles_map(root)
    if not roles:
        return []
    by_id = {n["id"]: n for n in walk([root]) if n.get("id")}
    dead: list[dict] = []
    for nid, role in roles.items():
        if nid == root_id:
            continue
        node = by_id.get(nid)
        if not node:
            continue
        pbox = (node.get("layout") or {}).get("absoluteBoundingBox")
        if not pbox or not origin:
            continue
        rel_bounds = {
            "x": pbox["x"] - origin["x"], "y": pbox["y"] - origin["y"],
            "width": pbox["width"], "height": pbox["height"],
        }
        matched_elem, _ = _match({"kind": "box", "node": node, "bounds": rel_bounds}, descendants)
        if matched_elem is None:
            continue  # Unrendered nodes are already reported under unmatched / missingTexts
        subtree_ids = {sub["id"] for sub in walk([node]) if sub.get("id")}
        related = []
        for d in descendants:
            if d is matched_elem or (d.get("nodeId") and d["nodeId"] in subtree_ids):
                related.append(d)
                continue
            db = d.get("bounds")
            if db and _overlap(rel_bounds, db) >= 0.25:
                related.append(d)
            elif db and (db["x"] >= rel_bounds["x"] - 2 and db["y"] >= rel_bounds["y"] - 2
                         and db["x"] + db["width"] <= rel_bounds["x"] + rel_bounds["width"] + 2
                         and db["y"] + db["height"] <= rel_bounds["y"] + rel_bounds["height"] + 2):
                related.append(d)
        if role == "input":
            has_live_input = any(d.get("textEditable") for d in related)
            if not has_live_input:
                dead.append({"nodeId": nid, "name": node.get("name"), "role": "input",
                             "element": matched_elem.get("path")})
        else:
            has_live_click = any(
                d.get("interactive") or d.get("cursor") == "pointer"
                for d in related
            )
            if not has_live_click:
                dead.append({"nodeId": nid, "name": node.get("name"), "role": role,
                             "element": matched_elem.get("path")})
    return dead


def compare(facts, root_id, descendants) -> dict:
    """Diff every locatable design item against the rendered element; returns the property-diff report.

    Args:
        facts: Design IR.
        root_id: Root whose subtree is compared.
        descendants: Rendered descendants observed in the browser.

    Returns:
        The `property-diff/v1` report with differences and unmatched design items.
    """
    items, differences, unmatched, unmatched_major, unmatched_images, missing_texts = (
        design_items(facts, root_id), [], [], [], [], []
    )
    all_dom_text = "".join(
        (e.get('text') or '') + (e.get('fullText') or '') + (e.get('placeholder') or '')
        for e in (descendants or [])
    )
    for item in items:
        element, how = _match(item, descendants)
        if element is None:
            b = item['bounds']
            size_str = f"{round(b['width'])}x{round(b['height'])}"
            unmatched.append({'nodeId': item['node']['id'], 'name': item['node'].get('name'), 'kind': item['kind'],
                              'size': size_str, **({'text': item['text']} if item['kind'] == 'text' else {})})
            if item['kind'] == 'box' and (b['width'] >= 100 or b['height'] >= 100):
                unmatched_major.append({'nodeId': item['node']['id'], 'name': item['node'].get('name'), 'size': size_str})
            if item.get('hasImage'):
                unmatched_images.append({'nodeId': item['node']['id'], 'name': item['node'].get('name'), 'size': size_str})
            if item['kind'] == 'text' and item['text'] not in all_dom_text:
                raw_chars = (item['node'].get('characters') or '').strip().replace('\n', ' ')
                missing_texts.append({'nodeId': item['node']['id'], 'name': item['node'].get('name'),
                                      'characters': raw_chars[:80]})
            continue
        check = _text_diffs if item['kind'] == 'text' else _box_diffs
        for prop, expected, actual, *offset in check(item, element):
            differences.append({'nodeId': item['node']['id'], 'name': item['node'].get('name'), 'kind': item['kind'],
                                'property': prop, 'expected': expected, 'actual': actual, 'match': how,
                                'element': element.get('path'), **({'offset': offset[0]} if offset else {})})

    for ov_item in _overhang_containers(facts, root_id):
        pnode = ov_item['node']
        if pnode['id'] == root_id:
            elem = next((e for e in descendants if e.get('nodeId') == root_id), descendants[0] if descendants else None)
            how = 'node-id' if elem and elem.get('nodeId') == root_id else 'root'
        else:
            elem, how = _match({'kind': 'box', 'node': pnode, 'bounds': ov_item['bounds']}, descendants)
        if not elem:
            continue
        st = elem.get('style') or {}
        clip_x = ov_item['overX'] > 2.0 and st.get('overflowX') in ('hidden', 'clip')
        clip_y = ov_item['overY'] > 2.0 and st.get('overflowY') in ('hidden', 'clip')
        if clip_x or clip_y:
            over_px = round(max(ov_item['overX'] if clip_x else 0.0, ov_item['overY'] if clip_y else 0.0))
            differences.append({
                'nodeId': pnode['id'], 'name': pnode.get('name'), 'kind': 'box', 'property': 'overflow',
                'expected': f'visible (children overhang by {over_px}px)', 'actual': 'hidden',
                'match': how, 'element': elem.get('path'), 'offset': over_px,
            })

    order = {'overflow': -1, 'fontSize': 0, 'fontWeight': 0, 'lineHeight': 1, 'color': 1, 'width': 2, 'height': 2,
             'borderWidth': 3, 'borderSides': 3, 'borderColor': 3, 'borderRadius': 3, 'background': 3, 'x': 4, 'y': 4}

    def _priority(d):
        # Major container width/height inversions (>=16px) break the entire layout grid and must surface
        # above minor text fontSize/fontWeight mismatches so non-visual models fix proportions first.
        if d['property'] in ('width', 'height') and abs(d.get('offset', 0)) >= 16:
            return -1
        return order.get(d['property'], 5)

    # Within a kind the largest size or position error comes first, so a misplaced block is not listed after
    # dozens of small offsets that one earlier height difference carried down the page.
    differences.sort(key=lambda d: (_priority(d), -abs(d.get('offset', 0)), d['kind'] != 'text'))
    dead_controls = _detect_dead_controls(facts, root_id, descendants)
    return {'schemaVersion': 'property-diff/v1', 'rootNodeId': root_id,
            'designItems': len(items), 'matched': len(items) - len(unmatched),
            'differences': differences, 'unmatched': unmatched,
            'unmatchedMajor': unmatched_major, 'unmatchedImages': unmatched_images,
            'missingTexts': missing_texts, 'deadControls': dead_controls}


def delta(current, previous):
    """Compare two property reports of one node by (nodeId, property): what the repair fixed, kept, or exposed.

    A difference that is new after a fix is often a node the earlier capture could not match, or a fix that did
    not reach the element that is measured; both are easy to miss inside an unchanged-looking list.
    """
    def keys(report):
        return {(d['nodeId'], d['property']): d for d in report.get('differences', [])}
    now, before = keys(current), keys(previous)
    line = lambda d: f"{d['name']} ({d['nodeId']}) {d['property']}: {d['expected']} -> {d['actual']}"
    return {'resolved': len(set(before) - set(now)),
            'remaining': [line(now[k]) for k in now if k in before],
            'new': [line(now[k]) for k in now if k not in before]}


def summary(report, limit=15):
    """Compact repair lines for diagnosticFindings.

    Repeats are folded so the limit covers distinct problems: the same value mismatch on several nodes is one
    line, and three or more nodes shifted by the same amount on one axis are one shared-offset line.
    """
    groups = {}
    for d in report['differences']:
        if d['property'] in ('x', 'y') and 'offset' in d:
            key = ('shift', d['property'], round(d['offset']))
        else:
            key = ('value', d['property'], d['expected'], d['actual'])
        groups.setdefault(key, []).append(d)
    lines = []
    for key, members in groups.items():
        first = members[0]
        label = f"{first['name']} ({first['nodeId']})"
        if key[0] == 'shift' and len(members) >= 3:
            lines.append(f"{first['property']} {key[2]:+d}px shared by {len(members)} nodes "
                         f"(often carried from an element above; fix that first), e.g. {label}")
            continue
        if key[0] == 'shift':
            lines.extend(f"{d['name']} ({d['nodeId']}) {d['property']}: {d['expected']} -> {d['actual']}"
                         for d in members)
            continue
        more = f' x{len(members)}' if len(members) > 1 else ''
        lines.append(f"{label} {first['property']}: {first['expected']} -> {first['actual']}{more}")
    return lines[:limit]
