"""Visual diff row-band diagnosis and multi-round convergence guard for measure.py.

Two battle-tested repair diagnostics kept out of measure.py / pixels.py so no single module bloats:
  1. ``row_band_diagnosis``: runs on the text-masked diff image to cluster changed pixels into
     contiguous horizontal bands, distinguishing whole-block vertical shifts (caused by an earlier
     element's height/line-height/margin) from isolated colour/state glitches.
  2. ``evaluate_convergence``: inspects prior ``report.json`` runs for the same target node to
     detect improvement, regression, stall, or 3-round unresolved loops and list persistent issues.
"""
from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional, Tuple

from PIL import Image, ImageChops

from lib.common import read_json
from lib.pixels import PIXEL_THRESHOLD

# A row is considered "active" when at least this fraction of its unmasked pixels differ.
ROW_ACTIVE_RATIO = 0.02
# Merge adjacent active bands separated by at most this many CSS pixels (e.g. small inter-item gaps).
BAND_MERGE_GAP_CSS = 8
# Minimum vertical span (in CSS px) to report a band.
MIN_BAND_HEIGHT_CSS = 4

# Convergence thresholds
IMPROVE_CHANGED_EPS = 0.005
IMPROVE_FIDELITY_EPS = 0.002
REGRESS_CHANGED_EPS = 0.010
REGRESS_FIDELITY_EPS = 0.005
MAX_REPAIR_ROUNDS = 3


def row_band_diagnosis(
    reference: Image.Image,
    target: Image.Image,
    scale: float = 2.0,
    threshold: int = PIXEL_THRESHOLD,
    keep_mask: Optional[Image.Image] = None,
    top_n: int = 3,
) -> Dict[str, object]:
    """Locate contiguous horizontal diff bands on (typically text-masked) RGBA images.

    Returns a compact dict with ``pattern`` (``none`` | ``block-shift-likely`` | ``localized-bands``
    | ``widespread``), ``totalChangedPixels``, ``bands`` (top-N worst bands sorted by share of total
    changed pixels), and an optional one-line ``hint``.
    """
    w, h = reference.size
    if w <= 0 or h <= 0:
        return {"pattern": "none", "totalChangedPixels": 0, "bands": [], "hint": None}

    diff = ImageChops.difference(reference.convert("RGBA"), target.convert("RGBA"))
    r, g, b = diff.split()[:3]
    mx = ImageChops.lighter(ImageChops.lighter(r, g), b)
    changed_img = mx.point(lambda v: 1 if v > threshold else 0, mode="L")
    if keep_mask is not None:
        keep_bin = keep_mask.point(lambda v: 1 if v > 0 else 0, mode="L")
        changed_img = ImageChops.multiply(changed_img, keep_bin)
        keep_bytes = keep_bin.tobytes()
    else:
        keep_bytes = None

    ch_bytes = changed_img.tobytes()
    row_changed: List[int] = []
    row_valid: List[int] = []
    total_changed = 0
    for y in range(h):
        start = y * w
        end = start + w
        cnt = ch_bytes[start:end].count(1)
        valid = keep_bytes[start:end].count(1) if keep_bytes is not None else w
        row_changed.append(cnt)
        row_valid.append(valid)
        total_changed += cnt

    if total_changed == 0:
        return {"pattern": "none", "totalChangedPixels": 0, "bands": [], "hint": None}

    active_rows = [
        y for y in range(h)
        if row_valid[y] > 0 and (row_changed[y] / row_valid[y]) >= ROW_ACTIVE_RATIO
    ]
    if not active_rows:
        return {"pattern": "none", "totalChangedPixels": total_changed, "bands": [], "hint": None}

    dpr = max(0.5, float(scale or 1.0))
    merge_gap_px = max(1, int(round(BAND_MERGE_GAP_CSS * dpr)))
    min_h_px = max(1, int(round(MIN_BAND_HEIGHT_CSS * dpr)))

    raw_spans: List[Tuple[int, int]] = []
    span_start = active_rows[0]
    span_end = active_rows[0]
    for y in active_rows[1:]:
        if y - span_end <= merge_gap_px:
            span_end = y
        else:
            raw_spans.append((span_start, span_end))
            span_start = span_end = y
    raw_spans.append((span_start, span_end))

    bands: List[Dict[str, object]] = []
    for y0, y1 in raw_spans:
        span_h = y1 - y0 + 1
        if span_h < min_h_px:
            continue
        b_changed = sum(row_changed[y0:y1 + 1])
        b_valid = sum(row_valid[y0:y1 + 1]) or 1
        share = b_changed / total_changed
        bands.append({
            "yStartCss": int(round(y0 / dpr)),
            "yEndCss": int(round((y1 + 1) / dpr)),
            "heightRatio": round(span_h / h, 3),
            "changedRatio": round(b_changed / b_valid, 3),
            "shareOfDiff": round(share, 3),
        })

    bands.sort(key=lambda item: (-float(item["shareOfDiff"]), -float(item["changedRatio"])))
    top_bands = bands[:top_n]
    if not top_bands:
        return {"pattern": "none", "totalChangedPixels": total_changed, "bands": [], "hint": None}

    largest = top_bands[0]
    covered_height = sum(float(b["heightRatio"]) for b in bands)
    if float(largest["heightRatio"]) >= 0.70 and float(largest["changedRatio"]) >= 0.25:
        pattern = "widespread"
        hint = (
            f"non-text diff spans {largest['heightRatio']:.0%} of height "
            f"(y={largest['yStartCss']}..{largest['yEndCss']}px) — check root background, grid columns, or global offset."
        )
    elif float(largest["heightRatio"]) >= 0.22 and float(largest["shareOfDiff"]) >= 0.45:
        pattern = "block-shift-likely"
        hint = (
            f"non-text diff clusters in a contiguous block at y={largest['yStartCss']}..{largest['yEndCss']}px "
            f"({largest['shareOfDiff']:.0%} of diff) — likely a vertical shift; inspect elements just above "
            f"y={largest['yStartCss']}px for height, line-height, margin, or border-box sizing."
        )
    elif covered_height >= 0.65:
        pattern = "widespread"
        hint = "non-text diff is spread across multiple tall bands — verify container widths and spacing rhythm first."
    else:
        pattern = "localized-bands"
        summary = ", ".join(f"y={b['yStartCss']}..{b['yEndCss']}px ({b['shareOfDiff']:.0%})" for b in top_bands[:2])
        hint = f"localized non-text diff at {summary} — inspect colour, border, radius, or overlay in those bands."

    return {
        "pattern": pattern,
        "totalChangedPixels": total_changed,
        "bands": top_bands,
        "hint": hint,
    }


