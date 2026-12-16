"""Deterministic HTML + CSS reference skeleton compiled from Design IR.

Not meant to be committed directly into user source code. Instead, it gives smaller or non-visual models
(e.g. text-only coding models) a 100% geometrically accurate blueprint — exact column widths, 2D grids,
overlay coordinates, blur glows, image crops, rich-text spans, asset paths, and every `data-figma-node`
marker — so implementation becomes translating an exact blueprint into React/Vue components.
"""
from __future__ import annotations

import html
import json
import re
from typing import Any, Dict, List, Optional

from .common import slug
from .graphics import crop_css, decorative_clusters, graphic_roots, raster_roots
from .outline import _main_name, _segment_css, declarations
from .property_diff import interactive_roles_map
from .style_css import fmt, image_paint_css


def _cls(node_id: str) -> str:
    return "n-" + re.sub(r"[^A-Za-z0-9]+", "-", node_id).strip("-")


REUSE_HINTS = {
    "select": "reuse project/UI-library Select, or wrap this exact pill as a custom trigger of Dropdown/Popover (component-selection.md L1-L3)",
    "tab": "reuse project/UI-library Tabs/Segmented when variants or local tokens can match; else native buttons + selected state (L1-L4)",
}


def _css_block(selector: str, props: Dict[str, str]) -> str:
    body = "; ".join(f"{k}: {v}" for k, v in props.items() if v is not None and v != "")
    return f"  {selector} {{ {body}; }}"


def _image_paint(node: dict) -> Optional[dict]:
    for paint in node.get("fills") or []:
        if isinstance(paint, dict) and paint.get("type") == "IMAGE" and paint.get("visible", True) is not False:
            return paint
    return None


