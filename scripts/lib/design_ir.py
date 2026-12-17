#!/usr/bin/env python3
"""Normalize Figma REST nodes into a loss-aware design-to-code IR.

The IR intentionally keeps source Figma values alongside normalized web semantics.
This prevents the code generator/LLM from having to guess layout or visual facts.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional
import hashlib
import json
import math
import re

Node = Dict[str, Any]

VECTOR_TYPES = {"VECTOR", "BOOLEAN_OPERATION", "STAR", "POLYGON", "ELLIPSE", "LINE"}
# 整体可导出为单张 SVG 的向量叶类型（RECTANGLE/ELLIPSE 常带 IMAGE 填充，不算向量叶）
VECTOR_LEAF_TYPES = {"VECTOR", "BOOLEAN_OPERATION", "LINE", "STAR", "REGULAR_POLYGON"}
VECTOR_CONTAINER_TYPES = {"GROUP", "FRAME", "INSTANCE", "COMPONENT", "COMPONENT_SET"}
# denoise 分类用：纯装饰的 Figma 图形类型（移植自 figma-to-code denoise.py）
DECORATIVE_TYPES = {"LINE", "ELLIPSE", "VECTOR", "RECTANGLE", "POLYGON", "STAR", "BOOLEAN_OPERATION"}


def is_empty_render_node(node: Node) -> bool:
    """`absoluteRenderBounds` 显式为 null 的叶子节点 = Figma 判定零可见像素。

    这是 Figma 在算完 mask / 裁切 / 实际像素输出后的最终判决，比 fills/strokes 更可信。
    这类节点落地成 div 会在 flex 流里占位、撑出多余间距，必须排除出 IR。
    仅当 key 存在且值为 null 时触发；key 缺失（旧 API/mock 数据）按不可判定处理。
    """
    if "absoluteRenderBounds" not in node:
        return False
    if node["absoluteRenderBounds"] is not None:
        return False
    if node.get("type") == "TEXT":
        return False
    return not node.get("children")


def is_vector_only_subtree(node: Node, max_depth: int = 10) -> bool:
    """子树是否只由向量图形构成——是则应整体导出为一张 SVG，而不是逐层拆成 div。"""
    if max_depth <= 0:
        return False
    if node.get("visible", True) is False:
        return True
    node_type = node.get("type", "")
    if node_type in VECTOR_LEAF_TYPES:
        return True
    if node_type in {"TEXT", "RECTANGLE", "ELLIPSE"}:
        return False
    children = [c for c in (node.get("children") or []) if isinstance(c, dict)]
    if not children and node_type not in VECTOR_CONTAINER_TYPES:
        return False
    return all(
        is_vector_only_subtree(c, max_depth - 1)
        for c in children if c.get("visible", True) is not False
    )


def node_tags(node: Node) -> List[str]:
    """标注节点性质，供「装饰优先合图 / 内容优先 CSS」决策（移植自 denoise.py）。"""
    tags: List[str] = []
    node_type = node.get("type", "")
    has_text = _raw_has_text_descendant(node)
    if has_text:
        tags.append("keep-text")
    if not has_text and (node_type in DECORATIVE_TYPES or is_vector_only_subtree(node)):
        tags.append("likely-decorative")
    if node_type == "INSTANCE" or node.get("componentId"):
        tags.append("component-instance")
    if node.get("isMask") or any(
        c.get("isMask") for c in (node.get("children") or []) if isinstance(c, dict)
    ):
        tags.append("mask-container")
    return tags


def _raw_has_text_descendant(node: Node) -> bool:
    if node.get("type") == "TEXT":
        return True
    return any(
        _raw_has_text_descendant(c) for c in (node.get("children") or []) if isinstance(c, dict)
    )


def _has_instance_descendant(node: Node) -> bool:
    if node.get("type") == "INSTANCE" or node.get("componentId"):
        return True
    return any(
        _has_instance_descendant(c) for c in (node.get("children") or []) if isinstance(c, dict)
    )


def _has_interaction(node: Node) -> bool:
    if node.get("interactions"):
        return True
    return any(
        _has_interaction(c) for c in (node.get("children") or []) if isinstance(c, dict)
    )


def _is_named_icon(node: Node) -> bool:
    """名字里带 icon/图标 的节点视为语义图标，禁止并入装饰合图。"""
    if re.search(r"(^|[/\s_-])icons?([/\s_-]|$)|图标", node.get("name") or "", re.I):
        return True
    return any(
        _is_named_icon(c) for c in (node.get("children") or []) if isinstance(c, dict)
    )


def _is_decorative_leaf_or_subtree(node: Node) -> bool:
    """单个装饰单元：纯图形/图片/渐变填充叶子，或全由装饰单元组成的子树。

    与 is_vector_only_subtree 不同，这里允许 RECTANGLE/ELLIPSE（带 IMAGE/GRADIENT 填充）、
    GROUP、mask 等混合类型；这是多层装饰叠放（光晕、渐变、纹理、装饰图形簇）的组成单元。
    """
    if node.get("visible", True) is False:
        return False
    if _raw_has_text_descendant(node):
        return False
    if node.get("type") == "INSTANCE" or node.get("componentId"):
        return False
    if node.get("interactions"):
        return False
    if _is_named_icon(node):
        return False
    if node.get("type") in DECORATIVE_TYPES:
        return True
    if node.get("type") in VECTOR_CONTAINER_TYPES:
        children = [c for c in (node.get("children") or []) if isinstance(c, dict)]
        return bool(children) and all(_is_decorative_leaf_or_subtree(c) for c in children)
    return False


def is_decorative_composite(node: Node, max_depth: int = 8) -> bool:
    """多层静态装饰叠放且无文本/交互/实例/命名图标 → 整棵子树按一张图导出（合图候选）。

    与 is_vector_only_subtree 互补：纯向量子树走 SVG，混合装饰子树（含 IMAGE/GRADIENT 填充、
    GROUP、mask）走 PNG 合图。只产「候选」，是否真正合图由 BIND 阶段按语义确认，
    strict（full/anchors）模式不自动合图。判定保守，宁可漏判也不误合并独立语义图标。
    """
    if max_depth <= 0:
        return False
    if node.get("visible", True) is False:
        return False
    if node.get("type") not in VECTOR_CONTAINER_TYPES:
        # 只有容器才有「合图」语义；叶子图形走各自的单节点导出
        return False
    children = [c for c in (node.get("children") or []) if isinstance(c, dict)
                and c.get("visible", True) is not False]
    if len(children) < 2:
        return False
    if any(_raw_has_text_descendant(c) for c in children):
        return False
    if any(_has_instance_descendant(c) for c in children):
        return False
    if any(_has_interaction(c) for c in children):
        return False
    if any(_is_named_icon(c) for c in children):
        return False
    decorative = [c for c in children if _is_decorative_leaf_or_subtree(c)]
    return len(decorative) >= 2


def merge_source_node_ids(node: Node) -> List[str]:
    """合图候选子树的全部可见节点 id（含根），合图后用于逐节点溯源。"""
    return [n.get("id") for n in walk([node]) if n.get("id")]


def visual_evidence(node: Node) -> Dict[str, Any]:
    """Describe visual facts that are explicitly present on a Figma node."""
    fills = paints_to_ir(node.get("fills"))
    strokes = paints_to_ir(node.get("strokes"))
    return {
        "hasText": node.get("type") == "TEXT",
        "hasVector": node.get("type") in VECTOR_TYPES,
        "hasImage": any(p.get("type") == "IMAGE" for p in fills),
        "hasPaint": bool(fills or strokes),
        "hasComponent": bool(node.get("componentId") or node.get("mainComponent")),
    }


def num(v: Any, default: Optional[float] = None) -> Optional[float]:
    """Coerce a value to a finite float, returning the default otherwise."""
    try:
        x = float(v)
        return x if math.isfinite(x) else default
    except (TypeError, ValueError):
        return default


def first_num(*values: Any, default: Optional[float] = None) -> Optional[float]:
    """Return the first finite numeric value without treating zero as missing."""
    for value in values:
        parsed = num(value)
        if parsed is not None:
            return parsed
    return default


def node_geometry(node: Node, field: str) -> Optional[float]:
    """Read node geometry with Figma REST bounding-box and size fallbacks."""
    bounds = node.get("absoluteBoundingBox") or {}
    size = node.get("size") or {}
    if field == "width":
        return first_num(node.get("width"), bounds.get("width"), size.get("x"))
    if field == "height":
        return first_num(node.get("height"), bounds.get("height"), size.get("y"))
    if field in {"x", "y"}:
        return first_num(node.get(field), bounds.get(field))
    raise ValueError(f"Unsupported geometry field: {field}")


def color(value: Optional[Dict[str, Any]], opacity: Any = 1) -> Optional[Dict[str, Any]]:
    """Build an IR color record from a Figma color and opacity."""
    if not isinstance(value, dict):
        return None
    r, g, b = num(value.get("r"), 0), num(value.get("g"), 0), num(value.get("b"), 0)
    color_alpha = num(value.get("a"), 1)
    paint_alpha = num(opacity, 1)
    a = max(0, min(1, color_alpha * paint_alpha))
    return {"r": r, "g": g, "b": b, "a": a}


def paint_to_ir(paint: Any) -> Optional[Dict[str, Any]]:
    """Convert one Figma paint into a loss-aware IR paint record."""
    if not isinstance(paint, dict) or paint.get("visible", True) is False:
        return None
    paint_opacity = num(paint.get("opacity"), 1)
    out: Dict[str, Any] = {
        "type": paint.get("type"),
        "visible": True,
        "opacity": paint_opacity,
        "blendMode": paint.get("blendMode"),
    }
    ptype = paint.get("type")
    if ptype == "SOLID":
        out["color"] = color(paint.get("color"), paint.get("opacity", 1))
    elif ptype in {"GRADIENT_LINEAR", "GRADIENT_RADIAL", "GRADIENT_ANGULAR", "GRADIENT_DIAMOND"}:
        out["gradientHandlePositions"] = paint.get("gradientHandlePositions") or []
        out["gradientStops"] = [
            {"position": s.get("position"), "color": color(s.get("color"), paint_opacity)}
            for s in (paint.get("gradientStops") or []) if isinstance(s, dict)
        ]
    elif ptype == "IMAGE":
        out.update({
            "imageRef": paint.get("imageRef"),
            "scaleMode": paint.get("scaleMode"),
            "scalingFactor": paint.get("scalingFactor"),
            "imageTransform": paint.get("imageTransform"),
            "rotation": num(paint.get("rotation"), 0),
            "filters": paint.get("filters") or {},
        })
    return out


def paints_to_ir(paints: Any) -> List[Dict[str, Any]]:
    """Convert a paint list into IR records, skipping invisible paints."""
    if not isinstance(paints, list):
        return []
    return [p for x in paints if (p := paint_to_ir(x))]


def sizing(node: Node, axis: str) -> Dict[str, Any]:
    """Describe one axis of Figma sizing: mode, value, min, and max."""
    key = "layoutSizingHorizontal" if axis == "horizontal" else "layoutSizingVertical"
    size_key = "width" if axis == "horizontal" else "height"
    value = node.get(key)
    if node.get("type") == "TEXT" and value is None:
        auto_resize = (node.get("style") or {}).get("textAutoResize")
        if axis == "horizontal" and auto_resize == "WIDTH_AND_HEIGHT":
            value = "HUG"
        elif axis == "vertical" and auto_resize in {"HEIGHT", "WIDTH_AND_HEIGHT"}:
            value = "HUG"
    result = {"mode": value or "FIXED", "value": node_geometry(node, size_key)}
    min_key = "minWidth" if axis == "horizontal" else "minHeight"
    max_key = "maxWidth" if axis == "horizontal" else "maxHeight"
    result["min"] = num(node.get(min_key))
    result["max"] = num(node.get(max_key))
    return result


def layout_ir(node: Node) -> Dict[str, Any]:
    """Normalize source layout facts without classifying or inferring geometry."""

    mode = node.get("layoutMode")
    if mode == "HORIZONTAL":
        display, direction = "flex", "row"
    elif mode == "VERTICAL":
        display, direction = "flex", "column"
    elif node.get("layoutWrap") == "WRAP":
        display, direction = "flex", "row"
    else:
        display, direction = "flow", None

    layout = {
        "display": display,
        "direction": direction,
        "wrap": node.get("layoutWrap") == "WRAP",
        "gap": num(node.get("itemSpacing"), 0),
        "counterAxisSpacing": num(node.get("counterAxisSpacing")),
        "itemReverseZIndex": node.get("itemReverseZIndex"),
        "strokesIncludedInLayout": node.get("strokesIncludedInLayout"),
        "padding": {
            "top": num(node.get("paddingTop"), 0), "right": num(node.get("paddingRight"), 0),
            "bottom": num(node.get("paddingBottom"), 0), "left": num(node.get("paddingLeft"), 0),
        },
        "justify": node.get("primaryAxisAlignItems"),
        "align": node.get("counterAxisAlignItems"),
        "sizing": {"horizontal": sizing(node, "horizontal"), "vertical": sizing(node, "vertical")},
        "grow": node.get("layoutGrow"),
        "alignSelf": node.get("layoutAlign"),
        "constraints": node.get("constraints"),
        "relativeTransform": node.get("relativeTransform"),
        "absoluteBoundingBox": node.get("absoluteBoundingBox"),
    }
    explicitly_absolute = node.get("layoutPositioning") == "ABSOLUTE"
    if explicitly_absolute:
        layout["position"], layout["positionSource"] = "absolute", "layoutPositioning"
    else:
        layout["position"], layout["positionSource"] = "flow", "flow"
    layout["classification"] = None
    layout["flowCss"] = None
    layout["flowParentCss"] = None
    return layout



def missing_bound_values(node: Node) -> List[str]:
    """Do not let normalization defaults masquerade as a missing bound property's resolved value."""
    missing = []
    typography_fields = {'fontFamily', 'fontSize', 'fontWeight', 'letterSpacing', 'lineHeight'}
    for prop in node.get('boundVariables') or {}:
        if prop in schema_bound_defaults(node):
            continue
        key = 'lineHeightPx' if prop == 'lineHeight' else prop
        source = (node.get('style') or {}) if prop in typography_fields else node
        if prop == 'individualStrokeWeights':
            valid = all(value is not None for value in individual_stroke_weights(node, True).values())
        elif prop == 'textRangeFills':
            # Keep range facts, but the uniform-text renderer cannot prove their effective values.
            valid = False
        elif prop in ('fills', 'strokes'):
            paints = source.get(key)
            valid = isinstance(paints, list) and bool(paints) and all(
                p.get('type') != 'SOLID' or isinstance(p.get('color'), dict)
                and all(num(p['color'].get(channel)) is not None for channel in ('r', 'g', 'b'))
                for p in paints if isinstance(p, dict) and p.get('visible', True))
        elif prop == 'rectangleCornerRadii':
            radii = source.get(key)
            valid = (isinstance(radii, list) and len(radii) == 4 and all(num(x) is not None for x in radii)) or (
                radii is None and not isinstance(source.get('cornerRadius'), bool)
                and num(source.get('cornerRadius')) is not None)
        elif prop == 'fontFamily':
            valid = isinstance(source.get(key), str) and bool(source[key])
        elif prop in typography_fields or prop in {
                'itemSpacing', 'counterAxisSpacing', 'paddingTop', 'paddingRight', 'paddingBottom',
                'paddingLeft', 'cornerRadius', 'strokeWeight', 'opacity'}:
            valid = not isinstance(source.get(key), bool) and num(source.get(key)) is not None
        else:
            continue
        if not valid:
            missing.append(prop)
    return sorted(missing)


