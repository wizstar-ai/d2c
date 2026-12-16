"""Tests for general restoration fidelity upgrades:
1. Figma LAYER_BLUR / BACKGROUND_BLUR radius -> CSS Gaussian sigma (radius / 2)
2. Translucent/blur glass panel VECTOR stays CSS instead of opaque PNG graphic
3. Standalone bitmapFills with imageTransform are pre-cropped to exact 2x PNG
4. figma_index attaches nearby overhanging sibling controls (e.g. external close buttons)
5. measure.render surfaces text-masked visual fidelity and OVERHANG_CLIPPED alerts
"""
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
import figma_index  # noqa: E402
import measure  # noqa: E402
from lib import design_ir, graphics, style_css  # noqa: E402


class FidelityUpgradesTests(unittest.TestCase):
    def test_figma_blur_halved_for_css_gaussian(self):
        rules = style_css.effects_css([
            {"type": "LAYER_BLUR", "visible": True, "radius": 400},
            {"type": "BACKGROUND_BLUR", "visible": True, "radius": 100},
        ])
        self.assertIn("filter: blur(200px);", rules)
        self.assertIn("backdrop-filter: blur(50px);", rules)

    def test_glass_panel_vector_stays_css_not_opaque_graphic(self):
        ir = design_ir.build_ir({
            "nodes": {
                "1:1": {
                    "document": {
                        "id": "1:1",
                        "name": "Card",
                        "type": "FRAME",
                        "absoluteBoundingBox": {"x": 0, "y": 0, "width": 800, "height": 500},
                        "children": [
                            {
                                "id": "1:2",
                                "name": "Rectangle 346242382",
                                "type": "VECTOR",
                                "absoluteBoundingBox": {"x": 20, "y": 20, "width": 540, "height": 440},
                                "fills": [{"type": "SOLID", "color": {"r": 0.27, "g": 0.12, "b": 0.11, "a": 0.25}}],
                                "effects": [{"type": "BACKGROUND_BLUR", "visible": True, "radius": 80}],
                            },
                            {
                                "id": "1:3",
                                "name": "StarIcon",
                                "type": "VECTOR",
                                "absoluteBoundingBox": {"x": 40, "y": 40, "width": 16, "height": 16},
                                "fills": [{"type": "SOLID", "color": {"r": 1, "g": 0.9, "b": 0.4, "a": 1}}],
                            },
                            {
                                "id": "1:4",
                                "name": "Title",
                                "type": "TEXT",
                                "characters": "Gift Gallery",
                                "absoluteBoundingBox": {"x": 64, "y": 40, "width": 120, "height": 20},
                                "style": {"fontFamily": "Inter", "fontSize": 16, "fontWeight": 500, "lineHeightPx": 20},
                                "fills": [{"type": "SOLID", "color": {"r": 1, "g": 1, "b": 1, "a": 1}}],
                            },
                        ],
                    }
                }
            }
        })
        g_roots = graphics.graphic_roots(ir)
        self.assertNotIn("1:2", g_roots)
        self.assertIn("1:3", g_roots)

    def test_standalone_bitmap_image_transform_precrop(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            ddir = root / ".design-to-code" / "crop_1-1"
            ddir.mkdir(parents=True)
            ir = design_ir.build_ir({
                "nodes": {
                    "1:1": {
                        "document": {
                            "id": "1:1",
                            "name": "Card",
                            "type": "FRAME",
                            "absoluteBoundingBox": {"x": 0, "y": 0, "width": 200, "height": 100},
                            "children": [
                                {
                                    "id": "1:2",
                                    "name": "SnowCap",
                                    "type": "RECTANGLE",
                                    "absoluteBoundingBox": {"x": 10, "y": 10, "width": 90, "height": 20},
                                    "fills": [{
                                        "type": "IMAGE",
                                        "imageRef": "ref-wide",
                                        "scaleMode": "CROP",
                                        # Right half of the source image
                                        "imageTransform": [[0.5, 0, 0.5], [0, 1.0, 0]],
                                    }],
                                }
                            ],
                        }
                    }
                }
            })
            (ddir / "design.json").write_text(
                json.dumps({**ir, "meta": {"fileKey": "crop", "nodeId": "1:1"}}), encoding="utf-8"
            )
            fills = graphics.image_fills(ir, set())
            (ddir / "graphics.json").write_text(
                json.dumps({"graphics": [], "bitmapFills": fills, "decorativeClusters": []}), encoding="utf-8"
            )

            # Left half red, right half blue -> pre-cropped output must be pure blue 180x40 (2x)
            src_img = root / "_wide.png"
            im = Image.new("RGBA", (200, 40), (255, 0, 0, 255))
            im.paste(Image.new("RGBA", (100, 40), (0, 80, 255, 255)), (100, 0))
            im.save(src_img)

            class FakeClient:
                def image_fills(self, file_key):
                    return {"ref-wide": str(src_img)}

                def download(self, url, target):
                    Path(target).write_bytes(Path(url).read_bytes())
                    return Path(target).stat().st_size

            rc = export_assets.main(
                ["--design", str(ddir), "--out", "src/assets/crop", "--project", str(root)],
                client=FakeClient(),
            )
            self.assertEqual(rc, 0)
            assets = json.loads((ddir / "assets.json").read_text(encoding="utf-8"))["assets"]
            self.assertTrue(assets[0]["preCropped"])
            out_file = root / assets[0]["file"]
            with Image.open(out_file) as cropped:
                self.assertEqual(cropped.size, (180, 40))
                self.assertEqual(cropped.getpixel((90, 20)), (0, 80, 255, 255))

            # skeleton.html should NOT emit negative left/top crop CSS for pre-cropped assets
            skel = (ddir / "skeleton.html").read_text(encoding="utf-8")
            self.assertNotIn("left: -90px", skel)

    def test_figma_index_attaches_external_siblings(self):
        modal_page = {
            "id": "50:1",
            "name": "ModalPage",
            "type": "FRAME",
            "absoluteBoundingBox": {"x": 0, "y": 0, "width": 1440, "height": 761},
            "children": [
                {
                    "id": "50:2",
                    "name": "CloseButton",
                    "type": "FRAME",
                    "absoluteBoundingBox": {"x": 1056, "y": 92, "width": 36, "height": 36},
                    "children": [],
                },
                {
                    "id": "50:3",
                    "name": "ModalCard",
                    "type": "FRAME",
                    "absoluteBoundingBox": {"x": 400, "y": 140, "width": 640, "height": 480},
                    "children": [],
                },
            ],
        }
        stats = {"pages": 0, "sections": 0, "frames": 0, "hiddenSkipped": 0}
        entry = figma_index._summarize_tree(modal_page, max_container_level=2, stats=stats, drilldown=True)
        modal_child = next(c for c in entry["children"] if c["id"] == "50:3")
        self.assertEqual(len(modal_child.get("attachedSiblings") or []), 1)
        self.assertEqual(modal_child["attachedSiblings"][0]["id"], "50:2")
        self.assertEqual(modal_child["attachedSiblings"][0]["offsetFromTarget"], {"dx": 656, "dy": -48})

        rendered = "\n".join(figma_index._render_lines([entry]))
        self.assertIn("attachedSiblings=[#50:2", rendered)

    def test_measure_render_exposes_without_text_and_overhang_clipped(self):
        report = {
            "conclusion": "NOT_RESTORED",
            "thresholds": {"fidelityMinimum": 0.9, "changedPixelRatioMaximum": 0.1},
            "reasons": ["changed pixels 0.151 > 0.1"],
            "visual": {
                "fidelity": 0.868,
                "changedPixelRatio": 0.151,
                "withoutText": {"fidelity": 0.942, "changedPixelRatio": 0.068},
            },
            "measurement": {
                "url": "http://127.0.0.1:5179/",
                "viewport": {"width": 1440, "height": 900},
                "dpr": 2.0,
                "rootSizeDelta": {"width": 0.0, "height": 0.0},
            },
            "blocks": [],
            "properties": {"differences": [], "summary": [], "matched": 10, "designItems": 10},
            "graphics": [],
            "issues": ["OVERHANG_CLIPPED: 1 overhanging element(s) are sliced by an ancestor `overflow: hidden`"],
            "prescriptions": [],
            "unmeasured": [],
            "delta": None,
            "files": {"diff": "diff.png", "actual": "actual.png", "reference": "reference.png"},
        }
        txt = measure.render(report)
        self.assertIn("visual (text masked): fidelity 0.942 / changed pixels 0.068", txt)
        self.assertIn("! OVERHANG_CLIPPED:", txt)


if __name__ == "__main__":
    unittest.main()