def render_skeleton(
    ir: Dict[str, Any],
    asset_map: Optional[Dict[str, str]] = None,
    pre_cropped_ids: Optional[set] = None,
) -> str:
    """Render the Design IR into a self-contained HTML + CSS reference file.

    Args:
        ir: Compiled Design IR (already enriched by node_classifier).
        asset_map: Optional {nodeId: project-relative file path} from export_assets.py.
        pre_cropped_ids: Optional set of nodeIds whose exported bitmap is already pre-cropped to exact bounds.
    """
    asset_map = asset_map or {}
    pre_cropped_ids = pre_cropped_ids or set()
    g_roots = graphic_roots(ir)
    rasters = raster_roots(ir, g_roots)
    g_internals = {m for r, ms in g_roots.items() for m in ms if m != r}
    clusters = decorative_clusters(ir, g_roots)
    cluster_first_member: Dict[str, dict] = {}
    cluster_skipped: set = set()
    for cl in clusters:
        mids = cl.get("memberIds") or []
        if len(mids) >= 2:
            cluster_first_member[mids[0]] = cl
            cluster_skipped.update(mids[1:])
    roles_by_id: Dict[str, str] = {}
    for root in ir.get("roots") or []:
        roles_by_id.update(interactive_roles_map(root))

    styles: List[str] = [
        "  *, *::before, *::after { box-sizing: border-box; }",
        "  body { margin: 0; font-family: Inter, -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; }",
        "  p, h1, h2, h3, h4 { margin: 0; }",
        "  button { appearance: none; background: none; border: 0; padding: 0; font: inherit; color: inherit; text-align: inherit; cursor: pointer; }",
    ]
    seen_selectors = set()

    def add_style(node_id: str, props: Dict[str, str]) -> str:
        cname = _cls(node_id)
        if cname not in seen_selectors and props:
            seen_selectors.add(cname)
            styles.append(_css_block(f".{cname}", props))
        return cname

    def graphic_css(node: dict, parent: Optional[dict]) -> Dict[str, str]:
        props: Dict[str, str] = {"display": "block"}
        src = node.get("source") or {}
        if src.get("width") is not None:
            props["width"] = f"{fmt(src['width'])}px"
        if src.get("height") is not None:
            props["height"] = f"{fmt(src['height'])}px"
        layout = node.get("layout") or {}
        if layout.get("position") == "absolute":
            p_src = (parent or {}).get("source") or {}
            props["position"] = "absolute"
            left = (src["x"] - p_src["x"]) if src.get("x") is not None and p_src.get("x") is not None else None
            top = (src["y"] - p_src["y"]) if src.get("y") is not None and p_src.get("y") is not None else None
            right = (
                p_src["width"] - left - src["width"]
                if p_src.get("width") is not None and left is not None and src.get("width") is not None
                else None
            )
            bottom = (
                p_src["height"] - top - src["height"]
                if p_src.get("height") is not None and top is not None and src.get("height") is not None
                else None
            )
            if (
                layout.get("classification") == "background"
                and left is not None and top is not None and right is not None and bottom is not None
                and max(abs(left), abs(top), abs(right), abs(bottom)) <= 4
            ):
                props["inset"] = "0"
                props["width"] = "100%"
                props["height"] = "100%"
            else:
                pw_val = float(p_src.get("width") or 0)
                horiz = ((layout.get("constraints") or {}).get("horizontal"))
                if (
                    horiz == "RIGHT"
                    or (horiz in (None, "LEFT") and pw_val >= 320 and left is not None and right is not None
                        and left > 0 and right >= -32 and right < left * 0.4)
                ) and right is not None:
                    props["right"] = f"{fmt(right)}px"
                elif left is not None:
                    props["left"] = f"{fmt(left)}px"
                if top is not None:
                    props["top"] = f"{fmt(top)}px"
            fc = layout.get("flowCss")
            if isinstance(fc, dict) and fc.get("z-index"):
                props["z-index"] = fc["z-index"]
        else:
            props["flex-shrink"] = "0"
            for k, v in (layout.get("flowCss") or {}).items():
                props.setdefault(k, v)
        return props

    def emit(node: dict, parent: Optional[dict], depth: int) -> List[str]:
        nid = node.get("id") or ""
        if node.get("visible") is False or node.get("opacity") == 0 or nid in g_internals or nid in cluster_skipped:
            return []
        pad = "  " * depth
        if nid in cluster_first_member:
            cl = cluster_first_member[nid]
            cid = cl["clusterId"]
            cname_label = cl.get("name") or cid
            synth = {
                "id": cid,
                "name": cname_label,
                "source": cl["box"],
                "layout": {"position": "absolute", "constraints": {"horizontal": None}},
            }
            src_path = asset_map.get(cid) or f"assets/{slug(cname_label)}-{slug(cid)}.png"
            cname = add_style(cid, graphic_css(synth, parent))
            merged_note = ", ".join(cl.get("memberIds") or [])
            return [
                f"{pad}<!-- DECOR CLUSTER ({len(cl.get('memberIds') or [])} layers merged: {html.escape(merged_note)}) -->",
                f'{pad}<img class="{cname}" data-figma-node="{html.escape(cid, quote=True)}" '
                f'src="{html.escape(src_path, quote=True)}" alt="{html.escape(cname_label, quote=True)}" />',
            ]
        name = node.get("name") or ""
        ntype = node.get("type") or "FRAME"
        esc_id = html.escape(nid, quote=True)
        esc_name = html.escape(name, quote=True)

        # 1. Exported graphic root (icon / vector illustration / composite)
        if nid in g_roots:
            ext = "png" if nid in rasters else "svg"
            src_path = asset_map.get(nid) or f"assets/{slug(name)}-{slug(nid)}.{ext}"
            cname = add_style(nid, graphic_css(node, parent))
            return [f'{pad}<img class="{cname}" data-figma-node="{esc_id}" '
                    f'src="{html.escape(src_path, quote=True)}" alt="{esc_name}" />']

        props = declarations(node, parent)
        if depth == 1:
            src_w = float((node.get("source") or {}).get("width") or 0)
            is_overlay_root = bool(re.search(
                r"(?:\b(?:modal|dialog|drawer|popover|tooltip|sheet)\b|弹窗|弹框|抽屉|浮层|气泡)",
                name, re.I,
            ))
            if src_w >= 640 and not is_overlay_root:
                props["width"] = "100%"
                props["min-width"] = "0"

        # 2. Text node (plain or mixed-style rich text segments)
        if ntype == "TEXT":
            cname = add_style(nid, props)
            segs = (node.get("typography") or {}).get("segments") or []
            if segs:
                inner_parts = []
                for seg in segs:
                    diff = _segment_css(seg, props)
                    seg_txt = html.escape(seg.get("text") or "").replace("\n", "<br />")
                    if diff:
                        inline = "; ".join(f"{k}: {v}" for k, v in diff.items())
                        inner_parts.append(f'<span style="{html.escape(inline, quote=True)}">{seg_txt}</span>')
                    else:
                        inner_parts.append(f"<span>{seg_txt}</span>")
                inner = "".join(inner_parts)
            else:
                inner = html.escape(node.get("characters") or "").replace("\n", "<br />")
            return [f'{pad}<p class="{cname}" data-figma-node="{esc_id}">{inner}</p>']

        # 3. Container / shape / component instance
        img_paint = _image_paint(node)
        img_child_line = None
        if img_paint:
            src_box = node.get("source") or {}
            crop = None if nid in pre_cropped_ids else crop_css(
                img_paint.get("imageTransform"), src_box.get("width"), src_box.get("height")
            )
            img_fx = image_paint_css(img_paint)
            img_src = asset_map.get(nid) or f"assets/{slug(name)}-{slug(nid)}.png"
            if crop:
                props.setdefault("position", "relative")
                props.setdefault("overflow", "hidden")
                c_props = {**crop, "max-width": "none", "display": "block", **img_fx}
            else:
                fit = {"FIT": "contain", "STRETCH": "fill"}.get(img_paint.get("scaleMode"), "cover")
                c_props = {"width": "100%", "height": "100%", "object-fit": fit, "display": "block", **img_fx}
            c_style = "; ".join(f"{k}: {v}" for k, v in c_props.items())
            img_child_line = f'{pad}  <img src="{html.escape(img_src, quote=True)}" alt="{esc_name}" style="{c_style}" />'

        cname = add_style(nid, props)
        lines: List[str] = []
        role = roles_by_id.get(nid)
        if ntype == "INSTANCE":
            variant = (node.get("component") or {}).get("variantProperties") or {}
            v_note = f" variant={json.dumps(variant, ensure_ascii=False)}" if variant else ""
            main_name = _main_name(node)
            m_note = f" main={json.dumps(main_name, ensure_ascii=False)}" if main_name else ""
            lines.append(f"{pad}<!-- INSTANCE {json.dumps(name, ensure_ascii=False)}{m_note}{v_note} -->")
        if role in REUSE_HINTS:
            lines.append(f"{pad}<!-- REUSE HINT ({role}): {REUSE_HINTS[role]} -->")
        if role == "input":
            hint_texts = [
                (ch.get("characters") or "").strip().replace("\n", " ")
                for ch in (node.get("children") or [])
                if isinstance(ch, dict) and ch.get("type") == "TEXT" and (ch.get("characters") or "").strip()
            ]
            ph = f' (placeholder={json.dumps(hint_texts[0][:60], ensure_ascii=False)})' if hint_texts else ""
            lines.append(
                f"{pad}<!-- INTERACTIVE INPUT{ph}: implement with real <input>/<textarea> or UI library Input "
                f"+ controlled state (value/onChange or v-model), NOT static dead text! -->"
            )

        child_lines: List[str] = []
        if img_child_line:
            child_lines.append(img_child_line)
        for child in node.get("children") or []:
            if isinstance(child, dict):
                child_lines.extend(emit(child, node, depth + 1))

        if depth == 1:
            tag, extra_attr = "section", ""
        elif role in ("button", "tab", "select"):
            tag = "button"
            extra_attr = ' type="button"' + (' role="tab"' if role == "tab" else "")
        else:
            tag, extra_attr = "div", ""
        marker_attr = "" if node.get("synthetic") else f' data-figma-node="{esc_id}"'
        if not child_lines:
            lines.append(f'{pad}<{tag}{extra_attr} class="{cname}"{marker_attr}></{tag}>')
        else:
            lines.append(f'{pad}<{tag}{extra_attr} class="{cname}"{marker_attr}>')
            lines.extend(child_lines)
            lines.append(f"{pad}</{tag}>")
        return lines

    body_lines: List[str] = []
    for root in ir.get("roots") or []:
        body_lines.extend(emit(root, None, 1))

    return "\n".join([
        "<!doctype html>",
        "<!-- Deterministic reference blueprint generated from Figma Design IR (baseline viewport geometry). -->",
        "<!-- Translate this exact DOM hierarchy, proportions, 2D grids, overlay coordinates, and data-figma-node -->",
        "<!-- markers into your target React / Vue components; replace INSTANCE blocks with project UI components. -->",
        "<!-- INTERACTIVE PAGEVIEW RULE: Do NOT deliver static dead <div>/<p> shells! Use real <input>/<textarea>, -->",
        "<!-- <button>, internal UI state (useState/ref for tabs, selection, dropdowns, inputs), and typed props/mock data. -->",
        "<!-- RESPONSIVE RULE: For full-page layouts (not modals/popovers), translate the root frame's fixed width -->",
        "<!-- to `width: 100%; min-width: 0` (following project shell) and full-row equal-width card grids to -->",
        "<!-- `repeat(N, minmax(0, 1fr))` so the page adapts across 1280 / 1440 / 1920 while staying pixel-exact at source viewport. -->",
        '<html lang="en">',
        "<head>",
        '  <meta charset="utf-8" />',
        "  <title>Design to Code Reference Skeleton</title>",
        "  <style>",
        *styles,
        "  </style>",
        "</head>",
        "<body>",
        *body_lines,
        "</body>",
        "</html>",
        "",
    ])