def schema_bound_defaults(node: Node) -> Dict[str, Any]:
    """REST omits default zero padding/itemSpacing; distinguish omission from explicit invalid values."""
    return {prop: 0 for prop in ('paddingTop', 'paddingRight', 'paddingBottom', 'paddingLeft', 'itemSpacing')
            if prop in (node.get('boundVariables') or {}) and prop not in node}


def individual_stroke_weights(node: Node, uniform_fallback: bool = False) -> Dict[str, Optional[float]]:
    """Resolve per-side weights: flat plugin fields, then REST `individualStrokeWeights`.

    REST may bind `individualStrokeWeights` while only returning the uniform weight. `uniform_fallback` fills
    absent sides from `strokeWeight` for value checks only; border facts keep the source sides so a uniform
    stroke still renders as the `border-width` shorthand.
    """
    nested = node.get('individualStrokeWeights')
    nested = nested if isinstance(nested, dict) else {}

    def weight(value: Any) -> Optional[float]:
        return None if isinstance(value, bool) else num(value)

    uniform = weight(node.get('strokeWeight')) if uniform_fallback else None
    result: Dict[str, Optional[float]] = {}
    for side in ('top', 'right', 'bottom', 'left'):
        flat = weight(node.get('stroke' + side.title() + 'Weight'))
        nested_value = weight(nested.get(side))
        if flat is not None:
            result[side] = flat
        elif nested_value is not None:
            result[side] = nested_value
        else:
            result[side] = uniform
    return result


