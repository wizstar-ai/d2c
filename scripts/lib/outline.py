"""Readable outline of a design: one line per node with its text, box and ready-to-use CSS values."""
from __future__ import annotations

import json
from collections import Counter
from typing import Dict, List, Optional

from .design_ir import walk
from .graphics import crop_css, decorative_clusters, graphic_roots
from .style_css import css_rgb, fmt, image_paint_css, layout_css, text_css, visual_css

# Placement comes from the layout (flex, gap, padding), never from copied coordinates.
POSITIONING = ('position', 'left', 'right', 'top', 'bottom')
GRADIENTS = ('linear-gradient', 'radial-gradient', 'conic-gradient')
INITIAL = {'background-blend-mode': 'normal', 'background-size': 'auto'}


def declarations(node, parent=None) -> Dict[str, str]:
    """CSS declarations of one node as {property: value}; keeps absolute positioning for overlays & freeform nodes."""
    rules = layout_css(node, parent) + visual_css(node, {})
    if node.get('type') == 'TEXT':
        rules = text_css(node) + rules
    css: Dict[str, str] = {}
    for rule in rules:
        prop, _, value = rule.rstrip(';').partition(':')
        css[prop.strip()] = value.strip()
    is_abs = (node.get('layout') or {}).get('position') == 'absolute'
    if not is_abs:
        for prop in POSITIONING:
            if prop != 'position' or css.get('position') != 'relative':
                css.pop(prop, None)
    for prop, initial in INITIAL.items():
        if css.get(prop) == initial:
            del css[prop]
    for prop in ('padding', 'border-radius'):
        sides = css.get(prop, '').split()
        if len(sides) == 4 and len(set(sides)) == 1:
            css[prop] = sides[0]
    if node.get('type') == 'TEXT' and css.get('color', '').startswith(GRADIENTS):
        css.update({'background-image': css.pop('color'), '-webkit-background-clip': 'text', 'color': 'transparent'})
    return css


def _has_image_fill(node) -> bool:
    if (node.get('asset') or {}).get('imageRef'):
        return True
    return any(p.get('type') == 'IMAGE' and p.get('visible', True) is not False
               for p in [*(node.get('fills') or []), *(node.get('strokes') or [])])


def _image_crop(node, box: Optional[dict]) -> Optional[Dict[str, str]]:
    w, h = (box.get('width'), box.get('height')) if box else (None, None)
    for paint in node.get('fills') or []:
        if paint.get('type') == 'IMAGE' and paint.get('visible', True) is not False and paint.get('imageTransform'):
            crop = crop_css(paint['imageTransform'], w, h)
            if crop:
                return crop
    return None


def _main_name(node) -> Optional[str]:
    """Main component identity of an INSTANCE: its component set name (e.g. Select), else the main component name."""
    comp = node.get('component') or {}
    return comp.get('componentSetName') or comp.get('componentName') or None


def _segment_css(seg: dict, base_css: Dict[str, str]) -> Dict[str, str]:
    cand: Dict[str, str] = {}
    if seg.get('fontFamily'):
        cand['font-family'] = json.dumps(seg['fontFamily'])
    if seg.get('fontSize') is not None:
        cand['font-size'] = f"{fmt(seg['fontSize'])}px"
    if seg.get('fontWeight') is not None:
        cand['font-weight'] = fmt(seg['fontWeight'])
    if seg.get('lineHeightPx') is not None:
        cand['line-height'] = f"{fmt(seg['lineHeightPx'])}px"
    if seg.get('color'):
        cand['color'] = css_rgb(seg['color'])
    deco = {'UNDERLINE': 'underline', 'STRIKETHROUGH': 'line-through'}.get(seg.get('textDecoration'))
    if deco:
        cand['text-decoration'] = deco
    return {k: v for k, v in cand.items() if base_css.get(k) != v}


