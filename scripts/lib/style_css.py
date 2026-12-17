#!/usr/bin/env python3
"""Shared CSS fidelity conversion from normalized Figma facts to CSS declarations.

Consumed by both the React/CSS renderer (`figma_to_react`) and the verification side
(`token_style_evidence`, `style_reference`). Pure functions only: they take normalized
Figma facts and return CSS strings or values. They choose no component, no DOM structure,
and no positioning — placement is decided by the Layout IR.
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Tuple

from .figma_fidelity import (
    gradient_css as _gradient_css,
    bake_rotation_into_linear_gradient as _bake_rotation,
    rad_to_deg as _rad_to_deg,
    letter_spacing_css as _letter_spacing_css,
)


def fmt(v: Any) -> str:
    """Format a numeric value compactly for CSS output."""
    try:
        n = float(v)
    except (TypeError, ValueError):
        return str(v)
    return str(int(n)) if n.is_integer() else f"{n:.4f}".rstrip("0").rstrip(".")


def css_rgb(c: Optional[Dict[str, Any]]) -> Optional[str]:
    """Convert an IR color into an rgba() CSS value."""
    if not c:
        return None
    red = round(float(c.get("r", 0)) * 255)
    green = round(float(c.get("g", 0)) * 255)
    blue = round(float(c.get("b", 0)) * 255)
    return f"rgba({red},{green},{blue},{fmt(c.get('a', 1))})"


def with_paint_opacity(value: str, paint: Dict[str, Any]) -> str:
    """Apply paint opacity to CSS images/gradients when alpha is not embedded."""
    opacity = paint.get("opacity", 1)
    if opacity in (None, 1) or not value:
        return value
    if value.startswith("url("):
        return f"cross-fade({value} {fmt(float(opacity) * 100)}%, transparent)"
    return value


_BLEND_MODES = {
    "MULTIPLY": "multiply", "SCREEN": "screen", "OVERLAY": "overlay",
    "DARKEN": "darken", "LIGHTEN": "lighten", "COLOR_DODGE": "color-dodge",
    "COLOR_BURN": "color-burn", "HARD_LIGHT": "hard-light", "SOFT_LIGHT": "soft-light",
    "DIFFERENCE": "difference", "EXCLUSION": "exclusion", "HUE": "hue",
    "SATURATION": "saturation", "COLOR": "color", "LUMINOSITY": "luminosity",
}


def image_paint_css(paint: Optional[Dict[str, Any]]) -> Dict[str, str]:
    """Translate Figma IMAGE paint-level opacity, colour filters (saturation/contrast/exposure), and blendMode to CSS."""
    if not isinstance(paint, dict) or paint.get("type") != "IMAGE":
        return {}
    out: Dict[str, str] = {}
    opacity = paint.get("opacity", 1)
    if opacity is not None:
        try:
            op_val = float(opacity)
            if abs(op_val - 1.0) > 1e-3:
                out["opacity"] = fmt(round(max(0.0, min(1.0, op_val)), 4))
        except (TypeError, ValueError):
            pass
    flt = paint.get("filters") or {}
    if isinstance(flt, dict) and flt:
        parts: List[str] = []
        for key, fn in (("exposure", "brightness"), ("contrast", "contrast"), ("saturation", "saturate")):
            raw = flt.get(key)
            if raw is None:
                continue
            try:
                val = float(raw)
            except (TypeError, ValueError):
                continue
            if abs(val) > 1e-3:
                parts.append(f"{fn}({fmt(round(max(0.0, 1.0 + val), 4))})")
        if parts:
            out["filter"] = " ".join(parts)
    bmode = _BLEND_MODES.get(paint.get("blendMode") or "")
    if bmode:
        out["mix-blend-mode"] = bmode
    return out


def css_paint(
    p: Dict[str, Any],
    asset_urls: Dict[str, str],
    box: Optional[Dict[str, Any]] = None,
) -> Optional[str]:
    """Convert one IR paint into a CSS color, image URL, or gradient."""
    ptype = p.get("type")
    if ptype == "SOLID":
        return css_rgb(p.get("color"))
    if ptype == "IMAGE":
        ref = p.get("imageRef")
        if ref and ref in asset_urls:
            return with_paint_opacity(f'url("{asset_urls[ref]}")', p)
        return None
    if ptype and ptype.startswith("GRADIENT_"):
        # 精确渐变：线性做 stop 投影到渐变线，径向/角向还原椭圆半径+圆心/起始角
        # （借鉴 figma-to-code，取代原先直接套用归一化 position 的粗糙实现）。
        width = float((box or {}).get("width") or 0)
        height = float((box or {}).get("height") or 0)
        return _gradient_css(p, width, height, css_rgb)
    return None


def first_visible(paints: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Return the first visible paint."""
    return next((p for p in paints if p.get("visible", True)), None)


