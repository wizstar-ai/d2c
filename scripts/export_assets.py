#!/usr/bin/env python3
"""Export the design's graphics (icons, illustrations) and bitmap fills into the project.

Identical files are written once: every node that renders the same bytes points at the same file.

Usage:
  python scripts/export_assets.py --design .design-to-code/<dir> --out src/assets/figma
  python scripts/export_assets.py --design <dir> --out <dir> --ids 1:40,1:41   # only some graphics
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from lib import skeleton  # noqa: E402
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
        lines.append(f'{file_path}  <-  #{nid}{more} [{first["kind"]}{dim}] "{label}"')
    return "\n".join(lines) + "\n"


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--design", required=True, help="design directory written by figma_fetch.py")
    parser.add_argument("--out", required=True, help="asset directory inside the project, e.g. src/assets/figma")
    parser.add_argument("--project", help="project root (default: current directory)")
    parser.add_argument("--ids", help="comma-separated graphic node ids to export (default: all)")
    parser.add_argument("--no-fills", action="store_true", help="skip bitmap fills (photos, avatars)")
    return parser.parse_args(argv)


def main(argv=None, client=None) -> int:
    ensure_pillow_or_reexec(allow_reexec=(__name__ == "__main__"))
    args = parse_args(argv)
    root = project_root(args.project)
    design_dir = Path(args.design) if Path(args.design).is_absolute() else root / args.design
    design = read_json(design_dir / "design.json")
    listing = read_json(design_dir / "graphics.json")
    out = safe_path(args.out, root)
    file_key = design["meta"]["fileKey"]
    wanted = {i.strip().replace("-", ":") for i in args.ids.split(",")} if args.ids else None
    graphics = [g for g in listing["graphics"] if not wanted or g["nodeId"] in wanted]
    fills = [] if args.no_fills or wanted else listing.get("bitmapFills", [])
    if not graphics and not fills:
        print(json.dumps({"status": "OK", "exported": 0, "note": "the design has nothing to export"}))
        return 0

    client = client or FigmaClient(get_token(), cache_dir=work_dir(root) / "cache")
    staging = work_dir(root) / "staging"
    staging.mkdir(exist_ok=True)
    dedup = AssetDedupIndex()
    manifest, failed = [], []
    preexisting_files = {str(p.relative_to(root)) for p in dedup.seed_dir(out)}

    def commit_temp(temp: Path, name: str, node_id: str, ext: str):
        data = temp.read_bytes()
        matched, digest, id_sha, tier = dedup.match(data, ext)
        if matched is not None:
            temp.unlink()
            target = matched
        else:
            target = safe_path(out / f"{slug(name)}-{slug(node_id)}.{ext}", root)
            target.parent.mkdir(parents=True, exist_ok=True)
            temp.replace(target)
            dedup.register_existing(target, data)
        return target, digest, id_sha, tier

    def place(node_id, name, ext, url, kind):
        if not url:
            failed.append({"nodeId": node_id, "name": name, "reason": "Figma returned no render URL"})
            return
        temp = staging / f"{slug(node_id)}.{ext}"
        client.download(url, temp)
        target, digest, id_sha, tier = commit_temp(temp, name, node_id, ext)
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
        for node_id, url in client.images(file_key, svg_ids, fmt="svg", absolute_bounds=False).items():
            place(node_id, names[node_id], "svg", url, "graphic")
    if png_ids:
        for node_id, url in client.images(file_key, png_ids, fmt="png", scale=PNG_SCALE, absolute_bounds=False).items():
            place(node_id, names[node_id], "png", url, "graphic")
    clusters = [] if args.no_fills or wanted else (listing.get("decorativeClusters") or decorative_clusters(design))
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
                    target, digest, _, tier = commit_temp(cropped, fill.get("name") or ref, nid, "png")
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
            target, digest, _, tier = commit_temp(composed, cluster.get("name") or "decor", cid, "png")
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
        kept_manifest = [m for m in manifest if m.get("nodeId") not in composed_member_ids]
        kept_files = {m["file"] for m in kept_manifest if m.get("file")} | preexisting_files
        for item in manifest:
            if item.get("nodeId") in composed_member_ids and item.get("file") not in kept_files:
                orphan = root / item["file"]
                if orphan.is_file():
                    orphan.unlink()
        manifest = kept_manifest

    # Mark reuse plainly: the first node that produced a file owns it, later ones reuse it.
    owners = {}
    for item in manifest:
        item["reused"] = item["file"] in owners
        owners.setdefault(item["file"], item["nodeId"])
    for leftover in staging.glob("*"):
        leftover.unlink()
    write_json(design_dir / "assets.json", {"outDir": str(out.relative_to(root)), "assets": manifest, "failed": failed})
    manifest_txt_path = design_dir / "asset_manifest.txt"
    manifest_txt_path.write_text(render_asset_manifest(manifest, design), encoding="utf-8")
    asset_map = {m["nodeId"]: m["file"] for m in manifest if m.get("nodeId") and m.get("file")}
    precrop_ids = {m["nodeId"] for m in manifest if m.get("preCropped") and m.get("nodeId")}
    if asset_map and design.get("roots"):
        (design_dir / "skeleton.html").write_text(
            skeleton.render_skeleton(design, asset_map, pre_cropped_ids=precrop_ids), encoding="utf-8"
        )
    print(json.dumps({"status": "OK" if not failed else "PARTIAL", "files": len(owners), "nodes": len(manifest),
                      "reused": sum(1 for m in manifest if m["reused"]), "failed": failed,
                      "manifest": str((design_dir / "assets.json").relative_to(root)),
                      "assetManifest": str(manifest_txt_path.relative_to(root)),
                      "next": "read asset_manifest.txt and skeleton.html; import these exported PNG/SVG files in code "
                              "and mock data (never substitute Emoji or empty boxes); prefer an installed icon library "
                              "only when it has the exact same glyph"},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    run_main(main)
