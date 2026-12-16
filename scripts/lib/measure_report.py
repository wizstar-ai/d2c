"""Human-readable reporting, repair prescriptions, and visual-focus guidance for measure.py."""
from __future__ import annotations

from lib import pixels


def build_prescriptions(visual: dict, size_delta: dict, props: dict) -> list[str]:
    """Actionable repair guidance for text-only / weak models that cannot inspect diff.png visually."""
    tips: list[str] = []
    if visual.get("changedPixelRatio", 0) >= 0.40:
        tips.append(
            "changed pixels >= 40%: layout proportions, column widths, or 2D grid columns likely diverge "
            "(dark backgrounds can keep fidelity ~0.85 even when layout is broken). Compare container widths "
            "and grid-template-columns against skeleton.html before tuning font sizes."
        )
    if abs(size_delta["width"]) > pixels.SIZE_TOLERANCE_PX or abs(size_delta["height"]) > pixels.SIZE_TOLERANCE_PX:
        tips.append(
            f"root size differs by {size_delta['width']:+g} x {size_delta['height']:+g} px: check root dimensions, "
            "grid wrapping, or remove un-triggered sections stacked outside the target Figma frame."
        )
    design_total = props.get("designItems") or 0
    matched = props.get("matched") or 0
    if props.get("unmatchedMajor") or (design_total >= 6 and matched / max(1, design_total) < 0.70):
        tips.append(
            "major containers or >=30% of design items are unpaired: copy missing data-figma-node attributes "
            "from skeleton.html onto major panels and cards so width/position errors are measured."
        )
    if props.get("unmatchedImages"):
        sample = ", ".join(f"{u['name']} ({u['nodeId']})" for u in props["unmatchedImages"][:4])
        tips.append(
            f"{len(props['unmatchedImages'])} image/decoration layer(s) missing or unlocated in DOM ({sample}): "
            "render every decorative overlay (e.g. snow caps, badges, header illustrations) from asset_manifest.txt."
        )
    if props.get("missingTexts"):
        grouped_txt: dict[str, list[str]] = {}
        for t in props["missingTexts"]:
            grouped_txt.setdefault(t["characters"], []).append(t["nodeId"])
        sample_txt = ", ".join(
            f'"{ch[:32]}" ({ids[0]}{f" +{len(ids)-1}" if len(ids) > 1 else ""})'
            for ch, ids in list(grouped_txt.items())[:4]
        )
        tips.append(
            f"{len(props['missingTexts'])} design text node(s) missing from rendered DOM ({sample_txt}): "
            "restore omitted headlines/labels verbatim from skeleton.html."
        )
    if any(d.get("property") == "overflow" for d in (props.get("differences") or [])):
        tips.append(
            "container with overhanging decorations has `overflow: hidden`: remove `overflow: hidden` on "
            "clipsContent=false containers so protruding elements (e.g. top:-10px mascots or snow caps) are not sliced off."
        )
    dead_ctrls = props.get("deadControls") or []
    if dead_ctrls:
        dead_inputs = [d for d in dead_ctrls if d.get("role") == "input"]
        dead_clicks = [d for d in dead_ctrls if d.get("role") != "input"]
        if dead_inputs:
            names = ", ".join(f"{d['name']} ({d['nodeId']})" for d in dead_inputs[:3])
            tips.append(
                f"dead static input box ({names}): replace static placeholder text with a real controlled "
                "<input> / <textarea placeholder=\"...\"> (or UI library Input) bound to useState / v-model."
            )
        if dead_clicks:
            names = ", ".join(f"{d['name']} ({d['nodeId']})" for d in dead_clicks[:4])
            tips.append(
                f"dead static <div>/<span> controls ({names}): deliver an interactive PageView per "
                "references/interaction-and-state.md — use <button type=\"button\"> / <a> / UI library components "
                "with cursor:pointer, internal useState/ref state (tab/selection/dropdown), and typed callback props."
            )
    shifts: dict[tuple[str, int], int] = {}
    for d in props.get("differences") or []:
        if d.get("property") in ("x", "y") and abs(d.get("offset", 0)) >= 4:
            key = (d["property"], round(d["offset"]))
            shifts[key] = shifts.get(key, 0) + 1
    if any(count >= 3 for count in shifts.values()):
        tips.append(
            "3+ elements share the same x/y shift: fix the preceding sibling or parent container's "
            "width/height/padding/gap instead of adding negative margins to shifted children."
        )
    return tips