def border_radius(border: Dict[str, Any]) -> Optional[str]:
    """Render per-corner or uniform border radius as CSS."""
    radii = border.get("cornerRadii")
    if isinstance(radii, list) and len(radii) == 4:
        values = [fmt(x) for x in radii]
        if any(float(x or 0) for x in radii):
            return " ".join(x + "px" for x in values)
    radius = border.get("cornerRadius")
    return f"{fmt(radius)}px" if radius not in (None, 0) else None


def effects_css(effects: List[Dict[str, Any]], is_text: bool = False) -> List[str]:
    """Convert Figma effects into box-shadow/text-shadow, filter, and backdrop-filter rules.

    TEXT 节点的投影用 text-shadow（不支持 inset/spread），其余用 box-shadow。
    """
    shadows = []
    filters = []
    backdrop = []
    for effect in effects:
        effect_type = effect.get("type")
        if effect_type in {"DROP_SHADOW", "INNER_SHADOW"}:
            offset = effect.get("offset") or {}
            x = fmt(offset.get("x", 0))
            y = fmt(offset.get("y", 0))
            blur = fmt(effect.get("radius", 0))
            color_value = css_rgb(effect.get("color")) or "rgba(0,0,0,0)"
            if is_text:
                # text-shadow 不支持 inset/spread；INNER_SHADOW 对文字无对应，跳过
                if effect_type == "DROP_SHADOW":
                    shadows.append(f"{x}px {y}px {blur}px {color_value}")
            else:
                spread = fmt(effect.get("spread", 0))
                inset = "inset " if effect_type == "INNER_SHADOW" else ""
                shadows.append(f"{inset}{x}px {y}px {blur}px {spread}px {color_value}")
        elif effect_type == "LAYER_BLUR":
            # Figma progressive blur feathers only one edge (startRadius -> radius); applying a uniform CSS
            # filter:blur() across the whole box destroys sharp illustrations (e.g. header mascots).
            # Figma's blur radius is ~2x CSS Gaussian sigma, so divide by 2 to match rendered softness.
            if effect.get("blurType") != "PROGRESSIVE":
                css_blur = round(float(effect.get("radius") or 0) / 2.0, 2)
                filters.append(f"blur({fmt(css_blur)}px)")
        elif effect_type == "BACKGROUND_BLUR":
            css_blur = round(float(effect.get("radius") or 0) / 2.0, 2)
            backdrop.append(f"blur({fmt(css_blur)}px)")
    out = []
    if shadows:
        prop = "text-shadow" if is_text else "box-shadow"
        out.append(f"{prop}: " + ", ".join(shadows) + ";")
    if filters:
        out.append("filter: " + " ".join(filters) + ";")
    if backdrop:
        out.append("backdrop-filter: " + " ".join(backdrop) + ";")
    return out


def text_css(ir: Dict[str, Any]) -> List[str]:
    """Render typography facts as CSS declarations."""
    typography = ir.get("typography") or {}
    out = []
    if typography.get("fontFamily"):
        out.append(f"font-family: {json.dumps(typography['fontFamily'])};")
    if typography.get("fontSize") is not None:
        out.append(f"font-size: {fmt(typography['fontSize'])}px;")
    if typography.get("fontWeight") is not None:
        out.append(f"font-weight: {fmt(typography['fontWeight'])};")
    if typography.get("lineHeightPx") is not None:
        out.append(f"line-height: {fmt(typography['lineHeightPx'])}px;")
    elif typography.get("lineHeightUnit") == "AUTO":
        out.append("line-height: normal;")
    ls_value = _letter_spacing_css(typography)
    if ls_value:
        # PERCENT 单位按字号换算为 px（CSS letter-spacing 不接受百分比）
        out.append(f"letter-spacing: {ls_value};")
    if typography.get("paragraphIndent") not in (None, 0):
        out.append(f"text-indent: {fmt(typography['paragraphIndent'])}px;")
    if typography.get("paragraphSpacing") not in (None, 0):
        out.append(f"margin-block-end: {fmt(typography['paragraphSpacing'])}px;")
    alignment = {
        "CENTER": "center",
        "RIGHT": "right",
        "LEFT": "left",
        "JUSTIFIED": "justify",
    }
    if typography.get("textAlignHorizontal") in alignment:
        out.append(f"text-align: {alignment[typography['textAlignHorizontal']]};")
    text_case = typography.get("textCase")
    if text_case == "UPPER":
        out.append("text-transform: uppercase;")
    elif text_case == "LOWER":
        out.append("text-transform: lowercase;")
    elif text_case == "TITLE":
        out.append("text-transform: capitalize;")
    decoration = typography.get("textDecoration")
    if decoration == "UNDERLINE":
        out.append("text-decoration: underline;")
    elif decoration == "STRIKETHROUGH":
        out.append("text-decoration: line-through;")
    max_lines = typography.get("maxLines")
    if max_lines:
        out.extend(
            [
                "display: -webkit-box;",
                "-webkit-box-orient: vertical;",
                f"-webkit-line-clamp: {int(max_lines)};",
                "overflow: hidden;",
            ]
        )
    elif typography.get("textTruncation") == "ENDING":
        out.extend(["overflow: hidden;", "text-overflow: ellipsis;", "white-space: nowrap;"])
    return out