def _solid_color(paints: Any) -> Optional[Dict[str, Any]]:
    for paint in paints_to_ir(paints):
        if paint.get("type") == "SOLID" and paint.get("color"):
            return paint["color"]
    return None


def _text_segments(node: Node) -> List[Dict[str, Any]]:
    """Split mixed-style TEXT runs using Figma characterStyleOverrides + styleOverrideTable."""
    chars = node.get("characters") or ""
    overrides = node.get("characterStyleOverrides") or []
    table = node.get("styleOverrideTable") or {}
    if not chars or not overrides or not isinstance(table, dict) or not table:
        return []
    s = node.get("style") or {}
    base = {
        "fontFamily": s.get("fontFamily"),
        "fontSize": num(s.get("fontSize")),
        "fontWeight": num(s.get("fontWeight")),
        "lineHeightPx": num(s.get("lineHeightPx")),
        "letterSpacing": num(s.get("letterSpacing"), 0),
        "textDecoration": s.get("textDecoration"),
        "color": _solid_color(node.get("fills")),
    }
    runs: List[tuple[List[str], Dict[str, Any]]] = []
    for idx, ch in enumerate(chars):
        oid = str(overrides[idx]) if idx < len(overrides) else "0"
        ov = table.get(oid) if oid != "0" and isinstance(table.get(oid), dict) else None
        eff = dict(base)
        if ov:
            if ov.get("fontFamily"):
                eff["fontFamily"] = ov["fontFamily"]
            for key in ("fontSize", "fontWeight", "lineHeightPx", "letterSpacing"):
                if key in ov and num(ov.get(key)) is not None:
                    eff[key] = num(ov.get(key))
            if ov.get("textDecoration"):
                eff["textDecoration"] = ov["textDecoration"]
            if "fills" in ov:
                ov_color = _solid_color(ov.get("fills"))
                if ov_color is not None:
                    eff["color"] = ov_color
        if runs and runs[-1][1] == eff:
            runs[-1][0].append(ch)
        else:
            runs.append(([ch], eff))
    if all(eff == base for _, eff in runs):
        return []
    return [{"text": "".join(chs), **{k: v for k, v in eff.items() if v is not None}} for chs, eff in runs]


