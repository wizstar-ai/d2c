"""Pixel measurements: whole-image fidelity, per-block ranking, per-graphic comparison and a visible heatmap."""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

from PIL import Image, ImageChops, ImageDraw, ImageStat

# The numbers below are the quality bar of this skill. They are fixed on purpose: a conclusion that
# could be loosened by a flag would mean nothing.
PIXEL_THRESHOLD = 8               # a channel difference above this marks a pixel as changed
FIDELITY_MINIMUM = 0.90           # 1 - RMS difference over RGBA channels
CHANGED_PIXEL_RATIO_MAXIMUM = 0.10
SIZE_TOLERANCE_PX = 2             # CSS pixels the root may differ from the design before it counts as wrong
GRAPHIC_INK_CHANGED_MAXIMUM = 0.30  # per-graphic check on drawn pixels; reported, never decides the conclusion

_MASK = (128, 128, 128, 255)


def exclusion_mask(size: Tuple[int, int], boxes: List[Tuple[int, int, int, int]]) -> Tuple[Image.Image, float]:
    """Build an L-mode keep mask (255 = measured, 0 = excluded dynamic node) and return (keep_mask, masked_area_ratio)."""
    w, h = size
    keep = Image.new("L", (w, h), 255)
    draw = ImageDraw.Draw(keep)
    for bx, by, bw, bh in boxes:
        left, top = max(0, int(bx)), max(0, int(by))
        right, bottom = min(w, int(bx + bw)), min(h, int(by + bh))
        if right > left and bottom > top:
            draw.rectangle([left, top, right - 1, bottom - 1], fill=0)
    total = w * h or 1
    unmasked_px = int(ImageStat.Stat(keep).sum[0]) // 255
    coverage = round(max(0.0, 1.0 - unmasked_px / total), 4)
    return keep, coverage


def metrics(reference: Image.Image, target: Image.Image, threshold: int = PIXEL_THRESHOLD,
            keep_mask: Optional[Image.Image] = None) -> Dict[str, float]:
    """Deterministic pixel difference of two equally sized RGBA images.

    When keep_mask (mode 'L', 255 = keep, 0 = excluded) is provided, RMS, mean diff and changedPixelRatio
    are computed strictly over the unmasked pixels so masked dynamic regions never dilute errors elsewhere.
    """
    diff = ImageChops.difference(reference, target)
    if keep_mask is not None:
        unmasked_px = int(ImageStat.Stat(keep_mask).sum[0]) // 255
        if unmasked_px <= 0:
            return {"fidelity": 1.0, "changedPixelRatio": 0.0, "meanAbsoluteDiff": 0.0}
        stat = ImageStat.Stat(diff, keep_mask)
        rms = sum(stat.rms) / 4 / 255
        r, g, b = diff.split()[:3]
        mx = ImageChops.lighter(ImageChops.lighter(r, g), b)
        ch_bin = mx.point(lambda v: 1 if v > threshold else 0)
        changed = int(ImageStat.Stat(ch_bin, keep_mask).sum[0])
        return {
            "fidelity": round(max(0.0, 1 - rms), 4),
            "changedPixelRatio": round(changed / unmasked_px, 4),
            "meanAbsoluteDiff": round(sum(stat.mean) / 4 / 255, 4),
        }
    stat = ImageStat.Stat(diff)
    rms = sum(stat.rms) / 4 / 255
    pixels_total = reference.width * reference.height or 1
    changed = sum(1 for pixel in diff.getdata() if max(pixel[:3]) > threshold)
    return {
        "fidelity": round(max(0.0, 1 - rms), 4),
        "changedPixelRatio": round(changed / pixels_total, 4),
        "meanAbsoluteDiff": round(sum(stat.mean) / 4 / 255, 4),
    }