def load_run_history(measure_dir: Path, current: Path, target_node_id: Optional[str] = None) -> List[dict]:
    """Load all prior report.json documents for the same targetNodeId in chronological order."""
    if not measure_dir.is_dir():
        return []
    runs = sorted(p for p in measure_dir.glob("*/report.json") if p.parent != current)
    history: List[dict] = []
    for path in runs:
        try:
            doc = read_json(path)
        except Exception:
            continue
        prev_target = (doc.get("measurement") or {}).get("targetNodeId")
        if target_node_id is None or prev_target in (None, target_node_id):
            history.append(doc)
    return history


def _prop_keys(report_or_props: dict) -> set:
    props = report_or_props.get("properties") if "properties" in report_or_props else report_or_props
    diffs = (props or {}).get("differences") or []
    return {(d.get("nodeId"), d.get("property")) for d in diffs if d.get("nodeId") and d.get("property")}


def evaluate_convergence(
    history: List[dict],
    current_visual: dict,
    current_props: dict,
    current_conclusion: str,
    max_rounds: int = MAX_REPAIR_ROUNDS,
) -> Dict[str, object]:
    """Compare current measurement against prior runs for the same target to guard against loops/regressions."""
    round_num = len(history) + 1
    if not history:
        return {
            "round": 1,
            "status": "FIRST_RUN",
            "stalledProperties": [],
            "recommendation": None,
        }

    prev = history[-1]
    prev_vis = prev.get("visual") or {}
    d_changed = round(float(current_visual.get("changedPixelRatio", 0)) - float(prev_vis.get("changedPixelRatio", 0)), 4)
    d_fidelity = round(float(current_visual.get("fidelity", 0)) - float(prev_vis.get("fidelity", 0)), 4)

    cur_keys = _prop_keys(current_props)
    prev_keys = _prop_keys(prev)
    d_props = len(cur_keys) - len(prev_keys)

    # Properties that stayed broken across the last 2+ runs (including current)
    persistent = sorted(
        f"{nid} {prop}" for (nid, prop) in (cur_keys & prev_keys)
    )
    # Properties that stayed broken across 3+ consecutive runs
    if len(history) >= 2:
        prev2_keys = _prop_keys(history[-2])
        three_round_stuck = sorted(f"{nid} {prop}" for (nid, prop) in (cur_keys & prev_keys & prev2_keys))
    else:
        three_round_stuck = []

    improved = (
        d_changed <= -IMPROVE_CHANGED_EPS
        or d_fidelity >= IMPROVE_FIDELITY_EPS
        or d_props < 0
    )
    regressed = (
        d_changed >= REGRESS_CHANGED_EPS
        or d_fidelity <= -REGRESS_FIDELITY_EPS
    )

    if current_conclusion == "RESTORED":
        status = "CONVERGED"
        rec = None
    elif regressed and not improved:
        status = "REGRESSED"
        rec = (
            f"round {round_num} regressed vs round {round_num - 1} "
            f"(changed {d_changed:+.3f}, fidelity {d_fidelity:+.3f}): revert the last edit before trying a new fix."
        )
    elif round_num >= max_rounds and not improved:
        status = "UNRESOLVED"
        rec = (
            f"round {round_num}/{max_rounds} did not converge (changed {d_changed:+.3f}, fidelity {d_fidelity:+.3f}): "
            "stop tuning and report remaining gaps & root causes honestly."
        )
    elif three_round_stuck and not improved:
        status = "UNRESOLVED"
        sample = ", ".join(three_round_stuck[:4])
        rec = (
            f"{len(three_round_stuck)} property diff(s) persisted for 3 consecutive rounds ({sample}): "
            "mark UNRESOLVED and stop looping."
        )
    elif not improved:
        status = "STALLED"
        sample = ", ".join(persistent[:4]) if persistent else "visual metrics unchanged"
        rec = (
            f"round {round_num} made no measurable progress ({sample}): change approach instead of tweaking the same CSS."
        )
    else:
        status = "IMPROVING"
        rec = None

    return {
        "round": round_num,
        "status": status,
        "deltaChanged": d_changed,
        "deltaFidelity": d_fidelity,
        "deltaPropertyDiffs": d_props,
        "stalledProperties": (three_round_stuck or persistent)[:8],
        "recommendation": rec,
    }
