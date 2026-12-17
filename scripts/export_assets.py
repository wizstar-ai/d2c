#!/usr/bin/env python3
"""Export the design's graphics (icons, illustrations) and bitmap fills into the project.

Identical files are written once: every node that renders the same bytes points at the same file.
For ambiguous layers, supply {nodeId: "semantic-name"} in <design>/asset-names.json before export.
Exit codes: 0 complete, 1 partial (see failed/nameReview), 2 command error.

Usage:
  python scripts/export_assets.py --design .d2c/<dir> --out src/assets/figma
  python scripts/export_assets.py --design <dir> --out <dir> --ids 1:40,1:41   # only some graphics
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from lib import skeleton  # noqa: E402
from lib.asset_names import needs_review, read_names, suggest_names  # noqa: E402
from lib.common import (SkillError, ensure_pillow_or_reexec, get_token, project_root, read_json, run_main,  # noqa: E402
                        safe_path, slug, work_dir, write_json)
from lib.design_ir import walk  # noqa: E402
from lib.figma_api import FigmaClient  # noqa: E402
from lib.graphics import compose_decorative_cluster, crop_image_by_transform, decorative_clusters  # noqa: E402
from lib.svg_dedup import AssetDedupIndex  # noqa: E402

PNG_SCALE = 2


def render_asset_manifest(manifest: list, design: dict) -> str:
    """Compact file-to-node wiring table (folds duplicate nodes sharing one deduplicated file)."""
    sizes = {}
    for node in walk(design.get("roots") or []):
        src = node.get("source") or (node.get("layout") or {}).get("absoluteBoundingBox") or {}
        if node.get("id") and src.get("width") and src.get("height"):
            sizes[node["id"]] = f"{round(src['width'])}x{round(src['height'])}"
    grouped: dict[str, list[dict]] = {}
    for item in manifest:
        grouped.setdefault(item["file"], []).append(item)
    lines = [
        "# Exported Design Assets — wire these real files in components & mock data (NEVER substitute Emoji or empty boxes)",
        "# Format: <project-relative-file>  <-  #<nodeId> (+N more) [<kind> WxH] \"<layer name>\"",
    ]
    for file_path, members in grouped.items():
        first = members[0]
        nid = first["nodeId"]
        if len(members) > 1:
            sample = ", ".join(f"#{m['nodeId']}" for m in members[1:4])
            tail = ", ..." if len(members) > 4 else ""
            more = f" (+{len(members) - 1} more: {sample}{tail})"
        elif first.get("mergedNodeIds"):
            mids = first["mergedNodeIds"]
            sample = ", ".join(f"#{m}" for m in mids[:4])
            tail = ", ..." if len(mids) > 4 else ""
            more = f" (merged {len(mids)} layers: {sample}{tail})"
        else:
            more = ""
        if first.get("box") and first["box"].get("width") and first["box"].get("height"):
            dim = f" {round(first['box']['width'])}x{round(first['box']['height'])}"
        else:
            dim = f" {sizes[nid]}" if nid in sizes else ""
        label = (first.get("name") or "").replace("\n", " ")[:64]
        review = " [REVIEW NAME]" if any(m.get("needsNameReview") for m in members) else ""
        lines.append(f'{file_path}  <-  #{nid}{more} [{first["kind"]}{dim}] "{label}"{review}')
    return "\n".join(lines) + "\n"


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--design", required=True, help="design directory written by figma_fetch.py")
    parser.add_argument("--out", required=True, help="asset directory inside the project, e.g. src/assets/figma")
    parser.add_argument("--project", help="project root (default: current directory)")
    parser.add_argument("--ids", help="comma-separated graphic node ids to export (default: all)")
    parser.add_argument("--no-fills", action="store_true", help="skip bitmap fills (photos, avatars)")
    return parser.parse_args(argv)


def publish_assets(manifest, root, out, staging, suggestions, names):
    """Pick one name per deduplicated file after cropping and compositing, before publishing paths."""
    grouped = {}
    for item in manifest:
        grouped.setdefault(item["file"], []).append(item)
    for path, members in grouped.items():
        ids = [m["nodeId"] for m in members]
        explicit = next((names[nid] for nid in ids if nid in names), None)
        best = min((suggestions[nid] for nid in ids), key=lambda item: item["needsNameReview"])
        stem = explicit or best["suggestedName"]
        source = root / path
        target = source
        unresolved = not explicit and best["needsNameReview"]
        if source.parent == staging:
            out.mkdir(parents=True, exist_ok=True)
            counter = 1
            while True:
                suffix = "" if counter == 1 else f"-{counter}"
                target = safe_path(out / f"{stem}{suffix}{source.suffix}", root)
                try:
                    with target.open("xb") as f:
                        f.write(source.read_bytes())
                    break
                except FileExistsError:
                    counter += 1
        elif needs_review(target.stem, explicit):
            # Existing files may be referenced by other pages. Never silently rename or delete them.
            unresolved = True
        for item in members:
            item.update(file=str(target.relative_to(root)), needsNameReview=unresolved)


def main(argv=None, client=None) -> int:
    ensure_pillow_or_reexec(allow_reexec=(__name__ == "__main__"))
    args = parse_args(argv)
    root = project_root(args.project)
    design_dir = safe_path(args.design, root)
    design = read_json(design_dir / "design.json")
    listing = read_json(design_dir / "graphics.json")
    out = safe_path(args.out, root)
    wanted = {i.strip().replace("-", ":") for i in (args.ids or "").split(",") if i.strip()}
    if args.ids is not None and (not wanted or wanted - {g["nodeId"] for g in listing["graphics"]}):
        raise SkillError("INVALID_ASSET_IDS", "--ids must select graphic node IDs from graphics.json")
    graphics = [g for g in listing["graphics"] if not wanted or g["nodeId"] in wanted]
    fills = [] if args.no_fills or wanted else listing.get("bitmapFills", [])
    previous = {}
    if (wanted or args.no_fills) and (design_dir / "assets.json").is_file():
        previous = read_json(design_dir / "assets.json")
    if not graphics and not fills:
        return write_manifest(root, design_dir, design, out, [], [], previous)

    listing["decorativeClusters"] = listing.get("decorativeClusters") or decorative_clusters(design)
    suggestions = suggest_names(design, listing)
    names = read_names(design_dir, suggestions)
    # An explicitly named set of individual photos (e.g. thumbnails) can look like decoration.
    # An explicit composite name takes priority. Partial naming keeps existing clustering.
    clusters = [c for c in listing["decorativeClusters"] if c["clusterId"] in names
                or not all(mid in names for mid in c["memberIds"])]
    client = client or FigmaClient(get_token(), cache_dir=work_dir(root) / "cache")
    with tempfile.TemporaryDirectory(dir=work_dir(root), prefix="staging-") as tmp:
        manifest, failed = export(root, design, graphics, fills, out, client, Path(tmp),
                                  clusters if not args.no_fills and not wanted else [], suggestions, names)
    return write_manifest(root, design_dir, design, out, manifest, failed, previous)


def export(root, design, graphics, fills, out, client, staging, clusters, suggestions, overrides):
    """Stage individual exports privately so merged layers never enter the project asset directory."""
    file_key = design["meta"]["fileKey"]
    dedup = AssetDedupIndex()
    manifest, failed = [], []
    dedup.seed_dir(out)

    def commit_temp(temp: Path, ext: str):
        data = temp.read_bytes()
        matched, digest, id_sha, tier = dedup.match(data, ext)
        if matched is not None:
            temp.unlink()
            target = matched
        else:
            target = staging / f"asset-{len(manifest)}.{ext}"
            temp.replace(target)
            dedup.register_existing(target, data)
        return target, digest, id_sha, tier

    def place(node_id, name, ext, url, kind):
        if not url:
            failed.append({"nodeId": node_id, "name": name, "reason": "Figma returned no render URL"})
            return
        temp = staging / f"{slug(node_id)}.{ext}"
        client.download(url, temp)
        target, digest, id_sha, tier = commit_temp(temp, ext)
        entry = {"nodeId": node_id, "name": name, "kind": kind, "file": str(target.relative_to(root)),
                 "sha256": digest, "reused": False}
        if id_sha:
            entry["identitySha256"] = id_sha
        if tier:
            entry["dedupBy"] = tier
        manifest.append(entry)

    svg_ids = [g["nodeId"] for g in graphics if g["format"] == "svg"]
    png_ids = [g["nodeId"] for g in graphics if g["format"] == "png"]
    names = {g["nodeId"]: g.get("name") or g["nodeId"] for g in graphics}
    if svg_ids:
        urls = client.images(file_key, svg_ids, fmt="svg", absolute_bounds=False)
        for node_id in svg_ids:
            place(node_id, names[node_id], "svg", urls.get(node_id), "graphic")
    if png_ids:
        urls = client.images(file_key, png_ids, fmt="png", scale=PNG_SCALE, absolute_bounds=False)
        for node_id in png_ids:
            place(node_id, names[node_id], "png", urls.get(node_id), "graphic")
    cluster_member_ids = {mid for cl in clusters for mid in (cl.get("memberIds") or [])}
    if fills:
        refs = client.image_fills(file_key)
        seen = {}
        raw_ref_cache: dict[str, Path] = {}
        node_boxes = {}
        for node in walk(design.get("roots") or []):
            nb = node.get("source") or (node.get("layout") or {}).get("absoluteBoundingBox") or {}
            if node.get("id") and nb.get("width") and nb.get("height"):
                node_boxes[node["id"]] = (float(nb["width"]), float(nb["height"]))
        for fill in fills:
            ref = fill["imageRef"]
            nid = fill["nodeId"]
            tf = fill.get("imageTransform")
            nb = node_boxes.get(nid)
            # Pre-crop standalone bitmap fills with non-identity imageTransform into exact 2x PNGs
            # (cluster members are cropped & composited directly inside compose_decorative_cluster).
            if tf and nb and nid not in cluster_member_ids and refs.get(ref):
                raw_tmp = raw_ref_cache.get(ref)
                if not raw_tmp or not raw_tmp.exists():
                    raw_tmp = staging / f"raw-{slug(ref)}.png"
                    client.download(refs[ref], raw_tmp)
                    raw_ref_cache[ref] = raw_tmp
                cropped_tmp = staging / f"crop-{slug(nid)}.png"
                cropped = crop_image_by_transform(raw_tmp, cropped_tmp, tf, nb[0], nb[1], scale=PNG_SCALE)
                if cropped and cropped.exists():
                    target, digest, _, tier = commit_temp(cropped, "png")
                    entry = {
                        "nodeId": nid,
                        "name": fill.get("name") or ref,
                        "kind": "bitmap-fill",
                        "file": str(target.relative_to(root)),
                        "sha256": digest,
                        "reused": False,
                        "preCropped": True,
                    }
                    if tier:
                        entry["dedupBy"] = tier
                    manifest.append(entry)
                    continue
            if ref in seen:
                manifest.append({**seen[ref], "nodeId": nid, "name": fill.get("name"), "reused": True})
                continue
            place(nid, fill.get("name") or ref, "png", refs.get(ref), "bitmap-fill")
            if manifest and manifest[-1]["nodeId"] == nid:
                seen[ref] = manifest[-1]

    # Composite ungrouped sibling decorative clusters into single 2x transparent PNGs.
    composed_member_ids = set()
    if clusters:
        node_to_path = {m["nodeId"]: root / m["file"] for m in manifest if m.get("nodeId") and m.get("file")}
        for cluster in clusters:
            cid = cluster["clusterId"]
            member_files = {mid: node_to_path[mid] for mid in cluster.get("memberIds") or [] if mid in node_to_path}
            if len(member_files) < 2:
                continue
            temp_out = staging / f"{slug(cid)}.png"
            composed = compose_decorative_cluster(cluster, member_files, temp_out, scale=PNG_SCALE)
            if not composed or not composed.exists():
                continue
            target, digest, _, tier = commit_temp(composed, "png")
            entry = {
                "nodeId": cid,
                "name": cluster.get("name") or cid,
                "kind": "decor-cluster",
                "file": str(target.relative_to(root)),
                "sha256": digest,
                "reused": False,
                "mergedNodeIds": list(cluster.get("memberIds") or []),
                "box": cluster.get("box"),
            }
            if tier:
                entry["dedupBy"] = tier
            manifest.append(entry)
            composed_member_ids.update(cluster.get("memberIds") or [])

    if composed_member_ids:
        manifest = [m for m in manifest if m.get("nodeId") not in composed_member_ids]

    publish_assets(manifest, root, out, staging, suggestions, overrides)
    return manifest, failed


def write_manifest(root, design_dir, design, out, manifest, failed, previous):
    """Keep prior paths on failed retries. Only successful exports clear earlier failures."""
    exported = len(manifest)
    if previous:
        assets = {a["nodeId"]: a for a in previous["assets"]}
        for nid in previous.get("nameReview", []):
            if nid in assets:
                assets[nid]["needsNameReview"] = True
        errors = {e["nodeId"]: e for e in previous.get("failed", [])}
        for item in manifest:
            assets[item["nodeId"]] = item
            errors.pop(item["nodeId"], None)
        errors.update((e["nodeId"], e) for e in failed)
        manifest, failed = list(assets.values()), list(errors.values())

    # Derive the summary, text and skeleton from the same full set of paths.
    owners, pending = set(), {}
    for item in manifest:
        item["reused"] = item["file"] in owners
        owners.add(item["file"])
        if item.get("needsNameReview"):
            pending.setdefault(item["file"], item["nodeId"])
    review = list(pending.values())
    status = "PARTIAL" if failed or review else "OK"
    write_json(design_dir / "assets.json", {"status": status, "outDir": str(out.relative_to(root)), "assets": manifest,
                                            "failed": failed, "nameReview": review})
    manifest_txt_path = design_dir / "asset_manifest.txt"
    manifest_txt_path.write_text(render_asset_manifest(manifest, design), encoding="utf-8")
    asset_map = {m["nodeId"]: m["file"] for m in manifest if m.get("nodeId") and m.get("file")}
    precrop_ids = {m["nodeId"] for m in manifest if m.get("preCropped") and m.get("nodeId")}
    if design.get("roots"):
        (design_dir / "skeleton.html").write_text(
            skeleton.render_skeleton(design, asset_map, pre_cropped_ids=precrop_ids), encoding="utf-8"
        )
    print(json.dumps({"status": status, "exported": exported, "files": len(owners), "nodes": len(manifest),
                      "reused": sum(1 for m in manifest if m["reused"]), "failed": failed,
                      "manifest": str((design_dir / "assets.json").relative_to(root)),
                      "assetManifest": str(manifest_txt_path.relative_to(root)),
                      "nameReview": review,
                      "next": ("resolve failed and nameReview entries, then export again" if failed or review else
                               "read asset_manifest.txt and skeleton.html; use actual assets in code and mock data")},
                     ensure_ascii=False, indent=2))
    return 1 if status == "PARTIAL" else 0


if __name__ == "__main__":
    run_main(main)