def spatial_grid_3x3(reference: Image.Image, target: Image.Image, threshold: int = PIXEL_THRESHOLD,
                     keep_mask: Optional[Image.Image] = None) -> List[List[float]]:
    """3x3 (top/mid/bot x left/center/right) changed-pixel ratios so non-visual models see where diff clusters."""
    w, h = reference.size
    if w < 3 or h < 3:
        val = round(metrics(reference, target, threshold, keep_mask=keep_mask)["changedPixelRatio"], 3)
        return [[val] * 3 for _ in range(3)]
    xs = [0, w // 3, (2 * w) // 3, w]
    ys = [0, h // 3, (2 * h) // 3, h]
    grid: List[List[float]] = []
    for r in range(3):
        row: List[float] = []
        for c in range(3):
            box = (xs[c], ys[r], xs[c + 1], ys[r + 1])
            cell_ref = reference.crop(box)
            cell_tgt = target.crop(box)
            cell_keep = keep_mask.crop(box) if keep_mask is not None else None
            row.append(round(metrics(cell_ref, cell_tgt, threshold, keep_mask=cell_keep)["changedPixelRatio"], 3))
        grid.append(row)
    return grid


def parse_css_color(value: Optional[str]) -> Optional[Tuple[int, int, int, int]]:
    """Parse ``#rgb``, ``#rrggbb``, ``#rrggbbaa``, or ``rgb(...)`` / ``rgba(...)`` into (r, g, b, a)."""
    raw = (value or "").strip()
    if not raw:
        return None
    hex_match = re.fullmatch(r"#([0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})", raw)
    if hex_match:
        h = hex_match.group(1)
        if len(h) == 3:
            r, g, b = (int(ch * 2, 16) for ch in h)
            return r, g, b, 255
        if len(h) == 6:
            return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), 255
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), int(h[6:8], 16)
    match = re.match(r"rgba?\(([^)]+)\)", raw)
    if not match:
        return None
    parts = [float(p) for p in re.split(r"[\s,/]+", match.group(1).strip()) if p]
    if len(parts) < 3:
        return None
    alpha = parts[3] if len(parts) > 3 else 1.0
    return int(parts[0]), int(parts[1]), int(parts[2]), int(round(alpha * 255))


def format_hex(rgba: Tuple[int, int, int, int]) -> str:
    """Format an RGBA tuple as lowercase ``#rrggbb``."""
    return f"#{rgba[0]:02x}{rgba[1]:02x}{rgba[2]:02x}"


def has_transparency(image: Image.Image) -> bool:
    """Return True when the image contains any pixel with alpha < 255."""
    rgba = image if image.mode == "RGBA" else image.convert("RGBA")
    low, _high = rgba.getchannel("A").getextrema()
    return low < 255


def resolve_reference_background(
    explicit_bg: Optional[str],
    backdrop_bg: Optional[str],
    node_bg: Optional[str],
    ref_has_alpha: bool,
) -> Tuple[Tuple[int, int, int, int], str, Optional[str]]:
    """Choose the opaque RGB backdrop used to composite transparent Figma reference exports.

    Priority:
      1. Explicit ``--ref-bg`` (raises ValueError if malformed).
      2. Observed parent/ancestor composite colour (``backdropBackground`` — what actually shows
         behind rounded corners, overhanging decorations, and transparent child icons).
      3. Observed root node colour (``background``).
      4. Default white ``#ffffff`` (emits a non-blocking ``QA_REFERENCE_TRANSPARENT`` warning when
         the reference image actually has transparent pixels).

    Returns ``(rgba, source_label, optional_warning)``.
    """
    if explicit_bg is not None and str(explicit_bg).strip():
        parsed = parse_css_color(str(explicit_bg))
        if not parsed:
            raise ValueError(f"invalid reference background colour: {explicit_bg!r} (expected #rrggbb or rgb(...))")
        return (parsed[0], parsed[1], parsed[2], 255), "explicit", None
    for label, candidate in (("backdrop", backdrop_bg), ("node", node_bg)):
        parsed = parse_css_color(candidate)
        if parsed and parsed[3] > 0:
            return (parsed[0], parsed[1], parsed[2], 255), label, None
    warning = None
    if ref_has_alpha:
        warning = (
            "QA_REFERENCE_TRANSPARENT: reference.png contains transparent pixels and no opaque host backdrop "
            "was detected (defaulted to #ffffff). On dark themes, pass --ref-bg \"#rrggbb\" to avoid false diff."
        )
    return (255, 255, 255, 255), "default", warning


def flatten(image: Image.Image, background: Tuple[int, int, int, int]) -> Image.Image:
    """Composite onto an opaque page colour so transparent pixels compare like the browser paints them."""
    base = Image.new("RGBA", image.size, background[:3] + (255,))
    return Image.alpha_composite(base, image.convert("RGBA"))