def build_visual_focus(visual: dict, blocks: list, graphic_checks: list, props: dict) -> list[str]:
    """Structured checklist pointing multimodal models at exact regions in compare.png (no blocking review gate)."""
    focus: list[str] = []
    for b in (blocks or [])[:3]:
        if b.get("changedPixelRatio", 0) >= 0.04 and len(focus) < 3:
            focus.append(
                f"Block '{b.get('name')}' ({b.get('nodeId')}): {b['changedPixelRatio']:.0%} pixels changed — "
                "compare Reference (left) vs Actual (middle) in compare.png for layout, background/gradient, or overlay mismatch."
            )
    for g in (graphic_checks or []):
        if g.get("status") != "ok" and len(focus) < 4:
            focus.append(
                f"Graphic '{g.get('name')}' ({g.get('nodeId')}): {g.get('inkChangedRatio', 0):.0%} ink changed — "
                "check icon/illustration shape, colour, orientation, or missing export."
            )
    if props.get("unmatchedImages") and len(focus) < 4:
        names = ", ".join(f"{u['name']} ({u['nodeId']})" for u in props["unmatchedImages"][:3])
        focus.append(f"Missing image/decorative layer(s) ({names}) — inspect Reference (left) for omitted bitmaps or overlays.")
    if not focus and visual.get("changedPixelRatio", 0) > 0.01:
        focus.append(
            "Subtle pixel delta: inspect Diff (right panel red highlights in compare.png) for border-radius, "
            "shadow, gradient stops, or font fallback spacing."
        )
    return focus