def typography(node: Node) -> Optional[Dict[str, Any]]:
    """Extract typography facts for a TEXT node, or None for other types."""
    if node.get("type") != "TEXT":
        return None
    s = node.get("style") or {}
    out: Dict[str, Any] = {
        "fontFamily": s.get("fontFamily"), "fontPostScriptName": s.get("fontPostScriptName"),
        "fontSize": num(s.get("fontSize")), "fontWeight": s.get("fontWeight"),
        "lineHeightPx": num(s.get("lineHeightPx")), "lineHeightUnit": s.get("lineHeightUnit"),
        "letterSpacing": num(s.get("letterSpacing"), 0), "letterSpacingUnit": s.get("letterSpacingUnit"),
        "textAlignHorizontal": s.get("textAlignHorizontal"), "textAlignVertical": s.get("textAlignVertical"),
        "textCase": s.get("textCase"), "textDecoration": s.get("textDecoration"),
        "paragraphIndent": num(s.get("paragraphIndent")), "paragraphSpacing": num(s.get("paragraphSpacing")),
        "maxLines": s.get("maxLines"), "textAutoResize": s.get("textAutoResize"),
        "textTruncation": s.get("textTruncation"),
        "characters": node.get("characters", ""),
    }
    segments = _text_segments(node)
    if segments:
        out["segments"] = segments
    return out


