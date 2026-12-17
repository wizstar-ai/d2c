"""Tests for ungrouped sibling decorative layer clustering and 2x local PNG compositing."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import export_assets  # noqa: E402
from lib import design_ir, graphics, outline, skeleton  # noqa: E402


def _make_card_with_scattered_decor():
    """Minimal Figma node payload mimicking a card with ungrouped top-right decorations."""
    return {
        "nodes": {
            "10:1": {
                "document": {
                    "id": "10:1",
                    "name": "ActivityCard",
                    "type": "FRAME",
                    "absoluteBoundingBox": {"x": 0, "y": 0, "width": 1000, "height": 500},
                    "fills": [{"type": "SOLID", "color": {"r": 0.1, "g": 0.05, "b": 0.05, "a": 1}}],
                    "children": [
                        {
                            "id": "10:2",
                            "name": "Title",
                            "type": "TEXT",
                            "characters": "Santa Mystery Box",
                            "absoluteBoundingBox": {"x": 24, "y": 24, "width": 300, "height": 28},
                            "style": {"fontFamily": "Inter", "fontSize": 20, "fontWeight": 700, "lineHeightPx": 28},
                            "fills": [{"type": "SOLID", "color": {"r": 1, "g": 1, "b": 1, "a": 1}}],
                        },
                        {
                            "id": "10:3",
                            "name": "Santa",
                            "type": "RECTANGLE",
                            "layoutPositioning": "ABSOLUTE",
                            "absoluteBoundingBox": {"x": 760, "y": -10, "width": 180, "height": 90},
                            "fills": [{"type": "IMAGE", "imageRef": "ref-santa", "scaleMode": "FILL"}],
                        },
                        {
                            "id": "10:4",
                            "name": "Snowflake",
                            "type": "RECTANGLE",
                            "layoutPositioning": "ABSOLUTE",
                            "absoluteBoundingBox": {"x": 720, "y": 30, "width": 24, "height": 24},
                            "fills": [{"type": "IMAGE", "imageRef": "ref-flake", "scaleMode": "FILL"}],
                        },
                        {
                            "id": "10:5",
                            "name": "SnowStrip",
                            "type": "RECTANGLE",
                            "layoutPositioning": "ABSOLUTE",
                            "absoluteBoundingBox": {"x": 820, "y": 64, "width": 140, "height": 24},
                            "fills": [{"type": "IMAGE", "imageRef": "ref-strip", "scaleMode": "FILL"}],
                        },
                    ],
                }
            }
        }
    }


class DecorativeClusterTests(unittest.TestCase):
    def test_scattered_decor_cluster_detection_and_outline_skeleton(self):
        ir = design_ir.build_ir(_make_card_with_scattered_decor())
        clusters = graphics.decorative_clusters(ir)
        self.assertEqual(len(clusters), 1)
        cl = clusters[0]
        self.assertEqual(cl["clusterId"], "10:1__decor0")
        self.assertEqual(cl["memberIds"], ["10:3", "10:4", "10:5"])
        self.assertEqual(cl["box"], {"x": 720.0, "y": -10.0, "width": 240.0, "height": 98.0})

        out_txt = outline.render(ir)
        self.assertIn("DECOR_CLUSTER", out_txt)
        self.assertIn("#10:1__decor0", out_txt)
        self.assertNotIn('#10:4 RECTANGLE', out_txt)

        skel_html = skeleton.render_skeleton(ir, {"10:1__decor0": "src/assets/decor.png"})
        self.assertIn('data-figma-node="10:1__decor0"', skel_html)
        self.assertIn('src="src/assets/decor.png"', skel_html)
        self.assertNotIn('data-figma-node="10:3"', skel_html)
        self.assertNotIn('data-figma-node="10:4"', skel_html)

    def test_cluster_never_merges_across_text(self):
        payload = _make_card_with_scattered_decor()
        # Place a text label directly between Snowflake (x=720) and Santa (x=760)
        payload["nodes"]["10:1"]["document"]["children"].append({
            "id": "10:9",
            "name": "MidText",
            "type": "TEXT",
            "characters": "Overlay",
            "absoluteBoundingBox": {"x": 745, "y": 20, "width": 40, "height": 20},
            "style": {"fontFamily": "Inter", "fontSize": 12, "fontWeight": 400, "lineHeightPx": 20},
            "fills": [{"type": "SOLID", "color": {"r": 1, "g": 1, "b": 1, "a": 1}}],
        })
        ir = design_ir.build_ir(payload)
        clusters = graphics.decorative_clusters(ir)
        # Tight fallback may still merge 10:3 + 10:5 (which don't intersect MidText),
        # but 10:4 must never be merged across MidText.
        for cl in clusters:
            self.assertNotIn("10:4", cl["memberIds"])

    def test_compose_decorative_cluster_2x_png(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            p1 = tdir / "a.png"
            p2 = tdir / "b.png"
            Image.new("RGBA", (40, 40), (255, 0, 0, 255)).save(p1)
            Image.new("RGBA", (40, 40), (0, 255, 0, 255)).save(p2)
            cluster = {
                "clusterId": "1:1__decor0",
                "box": {"x": 100.0, "y": 10.0, "width": 60.0, "height": 30.0},
                "memberIds": ["1:2", "1:3"],
                "members": [
                    {"nodeId": "1:2", "box": {"x": 100.0, "y": 10.0, "width": 20.0, "height": 20.0}, "zIndex": 0},
                    {"nodeId": "1:3", "box": {"x": 140.0, "y": 20.0, "width": 20.0, "height": 20.0}, "zIndex": 1},
                ],
            }
            out_png = tdir / "merged.png"
            res = graphics.compose_decorative_cluster(cluster, {"1:2": p1, "1:3": p2}, out_png, scale=2)
            self.assertEqual(res, out_png)
            with Image.open(out_png) as im:
                self.assertEqual(im.size, (120, 60))
                # Left member (red) at (10, 10), middle transparent at (60, 10), right member (green) at (90, 30)
                self.assertEqual(im.getpixel((10, 10)), (255, 0, 0, 255))
                self.assertEqual(im.getpixel((60, 10))[3], 0)
                self.assertEqual(im.getpixel((90, 30)), (0, 255, 0, 255))

    def test_export_assets_composes_cluster_and_cleans_orphans(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            ddir = root / ".d2c" / "demo_10-1"
            ddir.mkdir(parents=True)
            ir = design_ir.build_ir(_make_card_with_scattered_decor())
            (ddir / "design.json").write_text(
                json.dumps({**ir, "meta": {"fileKey": "demo", "nodeId": "10:1"}}), encoding="utf-8"
            )
            g_roots = graphics.graphic_roots(ir)
            members = {m for ms in g_roots.values() for m in ms}
            fills = graphics.image_fills(ir, members)
            clusters = graphics.decorative_clusters(ir, g_roots)
            (ddir / "graphics.json").write_text(
                json.dumps({"graphics": [], "bitmapFills": fills, "decorativeClusters": clusters}), encoding="utf-8"
            )

            # Prepare fake source images
            img_store = root / "_src_imgs"
            img_store.mkdir()
            for name, color in [("ref-santa", (220, 40, 40, 255)), ("ref-flake", (255, 255, 255, 255)), ("ref-strip", (240, 240, 255, 255))]:
                Image.new("RGBA", (64, 64), color).save(img_store / f"{name}.png")

            class FakeClient:
                def image_fills(self, file_key):
                    return {k: str(img_store / f"{k}.png") for k in ("ref-santa", "ref-flake", "ref-strip")}

                def download(self, url, target):
                    Path(target).write_bytes(Path(url).read_bytes())
                    return Path(target).stat().st_size

            rc = export_assets.main(
                ["--design", str(ddir), "--out", "src/assets/demo", "--project", str(root)],
                client=FakeClient(),
            )
            self.assertEqual(rc, 1)  # Generated composite still needs a semantic name.
            self.assertEqual(json.loads((ddir / "assets.json").read_text())["nameReview"], ["10:1__decor0"])
            out_files = sorted(p.name for p in (root / "src/assets/demo").glob("*.png"))
            self.assertEqual(len(out_files), 1)
            self.assertEqual(out_files, ["activity-card-decoration.png"])

            manifest_txt = (ddir / "asset_manifest.txt").read_text(encoding="utf-8")
            self.assertIn("decor-cluster", manifest_txt)
            self.assertIn("merged 3 layers", manifest_txt)

            skel_html = (ddir / "skeleton.html").read_text(encoding="utf-8")
            self.assertIn('data-figma-node="10:1__decor0"', skel_html)
            self.assertIn(out_files[0], skel_html)

            # User-identified standalone content should not silently disappear into a composite.
            members = clusters[0]["memberIds"]
            names = {nid: "item-" + str(i) + "-detail" for i, nid in enumerate(members)}
            (ddir / "asset-names.json").write_text(json.dumps(names))
            export_assets.main(["--design", str(ddir), "--out", "src/assets/individual",
                                "--project", str(root)], client=FakeClient())
            output = json.loads((ddir / "assets.json").read_text())["assets"]
            self.assertEqual({a["nodeId"] for a in output}, set(members))
            html = (ddir / "skeleton.html").read_text()
            for item in output:
                self.assertIn(item["file"], html)
                self.assertTrue((root / item["file"]).exists())
            self.assertNotIn('data-figma-node="10:1__decor0"', html)

    def test_export_assets_reuses_existing_files_across_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            out_dir = root / "src/assets/shared"
            out_dir.mkdir(parents=True)
            img_bytes = (root / "_seed.png")
            Image.new("RGBA", (32, 32), (180, 30, 30, 255)).save(img_bytes)
            existing_file = out_dir / "santa-existing.png"
            existing_file.write_bytes(img_bytes.read_bytes())

            ddir = root / ".d2c" / "modal_20-1"
            ddir.mkdir(parents=True)
            (ddir / "design.json").write_text(
                json.dumps({"roots": [], "meta": {"fileKey": "demo", "nodeId": "20:1"}}), encoding="utf-8"
            )
            (ddir / "graphics.json").write_text(
                json.dumps({
                    "graphics": [],
                    "bitmapFills": [{"nodeId": "20:2", "name": "SantaModal", "imageRef": "ref-same"}],
                    "decorativeClusters": [],
                }),
                encoding="utf-8",
            )

            class FakeClient:
                def image_fills(self, file_key):
                    return {"ref-same": str(img_bytes)}

                def download(self, url, target):
                    Path(target).write_bytes(Path(url).read_bytes())
                    return Path(target).stat().st_size

            rc = export_assets.main(
                ["--design", str(ddir), "--out", "src/assets/shared", "--project", str(root)],
                client=FakeClient(),
            )
            self.assertEqual(rc, 0)
            # No duplicate file written; manifest points directly to existing_file.
            self.assertEqual([p.name for p in out_dir.glob("*.png")], ["santa-existing.png"])
            assets = json.loads((ddir / "assets.json").read_text(encoding="utf-8"))["assets"]
            self.assertEqual(assets[0]["file"], "src/assets/shared/santa-existing.png")


if __name__ == "__main__":
    unittest.main()
