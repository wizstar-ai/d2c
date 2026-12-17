"""Infer names from design evidence, leaving ambiguous glyphs for visual review."""
from __future__ import annotations

import re
from pathlib import Path

from .common import SkillError, read_json, slug
from .design_ir import walk


_GENERIC = set((
    "frame group layer rectangle ellipse vector polygon line image photo bitmap icon icons "
    "badge bg background container section instance component path union mask shape node asset "
    "decor cluster row band 图层 画框 编组 矩形 椭圆 图片 图标 矢量 背景 组"
).split())
_NUMBERED_PLACEHOLDER = re.compile(r"(?:^|-)(?:icon|image|frame|badge|vector|ellipse|photo|shape)-\d+$")
_NODE_ID = re.compile(r"(?:^|-)i?\d+-\d+(?:-|$)")


def _label(raw: str) -> str:
    """Discard automatic layer numbers, opaque image keys and Figma variant syntax."""
    raw = re.sub(r"\.(?:png|jpe?g|svg|webp|avif)$", "", raw or "", flags=re.I)
    if "=" in raw or re.search(r"[\ue000-\uf8ff]", raw):
        return ""
    raw = re.sub(r"\b[A-Za-z0-9]{19,}\b", "", raw)
    name = slug(re.sub(r"([a-z0-9])([A-Z])", r"\1-\2", raw))
    if _NUMBERED_PLACEHOLDER.search(name):
        return ""
    name = re.sub(r"(?:-\d+)+$|(?<=[一-鿿])\d+$", "", name)
    parts = (part.rstrip("0123456789") for part in name.split("-"))
    return name if not _NODE_ID.search(name) and any(p and p not in _GENERIC for p in parts) else ""


def _node_label(node: dict) -> str:
    component = node.get("component") or {}
    if (component.get("componentSetName") or "").lower() in ("icon", "icons", "图标"):
        glyph = re.search(r"(?:^|,)\s*(?:icon|glyph|name|property 1|图标)\s*=\s*([^,]+)",
                          component.get("componentName") or "", re.I)
        if glyph and _label(glyph[1]):
            return "icon-" + _label(glyph[1])
    return (_label(component.get("componentSetName")) or _label(component.get("componentName"))
            or _label(node.get("name")))


def needs_review(stem: str, expected: str | None = None) -> bool:
    """Flag legacy names or mismatches, allowing a collision suffix on an existing file."""
    if expected and re.fullmatch(re.escape(expected) + r"(?:-\d+)?", stem):
        return False
    return bool(expected or _NODE_ID.search(stem) or not _label(stem))


def suggest_names(design: dict, listing: dict) -> dict:
    """Annotate graphics before download. Recompute on export for older cached designs."""
    nodes = {node["id"]: node for node in walk(design.get("roots") or []) if node.get("id")}
    parents = {child.get("id"): n for n in nodes.values() for child in n.get("children") or []}
    suggestions = {}
    for item in [*listing["graphics"], *listing.get("bitmapFills", []), *listing.get("decorativeClusters", [])]:
        nid = item.get("clusterId") or item["nodeId"]
        node = nodes.get(nid, item)
        name = _node_label(node)
        if not name:
            # A generic Badge often wraps one named brand vector. Do not pick one of several layers.
            children = {_node_label(c) for c in node.get("children") or []} - {""}
            if len(children) == 1:
                name = children.pop()
                if slug(node.get("name")) == "badge":
                    name = "badge-" + name
        review = not name
        if not name:
            parent = nodes.get(item.get("parentId")) if item.get("clusterId") else parents.get(nid)
            while parent and not _node_label(parent):
                parent = parents.get(parent["id"])
            role = "decoration" if item.get("clusterId") else "icon" if item.get("format") == "svg" else "image"
            if node.get("type") == "LINE":
                role = "divider"
            name = f"{_node_label(parent)}-{role}" if parent else role
        item.update(suggestedName=name, needsNameReview=review)
        suggestions[nid] = item
    return suggestions


def read_names(design_dir: Path, suggestions: dict) -> dict:
    """Accept only reviewed node-to-stem pairs, never arbitrary file paths."""
    path = design_dir / "asset-names.json"
    if not path.exists():
        return {}
    try:
        names = read_json(path)
    except ValueError as exc:
        raise SkillError("INVALID_ASSET_NAMES", "invalid JSON in asset-names.json") from exc
    if not isinstance(names, dict):
        raise SkillError("INVALID_ASSET_NAMES", "asset-names.json must map node IDs to file stems")
    for nid, stem in names.items():
        if (nid not in suggestions or not isinstance(stem, str) or len(stem) > 72 or needs_review(stem)
                or (suggestions[nid]["needsNameReview"] and stem == suggestions[nid]["suggestedName"])
                or not re.fullmatch(r"[a-z0-9一-鿿]+(?:-[a-z0-9一-鿿]+)*", stem)):
            raise SkillError("INVALID_ASSET_NAMES", f"invalid node or asset name for {nid}",
                             "use a graphics.json nodeId or clusterId and a semantic kebab-case name without extension")
    return names