def render(report: dict) -> str:
    """Format a compact plain-text summary of a measure/v1 report."""
    v = report["visual"]
    lines = [
        f"conclusion: {report['conclusion']}    fidelity {v['fidelity']:.3f} (>= {report['thresholds']['fidelityMinimum']})"
        f"    changed pixels {v['changedPixelRatio']:.3f} (<= {report['thresholds']['changedPixelRatioMaximum']})"
    ]
    lines += [f"  - {r}" for r in report["reasons"]]
    wt = v.get("withoutText") or v.get("textMasked")
    if wt and isinstance(wt, dict) and wt.get("fidelity") is not None:
        lines.append(
            f"  visual (text masked): fidelity {wt['fidelity']:.3f} / changed pixels {wt['changedPixelRatio']:.3f}"
        )
    if v.get("maskedNodes") and v.get("unmasked"):
        u = v["unmasked"]
        lines.append(
            f"  masked dynamic nodes: {', '.join(v['maskedNodes'])} ({v.get('maskCoverage', 0):.1%} area; "
            f"raw unmasked fidelity {u['fidelity']:.3f}, changed {u['changedPixelRatio']:.3f})"
        )
    warn_prefixes = (
        "ASSET_UNUSED:", "INTERACTION WARNING:", "HOST_WIDTH_MISMATCH:",
        "PANEL_OVERFLOW:", "OVERHANG_CLIPPED:", "QA_REFERENCE_TRANSPARENT:",
    )
    for iss in report.get("issues") or []:
        if str(iss).startswith(warn_prefixes):
            lines.append(f"  ! {iss}")
    if v.get("changedPixelRatio", 0) >= 0.40:
        lines.append(
            f"  ! STRUCTURAL WARNING: {v['changedPixelRatio']:.0%} of pixels differ — layout proportions, "
            "column widths, or un-triggered extra sections likely diverge (dark backgrounds can keep fidelity "
            "artificially high). Compare container widths & grids against skeleton.html first."
        )
    if v.get("spatialGrid3x3"):
        g = v["spatialGrid3x3"]
        fmt = lambda row: "[" + ", ".join(f"{cell:.0%}" for cell in row) + "]"
        lines.append(f"spatial diff (3x3): top {fmt(g[0])} | mid {fmt(g[1])} | bot {fmt(g[2])}")
    db = v.get("diffBands")
    if isinstance(db, dict) and db.get("bands") and db.get("pattern") not in (None, "none"):
        b_str = ", ".join(
            f"y={b['yStartCss']}..{b['yEndCss']}px ({b['shareOfDiff']:.0%} of diff)"
            for b in db["bands"][:3]
        )
        lines.append(f"non-text row bands ({db['pattern']}): {b_str}")
    m = report["measurement"]
    lines.append(
        f"measured {m['url']} at {m['viewport']['width']}x{m['viewport']['height']} dpr {m['dpr']}; "
        f"root size delta {m['rootSizeDelta']['width']:+g} x {m['rootSizeDelta']['height']:+g} px"
    )
    if report["blocks"]:
        lines.append("blocks with the largest difference:")
        lines += [
            f"  {b['name']} ({b['nodeId']}): {b['changedPixelRatio']:.0%} changed, fidelity {b['fidelity']:.3f}"
            for b in report["blocks"][:3]
        ]
    props = report["properties"]
    lines.append(f"property differences: {len(props['differences'])} (matched {props['matched']}/{props['designItems']} design items)")
    lines += [f"  {s}" for s in props["summary"][:12]]
    if props.get("unmatchedMajor"):
        um = ", ".join(f"{u['name']} ({u['nodeId']}) [{u.get('size', '?')}]" for u in props["unmatchedMajor"][:6])
        lines.append(f"unmatched major containers (add data-figma-node): {um}")
    if props.get("unmatchedImages"):
        ui = ", ".join(f"{u['name']} ({u['nodeId']}) [{u.get('size', '?')}]" for u in props["unmatchedImages"][:6])
        lines.append(f"missing/unmatched image layers: {ui}")
    if props.get("missingTexts"):
        grouped_txt: dict[str, list[str]] = {}
        for t in props["missingTexts"]:
            grouped_txt.setdefault(t["characters"], []).append(t["nodeId"])
        mt = ", ".join(
            f'"{ch[:40]}" ({ids[0]}{f" +{len(ids)-1} more" if len(ids) > 1 else ""})'
            for ch, ids in list(grouped_txt.items())[:6]
        )
        lines.append(f"missing design texts: {mt}")
    if report["graphics"]:
        ok = sum(1 for g in report["graphics"] if g["status"] == "ok")
        lines.append(f"graphics: {ok}/{len(report['graphics'])} match")
    if report.get("responsive"):
        resp = report["responsive"]
        tier_str = ", ".join(
            f"{t['viewport']['width']}x{t['viewport']['height']} ({'ok' if t['issues'] == 0 else str(t['issues']) + ' issues'})"
            for t in resp.get("tiers", [])
        )
        lines.append(f"responsive ({resp['strategy']}): {resp['status']} [{tier_str}]")
    if report["issues"]:
        lines.append("issues:")
        lines += [f"  {i}" for i in report["issues"]]
    if report.get("prescriptions"):
        lines.append("prescriptions:")
        lines += [f"  - {p}" for p in report["prescriptions"]]
    f = report["files"]
    if report.get("visualFocus"):
        cmp_hint = f.get("compare") or f["diff"]
        lines.append(f"visual focus (multimodal models: inspect {cmp_hint} — left=Reference | mid=Actual | right=Diff):")
        lines += [f"  {idx}. {vf}" for idx, vf in enumerate(report["visualFocus"], 1)]
    if report["unmeasured"]:
        lines.append("not measured:")
        lines += [f"  {u}" for u in report["unmeasured"]]
    if report.get("delta"):
        d = report["delta"]
        lines.append(
            f"since last measure: fidelity {d['fidelity']:+.3f}, changed {d['changedPixelRatio']:+.3f}; "
            f"resolved {d['resolved']}, remaining {len(d['remaining'])}, new {len(d['new'])}"
        )
        lines += [f"  new: {n}" for n in d["new"][:5]]
    conv = report.get("convergence")
    if isinstance(conv, dict) and conv.get("status") in ("REGRESSED", "STALLED", "UNRESOLVED"):
        lines.append(f"  ! CONVERGENCE [{conv['status']}] (round {conv.get('round')}): {conv.get('recommendation')}")
    cmp_part = f"{f['compare']} (side-by-side), " if f.get("compare") else ""
    lines.append(f"files: {cmp_part}{f['diff']} (red = changed), {f['actual']}, {f['reference']}")
    return "\n".join(lines)