def layout_css(ir: Dict[str, Any], parent: Optional[Dict[str, Any]]) -> List[str]:
    """Render layout, sizing, padding, and explicit absolute positioning."""
    layout = ir.get("layout") or {}
    out = []
    if layout.get("display") == "flex":
        out += ["display: flex;", f"flex-direction: {layout.get('direction', 'row')};"]
        if layout.get("wrap"):
            out.append("flex-wrap: wrap;")
        justify = {
            "MIN": "flex-start",
            "CENTER": "center",
            "MAX": "flex-end",
            "SPACE_BETWEEN": "space-between",
        }.get(layout.get("justify"))
        align = {
            "MIN": "flex-start",
            "CENTER": "center",
            "MAX": "flex-end",
            "BASELINE": "baseline",
            "STRETCH": "stretch",
        }.get(layout.get("align"))
        if justify:
            out.append(f"justify-content: {justify};")
        if align:
            out.append(f"align-items: {align};")
        if layout.get("gap") not in (None, 0):
            out.append(f"gap: {fmt(layout['gap'])}px;")
        if layout.get("wrap") and layout.get("counterAxisSpacing") not in (None, 0):
            out.append(f"row-gap: {fmt(layout['counterAxisSpacing'])}px;")
    elif layout.get("display") in ("flow", "grid"):
        flow_parent = layout.get("flowParentCss")
        if flow_parent:
            # node_classifier 已把自由布局子节点换算成 flex 纵向流或 grid（移植自 figma-to-code）
            out += [f"{prop}: {value};" for prop, value in flow_parent.items()]
    sizing = layout.get("sizing") or {}
    flow_css = layout.get("flowCss") or {}
    # 流式换算出的宽高是最终事实，Figma 原始 sizing 不再重复声明
    flow_declared = set(flow_css) | set(layout.get("flowParentCss") or {})
    for axis, css_axis in (("horizontal", "width"), ("vertical", "height")):
        axis_sizing = sizing.get(axis) or {}
        mode = axis_sizing.get("mode")
        value = axis_sizing.get("value")
        if css_axis in flow_declared:
            pass
        elif mode == "FILL":
            out.append(f"{css_axis}: 100%;")
        elif mode == "HUG":
            out.append(f"{css_axis}: fit-content;")
        elif value is not None:
            out.append(f"{css_axis}: {fmt(value)}px;")
        if axis_sizing.get("min") is not None:
            out.append(f"min-{css_axis}: {fmt(axis_sizing['min'])}px;")
        if axis_sizing.get("max") is not None:
            out.append(f"max-{css_axis}: {fmt(axis_sizing['max'])}px;")
    if flow_css:
        out += [f"{prop}: {value};" for prop, value in flow_css.items()]

    padding = layout.get("padding") or {}
    if any(padding.get(k, 0) for k in ("top", "right", "bottom", "left")):
        out.append(
            "padding: {}px {}px {}px {}px;".format(
                fmt(padding.get("top", 0)),
                fmt(padding.get("right", 0)),
                fmt(padding.get("bottom", 0)),
                fmt(padding.get("left", 0)),
            )
        )
    if layout.get("grow") == 1:
        out.append("flex-grow: 1;")
    if layout.get("alignSelf") == "STRETCH" and "align-self" not in flow_css:
        out.append("align-self: stretch;")
    if layout.get("position") == "absolute":
        out.append("position: absolute;")
        box = ir.get("source") or {}
        parent_box = (parent or {}).get("source") or {}
        constraints = layout.get("constraints") or {}
        horizontal = constraints.get("horizontal")
        vertical = constraints.get("vertical")
        left = (
            box.get("x") - parent_box.get("x", 0)
            if box.get("x") is not None and parent_box.get("x") is not None
            else None
        )
        top = (
            box.get("y") - parent_box.get("y", 0)
            if box.get("y") is not None and parent_box.get("y") is not None
            else None
        )
        right = (
            parent_box.get("width") - left - box.get("width")
            if parent_box.get("width") is not None and left is not None and box.get("width") is not None
            else None
        )
        bottom = (
            parent_box.get("height") - top - box.get("height")
            if parent_box.get("height") is not None and top is not None and box.get("height") is not None
            else None
        )
        is_full_bleed_bg = (
            layout.get("classification") == "background"
            and left is not None and top is not None and right is not None and bottom is not None
            and max(abs(left), abs(top), abs(right), abs(bottom)) <= 4
        )
        if is_full_bleed_bg:
            out = [rule for rule in out if not rule.startswith(("width:", "height:"))]
            out.extend(["inset: 0;", "width: 100%;", "height: 100%;"])
        else:
            pw_val = float(parent_box.get("width") or 0)
            prefer_right_anchor = (
                horizontal in (None, "LEFT")
                and pw_val >= 320
                and left is not None and right is not None
                and left > 0 and right >= -32 and right < left * 0.4
            )
            if (horizontal in {"RIGHT"} or prefer_right_anchor) and right is not None:
                out.append(f"right: {fmt(right)}px;")
            elif horizontal in {"LEFT_RIGHT", "STRETCH"} and left is not None and right is not None:
                out.extend([f"left: {fmt(left)}px;", f"right: {fmt(right)}px;"])
                out = [rule for rule in out if not rule.startswith("width:")]
            elif left is not None:
                out.append(f"left: {fmt(left)}px;")
            if vertical in {"BOTTOM"} and bottom is not None:
                out.append(f"bottom: {fmt(bottom)}px;")
            elif vertical in {"TOP_BOTTOM", "STRETCH"} and top is not None and bottom is not None:
                out.extend([f"top: {fmt(top)}px;", f"bottom: {fmt(bottom)}px;"])
                out = [rule for rule in out if not rule.startswith("height:")]
            elif top is not None:
                out.append(f"top: {fmt(top)}px;")
    if any(child.get("layout", {}).get("position") == "absolute" for child in (ir.get("children") or [])):
        if "position: relative;" not in out:
            out.append("position: relative;")
    return out