def items(ir) -> List[dict]:
    """Every visible node with text, style or a graphic, in document order; graphic internals are skipped."""
    graphics = graphic_roots(ir)
    internals = {member for root, members in graphics.items() for member in members if member != root}
    clusters = decorative_clusters(ir, graphics)
    cluster_first = {cl['memberIds'][0]: cl for cl in clusters if len(cl.get('memberIds') or []) >= 2}
    cluster_skip = {m for cl in clusters for m in (cl.get('memberIds') or [])[1:]}
    result: List[dict] = []

    def visit(node, parent, origin, depth):
        if node.get('visible') is False or node.get('opacity') == 0 or node['id'] in internals or node['id'] in cluster_skip:
            return
        if node['id'] in cluster_first:
            cl = cluster_first[node['id']]
            cbox = cl['box']
            citem = {
                'nodeId': cl['clusterId'],
                'depth': depth,
                'type': 'DECOR_CLUSTER',
                'name': cl['name'],
                'graphic': True,
                'merged': cl['memberIds'],
            }
            if origin:
                citem['box'] = [cbox['x'] - origin['x'], cbox['y'] - origin['y'], cbox['width'], cbox['height']]
            result.append(citem)
            return
        item = {'nodeId': node['id'], 'depth': depth, 'type': node['type'], 'name': node.get('name')}
        box = (node.get('layout') or {}).get('absoluteBoundingBox')
        if box and origin:
            item['box'] = [box['x'] - origin['x'], box['y'] - origin['y'], box['width'], box['height']]
        if node['id'] in graphics:
            item['graphic'] = True
        else:
            if node['type'] == 'TEXT' and node.get('characters'):
                item['text'] = node['characters']
            try:
                css = declarations(node, parent)
            except (ValueError, TypeError, KeyError) as error:
                css, item['unconverted'] = {}, str(error)
            if css:
                item['css'] = css
            if _has_image_fill(node):
                item['image'] = True
                crop = _image_crop(node, box)
                if crop:
                    item['crop'] = crop
                img_paint = next(
                    (p for p in (node.get('fills') or [])
                     if isinstance(p, dict) and p.get('type') == 'IMAGE' and p.get('visible', True) is not False),
                    None,
                )
                img_fx = image_paint_css(img_paint)
                if img_fx:
                    has_stroke = any(
                        isinstance(s, dict) and s.get('visible', True) is not False
                        for s in ((node.get('border') or {}).get('strokes') or [])
                    )
                    if not node.get('children') and not has_stroke:
                        if 'opacity' in img_fx:
                            if 'opacity' in css:
                                css['opacity'] = fmt(round(float(css['opacity']) * float(img_fx['opacity']), 4))
                            else:
                                css['opacity'] = img_fx['opacity']
                        if 'filter' in img_fx:
                            css['filter'] = f"{css['filter']} {img_fx['filter']}".strip() if 'filter' in css else img_fx['filter']
                        if 'mix-blend-mode' in img_fx:
                            css.setdefault('mix-blend-mode', img_fx['mix-blend-mode'])
                        item['css'] = css
                    else:
                        item['imageStyle'] = img_fx
            segs = (node.get('typography') or {}).get('segments') or []
            if segs:
                item['segments'] = [{'text': s['text'], 'css': _segment_css(s, css)} for s in segs]
            variant = (node.get('component') or {}).get('variantProperties') or {}
            if node['type'] == 'INSTANCE':
                item['instance'] = True
                main_name = _main_name(node)
                if main_name:
                    item['main'] = main_name
                if variant:
                    item['variant'] = variant
        result.append(item)
        if node['id'] not in graphics:
            for child in node.get('children', []):
                visit(child, node, origin, depth + 1)

    for root in ir['roots']:
        visit(root, None, (root.get('layout') or {}).get('absoluteBoundingBox'), 0)
    return result