def align(reference: Image.Image, target: Image.Image, background) -> Tuple[Image.Image, Image.Image, bool]:
    """Pad both images to the same canvas (top-left anchored); never rescale."""
    if reference.size == target.size:
        return reference, target, False
    width, height = max(reference.width, target.width), max(reference.height, target.height)
    fill = background[:3] + (255,)
    padded = []
    for image in (reference, target):
        canvas = Image.new("RGBA", (width, height), fill)
        canvas.paste(image, (0, 0))
        padded.append(canvas)
    return padded[0], padded[1], True


def is_blank(image: Image.Image) -> bool:
    """A screenshot with a single colour means nothing rendered."""
    extrema = image.convert("RGB").getextrema()
    return all(low == high for low, high in extrema)


def mask(image: Image.Image, boxes: List[Tuple[int, int, int, int]]) -> Image.Image:
    out = image.copy()
    draw = ImageDraw.Draw(out)
    for x, y, w, h in boxes:
        draw.rectangle([x, y, x + w, y + h], fill=_MASK)
    return out


def heatmap(reference: Image.Image, target: Image.Image, threshold: int = PIXEL_THRESHOLD,
            keep_mask: Optional[Image.Image] = None) -> Image.Image:
    """The actual render, dimmed, with changed pixels painted red: readable at a glance."""
    diff = ImageChops.difference(reference, target).convert("RGB")
    changed = diff.point(lambda v: 255 if v > threshold else 0).convert("L")
    changed = changed.point(lambda v: 255 if v else 0)
    if keep_mask is not None:
        changed = ImageChops.darker(changed, keep_mask)
    base = Image.blend(target.convert("RGB"), Image.new("RGB", target.size, (255, 255, 255)), 0.6)
    red = Image.new("RGB", target.size, (230, 30, 30))
    return Image.composite(red, base, changed)


def crop_box(box, scale: float, size: Tuple[int, int]) -> Optional[Tuple[int, int, int, int]]:
    """Design box (root-relative CSS px) to an integer pixel box clipped to the image."""
    x, y, w, h = (v * scale for v in box)
    left, top = max(0, int(round(x))), max(0, int(round(y)))
    right, bottom = min(size[0], int(round(x + w))), min(size[1], int(round(y + h)))
    if right - left < 2 or bottom - top < 2:
        return None
    return left, top, right, bottom


def regions(reference, target, blocks: List[dict], scale: float,
            keep_mask: Optional[Image.Image] = None) -> List[dict]:
    """Per-block metrics, worst first, so repairs start where the difference is largest."""
    result = []
    for block in blocks:
        box = crop_box(block["box"], scale, reference.size)
        if not box:
            continue
        block_keep = None
        if keep_mask is not None:
            block_keep = keep_mask.crop(box)
            if int(ImageStat.Stat(block_keep).sum[0]) // 255 == 0:
                continue
        values = metrics(reference.crop(box), target.crop(box), keep_mask=block_keep)
        result.append({"nodeId": block["nodeId"], "name": block.get("name"), "box": block["box"], **values})
    result.sort(key=lambda r: (-r["changedPixelRatio"], r["fidelity"]))
    return result


def ink_change(reference: Image.Image, target: Image.Image, background, threshold: int = PIXEL_THRESHOLD,
               max_shift: int = 2, aa_tolerance: int = 24) -> float:
    """Share of drawn pixels (non-background in either image) that changed, allowing <=1 CSS px (2px @2x) rounding shift.

    A 16px icon covers a fraction of its box, so box-level ratios hide a missing or redrawn glyph; counting only
    the pixels that carry ink does not. Half-pixel Figma coordinates (e.g. 81.5px) round by 1 physical pixel in
    browsers, and curve antialiasing differs slightly across rasterizers, so we test integer shifts in [-max_shift,
    max_shift] while treating out-of-window pixels as background so edge ink cannot escape.
    """
    bg = background[:3]
    w, h = reference.size
    rp, gp = reference.load(), target.load()
    best = 1.0
    shifts = [(0, 0)] + [(dx, dy) for dy in range(-max_shift, max_shift + 1)
                         for dx in range(-max_shift, max_shift + 1) if (dx, dy) != (0, 0)]
    for dx, dy in shifts:
        ink = changed = 0
        y0, y1 = min(0, -dy), max(h, h - dy)
        x0, x1 = min(0, -dx), max(w, w - dx)
        for y in range(y0, y1):
            in_a_y = 0 <= y < h
            by = y + dy
            in_b_y = 0 <= by < h
            for x in range(x0, x1):
                a = rp[x, y] if (in_a_y and 0 <= x < w) else bg
                bx = x + dx
                b = gp[bx, by] if (in_b_y and 0 <= bx < w) else bg
                da = max(abs(a[0] - bg[0]), abs(a[1] - bg[1]), abs(a[2] - bg[2]))
                db = max(abs(b[0] - bg[0]), abs(b[1] - bg[1]), abs(b[2] - bg[2]))
                if da <= threshold and db <= threshold:
                    continue
                ink += 1
                if max(abs(a[0] - b[0]), abs(a[1] - b[1]), abs(a[2] - b[2])) > aa_tolerance:
                    changed += 1
        if ink == 0:
            return 0.0
        ratio = changed / ink
        if ratio < best:
            best = ratio
            if best == 0.0:
                return 0.0
    return round(best, 4)