def effects(node: Node) -> List[Dict[str, Any]]:
    """Collect visible Figma effects such as shadows and blurs."""
    result = []
    for e in node.get("effects") or []:
        if not isinstance(e, dict) or e.get("visible", True) is False:
            continue
        item = dict(e)
        if isinstance(item.get("color"), dict):
            item["color"] = color(item["color"])
        result.append(item)
    return result


def border(node: Node) -> Dict[str, Any]:
    """Extract stroke weights, stroke paints, and corner radii."""
    radii = node.get("rectangleCornerRadii")
    # Figma omits the per-corner array when all four corners use cornerRadius.
    if radii is None and not isinstance(node.get('cornerRadius'), bool) and num(node.get('cornerRadius')) is not None:
        radii = [node['cornerRadius']] * 4
    weights = individual_stroke_weights(node)
    return {
        "strokes": paints_to_ir(node.get("strokes")),
        "strokeWeight": num(node.get("strokeWeight")),
        "strokeTopWeight": weights['top'],
        "strokeRightWeight": weights['right'],
        "strokeBottomWeight": weights['bottom'],
        "strokeLeftWeight": weights['left'],
        "strokeAlign": node.get("strokeAlign"),
        "cornerRadius": num(node.get("cornerRadius")),
        "cornerRadii": [num(x) for x in radii] if isinstance(radii, list) else None,
    }