def background_values(
    fills: List[Dict[str, Any]],
    asset_urls: Dict[str, str],
    box: Optional[Dict[str, Any]],
) -> List[Tuple[str, Dict[str, Any]]]:
    """Convert all visible paints into CSS layers, preserving their order."""
    result = []
    for paint in fills:
        value = css_paint(paint, asset_urls, box)
        if value:
            result.append((value, paint))
    return list(reversed(result))


def background_layer(paint: Dict[str, Any], value: str) -> tuple[str, str, str]:
    """Return value, blend mode, and size entries for one CSS background layer."""
    layer = value
    blend = "normal"
    size = "auto"
    if paint.get("type") == "IMAGE":
        if paint.get("scaleMode") == "FIT":
            size = "contain"
        elif paint.get("scaleMode") == "STRETCH":
            size = "100% 100%"
        elif paint.get("scaleMode") == "TILE":
            size = "auto"
        else:
            size = "cover"
    return layer, blend, size


def visual_css(ir: Dict[str, Any], asset_urls: Dict[str, str]) -> List[str]:
    """Render fills, borders, effects, opacity, overflow, and rotation."""
    out = []
    fills = ir.get("fills") or []
    box = ir.get("source")
    layers = background_values(fills, asset_urls, box)
    value = layers[0][0] if layers else None
    paint = layers[0][1] if layers else None
    if ir.get("type") != "TEXT":
        if layers:
            image_layers = []
            blend_layers = []
            size_layers = []
            for layer_value, layer_paint in layers:
                if layer_value.startswith(
                    ("url(", "cross-fade(", "linear-gradient", "radial-gradient", "conic-gradient")
                ):
                    rendered, blend, size = background_layer(layer_paint, layer_value)
                    image_layers.append(rendered)
                    blend_layers.append(blend)
                    size_layers.append(size)
            solid_layers = [item[0] for item in layers if item[0].startswith("rgba(")]
            if len(layers) > 1:
                for solid in solid_layers:
                    image_layers.append(f"linear-gradient({solid}, {solid})")
                    blend_layers.append("normal")
                    size_layers.append("auto")
                solid_layers = []
            if image_layers:
                out.append("background-image: " + ", ".join(image_layers) + ";")
                out.append("background-blend-mode: " + ", ".join(blend_layers) + ";")
                out.append("background-size: " + ", ".join(size_layers) + ";")
            if solid_layers:
                out.append(f"background-color: {solid_layers[-1]};")
    elif value and not value.startswith("url("):
        out.append(f"color: {value};")
    radius = border_radius(ir.get("border") or {})
    if radius:
        out.append(f"border-radius: {radius};")
    elif ir.get("type") == "ELLIPSE":
        out.append("border-radius: 50%;")
    border = ir.get("border") or {}
    strokes = border.get("strokes") or []
    stroke_paint = first_visible(strokes)
    stroke_value = css_paint(stroke_paint, asset_urls, box) if stroke_paint else None
    if stroke_value:
        align = border.get("strokeAlign")
        is_gradient_stroke = stroke_value.startswith(("linear-gradient", "radial-gradient", "conic-gradient"))
        weights = [
            border.get(key)
            for key in ("strokeTopWeight", "strokeRightWeight", "strokeBottomWeight", "strokeLeftWeight")
        ]
        uniform = all(weight is None for weight in weights)
        weight = fmt(border.get("strokeWeight") or 1)
        if ir.get("type") == "LINE" and (ir.get("asset") or {}).get("plainLine"):
            out.append(f"border-top: {weight}px solid {stroke_value};")
        elif is_gradient_stroke:
            # 渐变描边：CSS border 不接受渐变色，改用合法的 border-image
            out.append(f"border: {weight}px solid transparent;")
            out.append(f"border-image: {stroke_value} 1;")
        elif uniform:
            if align == "OUTSIDE":
                # OUTSIDE 描边不占盒模型 → 用 outline，避免撑大布局尺寸
                out.append(f"outline: {weight}px solid {stroke_value};")
            else:
                out.append(f"border: {weight}px solid {stroke_value};")
                if align == "INSIDE":
                    out.append("box-sizing: border-box;")  # INSIDE 描边不撑大盒子
        else:
            for side, side_weight in zip(("top", "right", "bottom", "left"), weights):
                if side_weight is not None:
                    out.append(f"border-{side}: {fmt(side_weight)}px solid {stroke_value};")
            if align == "INSIDE":
                out.append("box-sizing: border-box;")
    out += effects_css(ir.get("effects") or [], is_text=ir.get("type") == "TEXT")
    if not ir.get("children") and ir.get("type") in ("ELLIPSE", "RECTANGLE") and any(
        e.get("type") == "LAYER_BLUR" and e.get("blurType") != "PROGRESSIVE" and float(e.get("radius") or 0) >= 20
        for e in (ir.get("effects") or [])
    ):
        out.append("pointer-events: none;")
    if ir.get("opacity") not in (None, 1):
        out.append(f"opacity: {fmt(ir['opacity'])};")
    if ir.get("clipsContent"):
        out.append("overflow: hidden;")
    rotation = ir.get("rotation")
    if rotation not in (None, 0) and abs(float(rotation)) > 1e-4:
        deg = round(_rad_to_deg(float(rotation)), 2)  # Figma rotation 单位为弧度
        node_type = ir.get("type")
        is_vector = node_type in {
            "VECTOR",
            "BOOLEAN_OPERATION",
            "STAR",
            "POLYGON",
            "REGULAR_POLYGON",
            "ELLIPSE",
            "LINE",
        }
        has_image_fill = any((f or {}).get("type") == "IMAGE" for f in fills)
        grad_idx = next(
            (i for i, rule in enumerate(out) if rule.startswith("background-image:") and "gradient" in rule),
            None,
        )
        if grad_idx is not None:
            # 渐变背景：把旋转 bake 进渐变角度，避免 CSS rotate 改变渐变视觉方向
            out[grad_idx] = _bake_rotation(out[grad_idx], deg)
        elif not is_vector and not has_image_fill:
            # VECTOR 导出为 SVG、IMAGE 填充导出为 PNG 均已 bake 旋转，避免二次旋转
            out.append(f"transform: rotate({deg:g}deg);")
    blend_modes = {
        "MULTIPLY": "multiply",
        "SCREEN": "screen",
        "OVERLAY": "overlay",
        "DARKEN": "darken",
        "LIGHTEN": "lighten",
        "COLOR_DODGE": "color-dodge",
        "COLOR_BURN": "color-burn",
        "HARD_LIGHT": "hard-light",
        "SOFT_LIGHT": "soft-light",
        "DIFFERENCE": "difference",
        "EXCLUSION": "exclusion",
        "HUE": "hue",
        "SATURATION": "saturation",
        "COLOR": "color",
        "LUMINOSITY": "luminosity",
    }
    if ir.get("blendMode") in blend_modes:
        out.append(f"mix-blend-mode: {blend_modes[ir['blendMode']]};")
    return out