def graphics(reference, target, items: List[dict], scale: float, background=(255, 255, 255, 255)) -> List[dict]:
    """Compare each exported graphic's area; a missing or redrawn icon shows up here."""
    result = []
    for item in items:
        box = crop_box(item["box"], scale, reference.size)
        if not box:
            continue
        ref, got = reference.crop(box), target.crop(box)
        values = metrics(ref, got)
        values["inkChangedRatio"] = ink_change(ref, got, background)
        # A missing mark can leave only the card's solid surface. Counting that
        # surface as ink against the page backdrop would dilute the missing pixels.
        if values["changedPixelRatio"] and is_blank(got):
            local = got.getpixel((0, 0))
            if local[:3] != background[:3]:
                values["inkChangedRatio"] = max(values["inkChangedRatio"], ink_change(ref, got, local))
        status = "ok" if values["inkChangedRatio"] <= GRAPHIC_INK_CHANGED_MAXIMUM else "differs"
        result.append({"nodeId": item["nodeId"], "name": item.get("name"), "status": status, **values})
    return result


def compose_comparison(reference: Image.Image, target: Image.Image, diff_img: Image.Image,
                       max_panel_width: int = 880) -> Image.Image:
    """Compose a side-by-side triptych [REFERENCE | ACTUAL | DIFF] so multimodal models inspect 1 image."""
    from PIL import ImageDraw, ImageFont

    ref_rgba = reference.convert("RGBA")
    act_rgba = target.convert("RGBA")
    dif_rgba = diff_img.convert("RGBA")
    w, h = ref_rgba.size
    if w > max_panel_width and w > 0:
        ratio = max_panel_width / float(w)
        nw, nh = max(1, int(round(w * ratio))), max(1, int(round(h * ratio)))
        resample = getattr(Image, "Resampling", Image).LANCZOS
        ref_rgba = ref_rgba.resize((nw, nh), resample)
        act_rgba = act_rgba.resize((nw, nh), resample)
        dif_rgba = dif_rgba.resize((nw, nh), resample)
    else:
        nw, nh = w, h

    pad, gap, header_h = 16, 16, 28
    canvas_w = pad * 2 + nw * 3 + gap * 2
    canvas_h = pad * 2 + header_h + nh
    canvas = Image.new("RGBA", (canvas_w, canvas_h), (28, 30, 36, 255))
    draw = ImageDraw.Draw(canvas)
    try:
        font = ImageFont.load_default()
    except Exception:
        font = None

    panels = [
        ("1. REFERENCE (Figma)", (59, 130, 246, 255), ref_rgba),
        ("2. ACTUAL (Browser)", (16, 185, 129, 255), act_rgba),
        ("3. DIFF (Red = Changed)", (239, 68, 68, 255), dif_rgba),
    ]
    for idx, (title, accent, img) in enumerate(panels):
        x0 = pad + idx * (nw + gap)
        y0 = pad + header_h
        draw.rectangle([x0, pad, x0 + min(nw, 14), pad + 14], fill=accent)
        draw.text((x0 + 20, pad + 2), title, fill=(235, 238, 245, 255), font=font)
        canvas.paste(img, (x0, y0))
        draw.rectangle([x0 - 1, y0 - 1, x0 + nw, y0 + nh], outline=(72, 76, 86, 255), width=1)
    return canvas
