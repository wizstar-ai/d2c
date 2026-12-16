"""Three-tier SVG & asset deduplication: raw bytes -> ID-normalized identity -> scale-normalized shape.

Figma names internal SVG gradient/clip/mask/filter IDs after the source node (e.g.
``paint0_linear_9332_29913``), so the same icon exported from two frames differs in raw bytes.
Likewise, exporting the same icon at 18px and 22px produces proportional coordinates with the same
geometry and paint. This module collapses all three cases into a single exported file while never
merging icons with different colours or non-uniform scaling (transforms, filters, arcs, units).
"""
from __future__ import annotations

import hashlib
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Callable, Dict, List, NamedTuple, Optional, Tuple

ID_ATTRIBUTE = re.compile(r'\bid="([^"]+)"')
REFERENCE = re.compile(r"#([^\"')\s,;]+)")

# Two exports are the same shape when every normalized length differs by at most this fraction of the
# viewBox width (0.024px on a 24px icon; real 22px vs 18px Figma exports measure ~4.6e-5).
SHAPE_TOLERANCE = 1e-3
NUMBER = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
PATH_UNSUPPORTED = re.compile(r"[^MmLlHhVvCcSsQqTtZz\s,]")
MASK_TYPE = re.compile(r"mask-type:\s*\w+;?")

SHAPE_TAGS = {
    "svg", "g", "path", "rect", "circle", "ellipse", "line", "polyline", "polygon",
    "defs", "linearGradient", "radialGradient", "stop", "clipPath", "mask",
}
SHAPE_LENGTHS = {
    "x", "y", "x1", "y1", "x2", "y2", "cx", "cy", "r", "rx", "ry", "fx", "fy",
    "width", "height", "stroke-width", "stroke-dashoffset",
}
SHAPE_LENGTH_LISTS = {"points", "stroke-dasharray"}
SHAPE_EXACT = {
    "id", "fill", "stroke", "fill-rule", "clip-rule", "fill-opacity", "stroke-opacity", "opacity",
    "stroke-linecap", "stroke-linejoin", "stroke-miterlimit", "stop-color", "stop-opacity", "offset",
    "clip-path", "mask", "preserveAspectRatio", "version",
}


class Shape(NamedTuple):
    """Scale-independent SVG signature + normalized length vector."""

    signature: str
    values: Tuple[float, ...]
    size: Optional[Tuple[float, float]]


def svg_identity(data: bytes) -> str:
    """Return SVG text with internal ``id="..."`` and ``#id`` references renamed to ``i0``, ``i1``, ..."""
    text = data.decode("utf-8", errors="replace")
    names: List[str] = []
    for match in ID_ATTRIBUTE.finditer(text):
        name = match.group(1)
        if name not in names:
            names.append(name)
    if not names:
        return text
    mapping = {name: f"i{idx}" for idx, name in enumerate(names)}

    def _replace_ref(match: re.Match) -> str:
        name = match.group(1)
        return "#" + mapping[name] if name in mapping else match.group(0)

    text = REFERENCE.sub(_replace_ref, text)
    return ID_ATTRIBUTE.sub(lambda m: f'id="{mapping.get(m.group(1), m.group(1))}"', text)


def identity_digest(data: bytes, suffix: str) -> str:
    """SHA-256 of ID-normalized SVG text for ``.svg``, or raw bytes for other formats."""
    ext = suffix if suffix.startswith(".") else f".{suffix}"
    if ext.lower() == ".svg":
        return hashlib.sha256(svg_identity(data).encode("utf-8")).hexdigest()
    return hashlib.sha256(data).hexdigest()


def _numbers(text: str) -> Optional[List[float]]:
    if NUMBER.sub("", text).strip(" ,\t\r\n"):
        return None
    return [float(v) for v in NUMBER.findall(text)]


def _length(text: str) -> Optional[float]:
    val = text.strip()
    nums = _numbers(val[:-2] if val.endswith("px") else val)
    return nums[0] if nums and len(nums) == 1 else None


def _intrinsic_size(root: ET.Element, view_box: Optional[List[float]]) -> Optional[Tuple[float, float]]:
    w, h = _length(root.get("width", "")), _length(root.get("height", ""))
    if w and h:
        return w, h
    return (view_box[2], view_box[3]) if view_box and len(view_box) == 4 else None