def line(item) -> str:
    """Format one outline entry as an indented single-line text record."""
    quote = lambda value: json.dumps(value, ensure_ascii=False)
    parts = ['#' + item['nodeId'], item['type'], quote(item.get('name'))]
    if 'text' in item:
        parts.append('text=' + quote(item['text']))
    if 'box' in item:
        parts.append('box=[' + ','.join(fmt(round(value, 2)) for value in item['box']) + ']')
    if item.get('graphic'):
        parts.append('graphic')
    if item.get('merged'):
        parts.append('merged=[' + ', '.join('#' + m for m in item['merged']) + ']')
    if item.get('image'):
        parts.append('image')
    if 'crop' in item:
        parts.append('crop={ ' + '; '.join(f'{k}: {v}' for k, v in item['crop'].items()) + ' }')
    if 'imageStyle' in item:
        parts.append('imageStyle={ ' + '; '.join(f'{k}: {v}' for k, v in item['imageStyle'].items()) + ' }')
    if item.get('main'):
        parts.append('main=' + quote(item['main']))
    if item.get('variant'):
        parts.append('variant=' + quote(item['variant']))
    if 'css' in item:
        parts.append('{ ' + '; '.join(f'{prop}: {value}' for prop, value in item['css'].items()) + ' }')
    if 'segments' in item:
        rendered_segs = []
        for seg in item['segments']:
            body = '; '.join(f'{k}: {v}' for k, v in seg['css'].items())
            rendered_segs.append(f"{quote(seg['text'])} {{ {body} }}" if body else f"{quote(seg['text'])} {{}}")
        parts.append('segments=[' + ', '.join(rendered_segs) + ']')
    if 'unconverted' in item:
        parts.append('unconverted=' + quote(item['unconverted']))
    return '  ' * item['depth'] + ' '.join(parts)


def render(ir) -> str:
    """Render the full Design IR into the human- and LLM-readable outline.txt text."""
    header = ('# One line per node: #id TYPE "name" text box=[x,y,w,h] flags { css }\n'
              '# box is relative to the root and only for checking; place elements with flex/gap/padding.\n'
              '# "graphic" nodes are exported as files (graphics.json); do not rebuild their vectors in CSS.\n')
    return header + '\n'.join(line(item) for item in items(ir)) + '\n'


def palette(ir) -> Dict[str, list]:
    """Colors, text styles, radii and spacing used by the design, most frequent first.

    This is what an agent maps onto the project's existing tokens instead of hardcoding values.
    """
    colors, texts, radii, gaps, shadows = Counter(), Counter(), Counter(), Counter(), Counter()
    graphics = {m for members in graphic_roots(ir).values() for m in members}
    for node in walk(ir['roots']):
        if node.get('id') in graphics:
            continue
        for paint in [*(node.get('fills') or []), *((node.get('border') or {}).get('strokes') or [])]:
            if paint.get('type') == 'SOLID' and paint.get('color'):
                colors[css_rgb(paint['color'])] += 1
        typo = node.get('typography')
        if typo and typo.get('fontSize'):
            key = (typo.get('fontFamily'), fmt(typo['fontSize']), fmt(typo.get('fontWeight') or 400),
                   fmt(typo['lineHeightPx']) if typo.get('lineHeightPx') else 'normal')
            texts[key] += 1
        border = node.get('border') or {}
        if border.get('cornerRadius'):
            radii[fmt(border['cornerRadius'])] += 1
        layout = node.get('layout') or {}
        if layout.get('display') == 'flex' and layout.get('gap'):
            gaps[fmt(layout['gap'])] += 1
        for effect in node.get('effects') or []:
            if effect.get('type') == 'DROP_SHADOW':
                offset = effect.get('offset') or {}
                shadows[f"{fmt(offset.get('x', 0))}px {fmt(offset.get('y', 0))}px "
                        f"{fmt(effect.get('radius', 0))}px {css_rgb(effect.get('color'))}"] += 1
    return {
        'colors': [{'value': value, 'uses': uses} for value, uses in colors.most_common()],
        'textStyles': [{'fontFamily': f, 'fontSize': s + 'px', 'fontWeight': w,
                        'lineHeight': (lh + 'px') if lh != 'normal' else lh, 'uses': uses}
                       for (f, s, w, lh), uses in texts.most_common()],
        'radii': [{'value': v + 'px', 'uses': u} for v, u in radii.most_common()],
        'gaps': [{'value': v + 'px', 'uses': u} for v, u in gaps.most_common()],
        'shadows': [{'value': v, 'uses': u} for v, u in shadows.most_common()],
    }


def root_box(ir) -> Optional[dict]:
    """Return the absoluteBoundingBox of the first design root, or None if empty."""
    root = ir['roots'][0] if ir.get('roots') else None
    return (root.get('layout') or {}).get('absoluteBoundingBox') if root else None