def asset(node: Node) -> Dict[str, Any]:
    """Collect image references, export settings, and geometry."""
    vector_only = is_vector_only_subtree(node) and bool(node.get("children"))
    composite = is_decorative_composite(node) and not vector_only
    return {
        "imageRef": node.get("imageRef"),
        "imageRefFromPaints": [p.get("imageRef") for p in paints_to_ir(node.get("fills")) if p.get("imageRef")],
        "exportSettings": node.get("exportSettings") or [],
        "fills": paints_to_ir(node.get("fills")),
        "geometry": node.get("geometry"),
        **({"arcData": node.get("arcData")} if node.get("type") == "ELLIPSE" else {}),
        **({"plainLine": not node.get("strokeDashes") and node.get("strokeCap", "NONE") == "NONE"
            and (node.get("complexStrokeProperties") or {}).get("strokeType", "BASIC") == "BASIC"}
           if node.get("type") == "LINE" else {}),
        "fillGeometry": node.get("fillGeometry") or [],
        "strokeGeometry": node.get("strokeGeometry") or [],
        "svgLike": node.get("type") in {"VECTOR", "BOOLEAN_OPERATION", "STAR", "POLYGON", "ELLIPSE"},
        # 整棵子树只有向量 → 导出为一张 SVG，不要逐层还原成 div（见 design-fidelity-rules.md）
        "vectorOnlySubtree": vector_only,
        # 多层静态装饰叠放（混合类型）→ 整棵子树按一张 PNG 导出（合图候选，BIND 确认后生效）。
        # 与 vectorOnlySubtree 互补且互斥：纯向量走 SVG，混合装饰走 PNG；只标记候选，语义确认在 BIND。
        "decorativeCompositeCandidate": composite,
        "mergeSourceNodeIds": merge_source_node_ids(node) if composite else [],
    }



def _variants_from_name(name: Any) -> Dict[str, str]:
    """Parse a variant main component name like 'Size=Small, Type=Primary' into a dict."""
    out: Dict[str, str] = {}
    if not isinstance(name, str) or "=" not in name:
        return out
    for part in name.split(","):
        key, sep, value = part.partition("=")
        if sep and key.strip() and value.strip():
            out[key.strip()] = value.strip()
    return out