def svg_shape(data: bytes) -> Optional[Shape]:
    """Scale-normalized shape of an SVG, or None if scaling is non-uniform/unsupported."""
    try:
        root = ET.fromstring(svg_identity(data).encode("utf-8"))
    except (ET.ParseError, ValueError):
        return None
    if root.tag.split("}")[-1] != "svg":
        return None
    view_box = _numbers(root.get("viewBox", ""))
    if not view_box or len(view_box) != 4 or view_box[0] or view_box[1] or view_box[2] <= 0 or view_box[3] <= 0:
        return None
    unit = view_box[2]
    values: List[float] = [view_box[3] / unit]

    def scaled(nums: List[float]) -> int:
        values.extend(n / unit for n in nums)
        return len(nums)

    def attr_form(tag: str, name: str, value: str, top: bool):
        if top and name in ("width", "height", "viewBox"):
            return ()
        if name == "d" and tag == "path":
            commands = NUMBER.sub("#", value)
            if PATH_UNSUPPORTED.search(commands.replace("#", " ")):
                return None
            scaled([float(n) for n in NUMBER.findall(value)])
            return "".join(re.findall(r"[A-Za-z#]", commands))
        if name in SHAPE_LENGTHS or name in SHAPE_LENGTH_LISTS:
            nums = _numbers(value)
            if nums is None:
                return value.strip() if name == "stroke-dasharray" and value.strip() == "none" else None
            return scaled(nums)
        if name == "style":
            return value.strip() if MASK_TYPE.fullmatch(value.strip()) else None
        if name in ("gradientUnits", "maskUnits", "clipPathUnits"):
            return value if value == "userSpaceOnUse" else None
        return value if name in SHAPE_EXACT else None

    def visit(el: ET.Element, top: bool = False):
        tag = el.tag.split("}")[-1]
        if tag in ("title", "desc", "metadata"):
            return ()
        if tag not in SHAPE_TAGS or (tag == "svg" and not top) or (el.text or "").strip():
            return None
        names = {n.split("}")[-1] for n in el.attrib}
        if tag in ("linearGradient", "radialGradient") and el.get("gradientUnits") != "userSpaceOnUse":
            return None
        if tag == "mask" and names & {"x", "y", "width", "height"} and el.get("maskUnits") != "userSpaceOnUse":
            return None
        attrs = []
        for raw_name in sorted(el.attrib):
            short = raw_name.split("}")[-1]
            form = attr_form(tag, short, el.attrib[raw_name], top)
            if form is None:
                return None
            if form != ():
                attrs.append([short, form])
        children = []
        for child in el:
            form = visit(child)
            if form is None:
                return None
            if form != ():
                children.append(form)
        return [tag, attrs, children]

    structure = visit(root, top=True)
    if structure is None:
        return None
    sig = hashlib.sha256(json.dumps(structure, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    return Shape(sig, tuple(values), _intrinsic_size(root, view_box))


def same_shape(first: Shape, second: Shape) -> bool:
    """Whether two normalized SVG shapes represent the same drawing (possibly at different sizes)."""
    return (
        first.signature == second.signature
        and len(first.values) == len(second.values)
        and all(abs(a - b) <= SHAPE_TOLERANCE for a, b in zip(first.values, second.values))
    )


class AssetDedupIndex:
    """Three-tier deduplication index: raw bytes -> SVG identitySha256 -> SVG normalized shape."""

    def __init__(self) -> None:
        self.by_bytes: Dict[str, Path] = {}
        self.by_identity: Dict[str, Path] = {}
        self.by_shape: Dict[str, List[Tuple[Shape, Path]]] = {}

    def register_existing(self, path: Path, data: bytes) -> None:
        """Index an already-saved file on disk so new exports reuse it."""
        ext = path.suffix.lower()
        raw_sha = hashlib.sha256(data).hexdigest()
        self.by_bytes.setdefault(raw_sha, path)
        if ext == ".svg":
            id_sha = identity_digest(data, ext)
            self.by_identity.setdefault(id_sha, path)
            shape = svg_shape(data)
            if shape is not None:
                bucket = self.by_shape.setdefault(shape.signature, [])
                if not any(same_shape(existing, shape) for existing, _ in bucket):
                    bucket.append((shape, path))

    def seed_dir(self, directory: Path) -> List[Path]:
        """Scan an existing asset directory and index every file."""
        seeded: List[Path] = []
        if not directory.is_dir():
            return seeded
        for existing in sorted(directory.iterdir()):
            if existing.is_file():
                try:
                    self.register_existing(existing, existing.read_bytes())
                    seeded.append(existing)
                except OSError:
                    pass
        return seeded

    def match(self, data: bytes, ext: str) -> Tuple[Optional[Path], str, Optional[str], Optional[str]]:
        """Look up existing file matching bytes, SVG identity, or SVG shape.

        Returns ``(matched_path, raw_sha256, identity_sha256_for_svg_or_None, dedup_tier)``.
        """
        norm_ext = ext.lower() if ext.startswith(".") else f".{ext.lower()}"
        raw_sha = hashlib.sha256(data).hexdigest()
        id_sha = identity_digest(data, norm_ext) if norm_ext == ".svg" else None
        if raw_sha in self.by_bytes:
            return self.by_bytes[raw_sha], raw_sha, id_sha, "bytes"
        if id_sha and id_sha in self.by_identity:
            return self.by_identity[id_sha], raw_sha, id_sha, "identity"
        if norm_ext == ".svg":
            shape = svg_shape(data)
            if shape is not None:
                for existing_shape, existing_path in self.by_shape.get(shape.signature, ()):
                    if same_shape(existing_shape, shape):
                        return existing_path, raw_sha, id_sha, "shape"
        return None, raw_sha, id_sha, None

    def commit(self, data: bytes, ext: str, target_factory: Callable[[], Path]) -> Tuple[Path, str, Optional[str], Optional[str]]:
        """Match against indexed assets or create & index a new file via ``target_factory``."""
        matched, raw_sha, id_sha, tier = self.match(data, ext)
        if matched is not None:
            return matched, raw_sha, id_sha, tier
        target = target_factory()
        self.register_existing(target, data)
        return target, raw_sha, id_sha, None
