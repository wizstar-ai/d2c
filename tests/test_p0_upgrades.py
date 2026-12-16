"""Unit tests for P0 upgrades: 3-tier SVG dedup, transparent reference backdrop, and --dismiss."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import export_assets  # noqa: E402
import measure  # noqa: E402
from lib import pixels, svg_dedup  # noqa: E402
from lib.common import SkillError  # noqa: E402


def _gradient_icon(size: int, id_suffix: str, stop_color: str = "#FFD264") -> bytes:
    half = size / 2
    r = size * 0.4
    gid = f"paint0_linear_{id_suffix}"
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 {size} {size}" fill="none">'
        f'<circle cx="{half:g}" cy="{half:g}" r="{r:g}" fill="url(#{gid})"/>'
        f'<defs><linearGradient id="{gid}" x1="0" y1="0" x2="{size}" y2="{size}" gradientUnits="userSpaceOnUse">'
        f'<stop stop-color="{stop_color}"/><stop offset="1" stop-color="#FF8A00"/>'
        f'</linearGradient></defs></svg>'
    ).encode("utf-8")


class TestSvgDedup(unittest.TestCase):
    def test_identity_digest_ignores_figma_node_id_suffixes(self):
        a = _gradient_icon(24, "9332_29913")
        b = _gradient_icon(24, "2591_1577")
        self.assertNotEqual(a, b)
        self.assertEqual(svg_dedup.identity_digest(a, ".svg"), svg_dedup.identity_digest(b, ".svg"))

    def test_svg_shape_merges_same_icon_across_sizes_and_rejects_color_change(self):
        icon_22 = _gradient_icon(22, "10_1")
        icon_18 = _gradient_icon(18, "20_2")
        icon_18_blue = _gradient_icon(18, "20_3", stop_color="#0088FF")

        s22 = svg_dedup.svg_shape(icon_22)
        s18 = svg_dedup.svg_shape(icon_18)
        s18_blue = svg_dedup.svg_shape(icon_18_blue)

        self.assertIsNotNone(s22)
        self.assertIsNotNone(s18)
        self.assertTrue(svg_dedup.same_shape(s22, s18))
        self.assertFalse(svg_dedup.same_shape(s22, s18_blue))

    def test_non_uniform_svg_returns_none_shape(self):
        with_transform = (
            b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
            b'<g transform="rotate(45)"><rect x="2" y="2" width="20" height="20" fill="#fff"/></g></svg>'
        )
        with_arc = (
            b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
            b'<path d="M10 10 A 5 5 0 0 1 20 10" stroke="#fff"/></svg>'
        )
        self.assertIsNone(svg_dedup.svg_shape(with_transform))
        self.assertIsNone(svg_dedup.svg_shape(with_arc))

    def test_export_assets_three_tier_dedup_writes_single_file(self):
        svg_a = _gradient_icon(22, "100_1")
        svg_b_same_frame_id_diff = _gradient_icon(22, "200_2")
        svg_c_diff_size = _gradient_icon(18, "300_3")
        svg_d_diff_color = _gradient_icon(18, "400_4", stop_color="#00AAFF")

        payloads = {
            "https://mock/1:1.svg": svg_a,
            "https://mock/1:2.svg": svg_b_same_frame_id_diff,
            "https://mock/1:3.svg": svg_c_diff_size,
            "https://mock/1:4.svg": svg_d_diff_color,
        }

        class FakeClient:
            def images(self, file_key, ids, fmt="svg", **kwargs):
                return {nid: f"https://mock/{nid}.svg" for nid in ids}

            def download(self, url, dest: Path):
                dest.write_bytes(payloads[url])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            ddir = root / ".design-to-code" / "abc_1-0"
            ddir.mkdir(parents=True)
            (ddir / "design.json").write_text(json.dumps({
                "meta": {"fileKey": "abc"},
                "roots": [{"id": "1:0", "name": "Root", "type": "FRAME",
                           "layout": {"absoluteBoundingBox": {"x": 0, "y": 0, "width": 100, "height": 100}},
                           "children": []}],
            }), encoding="utf-8")
            (ddir / "graphics.json").write_text(json.dumps({
                "graphics": [
                    {"nodeId": "1:1", "name": "Coin", "format": "svg"},
                    {"nodeId": "1:2", "name": "CoinCopy", "format": "svg"},
                    {"nodeId": "1:3", "name": "CoinSmall", "format": "svg"},
                    {"nodeId": "1:4", "name": "CoinBlue", "format": "svg"},
                ],
                "bitmapFills": [],
            }), encoding="utf-8")

            rc = export_assets.main(
                ["--design", str(ddir), "--out", "src/assets/figma", "--project", str(root)],
                client=FakeClient(),
            )
            self.assertEqual(rc, 0)
            out_dir = root / "src" / "assets" / "figma"
            exported_files = sorted(p.name for p in out_dir.iterdir() if p.is_file())
            # 1:1, 1:2 (identity), 1:3 (shape) collapse into 1 file; 1:4 (different colour) stays separate
            self.assertEqual(len(exported_files), 2)

            doc = json.loads((ddir / "assets.json").read_text(encoding="utf-8"))
            by_id = {a["nodeId"]: a for a in doc["assets"]}
            self.assertEqual(by_id["1:1"]["file"], by_id["1:2"]["file"])
            self.assertEqual(by_id["1:1"]["file"], by_id["1:3"]["file"])
            self.assertNotEqual(by_id["1:1"]["file"], by_id["1:4"]["file"])
            self.assertEqual(by_id["1:2"].get("dedupBy"), "identity")
            self.assertEqual(by_id["1:3"].get("dedupBy"), "shape")
            self.assertTrue(by_id["1:2"]["reused"])
            self.assertTrue(by_id["1:3"]["reused"])
            self.assertFalse(by_id["1:4"]["reused"])
            self.assertEqual(by_id["1:1"]["identitySha256"], by_id["1:2"]["identitySha256"])


class TestReferenceBackground(unittest.TestCase):
    def test_parse_css_color_supports_hex_and_rgba(self):
        self.assertEqual(pixels.parse_css_color("#1a0a0c"), (0x1A, 0x0A, 0x0C, 255))
        self.assertEqual(pixels.parse_css_color("#abc"), (0xAA, 0xBB, 0xCC, 255))
        self.assertEqual(pixels.parse_css_color("rgba(16, 16, 16, 0.5)"), (16, 16, 16, 128))
        self.assertIsNone(pixels.parse_css_color("not-a-color"))

    def test_resolve_reference_background_priority_and_transparent_warning(self):
        # 1. Explicit wins over backdrop and node
        bg, src, warn = pixels.resolve_reference_background("#101010", "rgb(20, 20, 20)", "rgb(30, 30, 30)", True)
        self.assertEqual((bg, src, warn), ((16, 16, 16, 255), "explicit", None))

        # 2. Backdrop wins over node (important for rounded modal corners over dark page)
        bg, src, warn = pixels.resolve_reference_background(None, "rgb(18, 12, 14)", "rgb(60, 20, 20)", True)
        self.assertEqual((bg, src, warn), ((18, 12, 14, 255), "backdrop", None))

        # 3. Transparent ref with no detected backdrop emits QA_REFERENCE_TRANSPARENT
        bg, src, warn = pixels.resolve_reference_background(None, "rgba(0, 0, 0, 0)", "rgba(0, 0, 0, 0)", True)
        self.assertEqual((bg, src), ((255, 255, 255, 255), "default"))
        self.assertIsNotNone(warn)
        self.assertTrue(warn.startswith("QA_REFERENCE_TRANSPARENT:"))

        # 4. Opaque ref emits no warning even on default fallback
        bg, src, warn = pixels.resolve_reference_background(None, None, None, False)
        self.assertIsNone(warn)

    def test_transparent_reference_composited_on_dark_backdrop_yields_zero_diff(self):
        # Transparent 40x40 canvas with a 20x20 gold square in the center
        ref = Image.new("RGBA", (40, 40), (0, 0, 0, 0))
        for y in range(10, 30):
            for x in range(10, 30):
                ref.putpixel((x, y), (255, 210, 100, 255))
        self.assertTrue(pixels.has_transparency(ref))

        dark = (18, 12, 14, 255)
        actual = pixels.flatten(ref, dark)
        # Flattening onto white (old bug) produces high changedPixelRatio
        bad = pixels.metrics(pixels.flatten(ref, (255, 255, 255, 255)), actual)
        self.assertGreater(bad["changedPixelRatio"], 0.70)
        # Flattening onto dark backdrop produces 0 diff
        good = pixels.metrics(pixels.flatten(ref, dark), actual)
        self.assertEqual(good["changedPixelRatio"], 0.0)
        self.assertEqual(good["fidelity"], 1.0)


class TestMeasureCliP0Flags(unittest.TestCase):
    def test_parse_args_dismiss_and_ref_bg(self):
        args = measure.parse_args([
            "--design", ".design-to-code/x",
            "--url", "http://localhost:5173",
            "--dismiss", ".promo-close",
            "--dismiss", "text=我知道了",
            "--ref-bg", "#120c0e",
        ])
        self.assertEqual(args.dismiss, [".promo-close", "text=我知道了"])
        self.assertEqual(args.ref_bg, "#120c0e")

    def test_batch_case_merges_dismiss_and_ref_bg(self):
        base = measure.parse_args([
            "--batch", "[]",
            "--url", "http://localhost:5173",
            "--dismiss", ".global-banner-close",
            "--ref-bg", "#111111",
        ])
        ns = measure._case_namespace({
            "design": ".design-to-code/a",
            "dismiss": [".modal-agree"],
            "referenceBackground": "#222222",
        }, base)
        self.assertEqual(ns.dismiss, [".global-banner-close", ".modal-agree"])
        self.assertEqual(ns.ref_bg, "#222222")

    def test_invalid_ref_bg_raises_skill_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            ddir = root / ".design-to-code" / "abc_1-0"
            ddir.mkdir(parents=True)
            (ddir / "design.json").write_text(json.dumps({
                "meta": {"fileKey": "abc", "referenceScale": 2},
                "roots": [{"id": "1:0", "name": "Root", "type": "FRAME",
                           "layout": {"absoluteBoundingBox": {"x": 0, "y": 0, "width": 100, "height": 100}},
                           "children": []}],
            }), encoding="utf-8")
            Image.new("RGBA", (200, 200), (0, 0, 0, 0)).save(ddir / "reference.png")
            args = measure.parse_args([
                "--design", str(ddir),
                "--url", "http://localhost:5173",
                "--ref-bg", "not-a-color",
                "--project", str(root),
            ])
            with self.assertRaises(SkillError) as ctx:
                measure.prepare_figma_task(args, root)
            self.assertEqual(ctx.exception.code, "ARGUMENT_INVALID")


if __name__ == "__main__":
    unittest.main()