def component(node: Node, context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Collect component identity, variant properties, and overrides.

    Figma REST instances carry only `componentId`; the main component name and its component set
    (e.g. `Select`, `PillTabs`) live in the payload's top-level `components` / `componentSets`
    dictionaries, and variant values live in `componentProperties` entries of type VARIANT.
    """
    ctx = context or {}
    comp_id = node.get("componentId")
    main = (ctx.get("components") or {}).get(comp_id) or {} if comp_id else {}
    set_id = main.get("componentSetId")
    main_set = (ctx.get("componentSets") or {}).get(set_id) or {} if set_id else {}
    variants: Dict[str, str] = dict(_variants_from_name(main.get("name")))
    for key, prop in (node.get("componentProperties") or {}).items():
        if isinstance(prop, dict) and prop.get("type") == "VARIANT" and prop.get("value") is not None:
            variants[str(key).split("#", 1)[0]] = str(prop["value"])
    explicit = node.get("variantProperties")
    if isinstance(explicit, dict):
        variants.update({str(k): str(v) for k, v in explicit.items()})
    out = {
        "componentId": comp_id,
        "componentProperties": node.get("componentProperties") or {},
        "componentPropertyReferences": node.get("componentPropertyReferences") or {},
        "variantProperties": variants,
        "styles": node.get("styles") or {},
        "mainComponent": node.get("mainComponent"),
        "overrides": node.get("overrides") or [],
    }
    if main.get("name"):
        out["componentName"] = main["name"]
    if main_set.get("name"):
        out["componentSetName"] = main_set["name"]
    return out


# Nodes with visible=False are filtered out of the IR so a code generator that only
# reads the IR can never render a hidden layer (e.g. a component instance's leftover
# icon slot). Set KEEP_HIDDEN=True to retain them for inspection/traceability.
KEEP_HIDDEN = False



def normalize(
    node: Node,
    z_index: int = 0,
    context=None,
) -> Dict[str, Any]:
    """Recursively normalize a visible Figma node into the Design IR.

    Hidden nodes and zero-pixel nodes are rejected before this function is called,
    including hidden request roots, so the IR never contains a node with
    ``visible=False`` or an explicit ``absoluteRenderBounds=null`` leaf.
    """
    context = context if context is not None else {"hidden": [], "empty": []}
    raw_children: List[Node] = []
    for c in (node.get("children") or []):
        if not isinstance(c, dict):
            continue
        if not KEEP_HIDDEN and c.get("visible", True) is False:
            context["hidden"].append({
                "id": c.get("id"),
                "name": c.get("name"),
                "type": c.get("type"),
                "parentId": node.get("id"),
            })
            continue
        if not KEEP_HIDDEN and is_empty_render_node(c):
            context["empty"].append({
                "id": c.get("id"),
                "name": c.get("name"),
                "type": c.get("type"),
                "parentId": node.get("id"),
            })
            continue
        raw_children.append(c)

    children = [normalize(child, index, context) for index, child in enumerate(raw_children)]
    return {
        "id": node.get("id"), "name": node.get("name"), "type": node.get("type"),
        "visible": node.get("visible", True), "characters": node.get("characters"),
        "tags": node_tags(node), "zIndex": z_index,
        "layout": layout_ir(node),
        "typography": typography(node),

        "fills": paints_to_ir(node.get("fills")), "strokes": paints_to_ir(node.get("strokes")),
        "border": border(node), "effects": effects(node), "opacity": num(node.get("opacity"), 1),
        "blendMode": node.get("blendMode"), "clipsContent": node.get("clipsContent"),
        "overflowDirection": node.get("overflowDirection"), "rotation": num(node.get("rotation"), 0),
        "asset": asset(node), "component": component(node, context),
        "styles": node.get("styles") or {},
        "boundVariables": node.get("boundVariables") or {}, "children": children,
        "provenance": {
            "sourceNodeId": node.get("id"),
            "sourceNodeType": node.get("type"),
            "sourceNodeName": node.get("name"),
            "visualEvidence": visual_evidence(node),
            "missingBoundValues": missing_bound_values(node),
            "schemaBoundDefaults": schema_bound_defaults(node),
        },
        "source": {
            "x": node_geometry(node, "x"), "y": node_geometry(node, "y"),
            "width": node_geometry(node, "width"), "height": node_geometry(node, "height"),
            "absoluteRenderBounds": node.get("absoluteRenderBounds"),
        },
    }


def roots_from_payload(payload: Any) -> List[Node]:
    """Extract document roots from a Figma files/nodes payload."""
    if not isinstance(payload, dict):
        raise ValueError("payload must be an object")
    nodes = payload.get("nodes", payload)
    if not isinstance(nodes, dict):
        raise ValueError("payload does not contain nodes")
    roots = []
    for value in nodes.values():
        if isinstance(value, dict):
            root = value.get("document", value)
            if isinstance(root, dict):
                roots.append(root)
    if not roots:
        raise ValueError("payload contains no document nodes")
    return roots


def _has_text_descendant(node: Dict[str, Any]) -> bool:
    """Return True when the node or any descendant is a TEXT node."""
    if node.get("type") == "TEXT":
        return True
    return any(_has_text_descendant(c) for c in (node.get("children") or []) if isinstance(c, dict))


def collect_warnings(ir_roots: List[Dict[str, Any]]) -> List[str]:
    """Report lossy patterns such as text baked into an image-filled node."""
    warnings: List[str] = []
    stack = list(ir_roots)
    while stack:
        node = stack.pop()
        children = node.get("children") or []
        has_image_fill = any(
            isinstance(f, dict) and f.get("type") == "IMAGE" for f in (node.get("fills") or [])
        )
        if has_image_fill and any(_has_text_descendant(c) for c in children):
            label = node.get("name") or node.get("id") or "unnamed"
            warnings.append(
                f"节点「{label}」同时包含 IMAGE 填充与文本子节点，"
                "建议将图片作为背景、文字渲染为真实文本以分离"
            )
        stack.extend(children)
    return warnings


def collect_token_registry(ir_roots: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    """Flatten node-level variable and style references for downstream generators."""
    registry = {"boundVariables": [], "styles": []}
    stack = list(ir_roots)
    while stack:
        node = stack.pop()
        node_id = node.get("id")
        for field, value in (node.get("boundVariables") or {}).items():
            registry["boundVariables"].append({"nodeId": node_id, "field": field, "value": value})
        for field, value in (node.get("styles") or {}).items():
            registry["styles"].append({"nodeId": node_id, "field": field, "styleId": value})
        stack.extend(c for c in (node.get("children") or []) if isinstance(c, dict))
    return registry


def collect_source_registry(ir_roots: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Flatten source facts so semantic generators cannot invent visual elements silently."""
    registry: List[Dict[str, Any]] = []
    stack = list(ir_roots)
    while stack:
        node = stack.pop()
        provenance = node.get("provenance") or {}
        registry.append({
            "sourceNodeId": provenance.get("sourceNodeId") or node.get("id"),
            "sourceNodeType": provenance.get("sourceNodeType") or node.get("type"),
            "sourceNodeName": provenance.get("sourceNodeName") or node.get("name"),
            "visualEvidence": provenance.get("visualEvidence") or {},
        })
        stack.extend(c for c in (node.get("children") or []) if isinstance(c, dict))
    return registry


def build_ir(payload: Any) -> Dict[str, Any]:
    """Build validated Design IR 2.0 facts from a Figma REST payload."""
    context: Dict[str, Any] = {"hidden": [], "empty": [], "components": {}, "componentSets": {}}
    roots = roots_from_payload(payload)
    for entry in ((payload.get("nodes") if isinstance(payload, dict) else None) or {}).values():
        if isinstance(entry, dict):
            context["components"].update(entry.get("components") or {})
            context["componentSets"].update(entry.get("componentSets") or {})
    visible_roots = []
    for root in roots:
        if not KEEP_HIDDEN and root.get("visible", True) is False:
            context["hidden"].append({
                "id": root.get("id"),
                "name": root.get("name"),
                "type": root.get("type"),
                "parentId": None,
            })
            continue
        visible_roots.append(root)
    ir_roots = [normalize(root, context=context) for root in visible_roots]
    from .node_classifier import enrich_freeform_layouts
    enrich_freeform_layouts(ir_roots)
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    return {
        "schemaVersion": "2.0",
        "source": "figma-source-facts",
        "sourcePayloadSha256": digest,
        "roots": ir_roots,
        "metadata": {
            "nodeCount": sum(1 for _ in walk(ir_roots)),
            "hiddenNodesFiltered": context["hidden"],
            "emptyRenderNodesFiltered": context["empty"],
            "warnings": collect_warnings(ir_roots),
            "tokenRegistry": collect_token_registry(ir_roots),
            "sourceRegistry": collect_source_registry(ir_roots),
            "losses": ["hidden and zero-render nodes excluded from render tree; listed in metadata"],
        },
    }



def walk(roots: List[Node]):
    """Yield every raw node in natural top-to-bottom pre-order DFS."""
    stack = list(reversed(roots))
    while stack:
        n = stack.pop()
        yield n
        children = [c for c in (n.get("children") or []) if isinstance(c, dict)]
        stack.extend(reversed(children))

