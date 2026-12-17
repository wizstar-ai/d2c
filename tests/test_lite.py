"""Tests for the lightweight d2c skill. Run: python -B -m unittest discover -s tests"""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

SKILL = Path(__file__).resolve().parents[1]
SCRIPTS = SKILL / "scripts"
EXAMPLE = SKILL / "examples" / "coupon-card"
sys.path.insert(0, str(SCRIPTS))

from PIL import Image, ImageDraw  # noqa: E402

import clean_markers  # noqa: E402
import detect_project  # noqa: E402
import export_assets  # noqa: E402
import figma_fetch  # noqa: E402
from lib import common, pixels, property_diff  # noqa: E402
from lib.common import SkillError  # noqa: E402
from lib.figma_api import FigmaClient  # noqa: E402
from lib.verdict import NOT_RESTORED, RESTORED, RESTORED_WITH_GAPS, conclude  # noqa: E402


def quiet(fn, *args, **kwargs):
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        code = fn(*args, **kwargs)
    return code, buffer.getvalue()


class TempProject(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="dr-test-")).resolve()

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def fetch_example(self, reference=True):
        argv = ["--from-json", str(EXAMPLE / "figma-nodes.json"), "--project", str(self.root)]
        argv += ["--reference", str(EXAMPLE / "reference.png")] if reference else ["--no-reference"]
        code, out = quiet(figma_fetch.main, argv)
        self.assertEqual(code, 0)
        return self.root / ".d2c" / "EXAMPLEcoupon_1-1", json.loads(out)


class FigmaUrlTest(unittest.TestCase):
    def test_design_url_with_node(self):
        self.assertEqual(common.parse_figma_url("https://www.figma.com/design/AbC123/Shop?node-id=12-345&t=x"),
                         ("AbC123", "12:345"))

    def test_file_and_branch_urls(self):
        self.assertEqual(common.parse_figma_url("https://www.figma.com/file/KEY/x?node-id=1%3A2"), ("KEY", "1:2"))
        self.assertEqual(common.parse_figma_url("https://www.figma.com/design/MAIN/branch/BR/x?node-id=3-4"), ("BR", "3:4"))

    def test_rejects_non_figma(self):
        with self.assertRaises(SkillError) as ctx:
            common.parse_figma_url("https://example.com/design/x")
        self.assertEqual(ctx.exception.code, "FIGMA_URL_INVALID")


class SafetyTest(TempProject):
    def test_inside_root_is_allowed(self):
        self.assertEqual(common.safe_path("src/a.svg", self.root), self.root / "src" / "a.svg")

    def test_outside_root_is_refused(self):
        for target in ("../escape.svg", "/etc/passwd"):
            with self.assertRaises(SkillError) as ctx:
                common.safe_path(target, self.root)
            self.assertEqual(ctx.exception.code, "UNSAFE_PATH")

    def test_protected_locations_are_refused(self):
        for target in (".git/config", "node_modules/x/index.js", ".env", ".env.local", "keys/server.pem"):
            with self.assertRaises(SkillError) as ctx:
                common.safe_path(target, self.root)
            self.assertEqual(ctx.exception.code, "PROTECTED_PATH", target)

    def test_symlink_escape_is_refused(self):
        outside = Path(tempfile.mkdtemp(prefix="dr-outside-"))
        try:
            (self.root / "link").symlink_to(outside, target_is_directory=True)
            with self.assertRaises(SkillError) as ctx:
                common.safe_path("link/file.svg", self.root)
            self.assertEqual(ctx.exception.code, "UNSAFE_PATH")
        finally:
            shutil.rmtree(outside, ignore_errors=True)

    def test_token_is_redacted(self):
        with mock.patch.dict(os.environ, {"FIGMA_ACCESS_TOKEN": "figd_supersecretvalue123"}):
            text = common.redact("failed with figd_supersecretvalue123 and X-Figma-Token: abc")
        self.assertNotIn("supersecret", text)
        self.assertNotIn("abc", text)

    def test_missing_token_has_a_hint(self):
        with mock.patch.dict(os.environ, {}, clear=True), \
             mock.patch("lib.token_store.read_store", return_value=None):
            with self.assertRaises(SkillError) as ctx:
                common.get_token()
        self.assertEqual(ctx.exception.code, "FIGMA_TOKEN_MISSING")
        self.assertIn("Settings", ctx.exception.hint)


class FigmaClientTest(TempProject):
    def transport(self, responses):
        calls = []

        def fake(url, headers, max_bytes=None):
            calls.append((url, headers))
            return responses.pop(0)
        return fake, calls

    def test_retries_rate_limit_then_caches(self):
        fake, calls = self.transport([(429, {"Retry-After": "1"}, b""), (200, {}, b'{"nodes": {}}')])
        client = FigmaClient("tok", cache_dir=self.root / "cache", transport=fake)
        with mock.patch("lib.figma_api.time.sleep") as sleep:
            self.assertEqual(client.nodes("KEY", ["1:2"]), {"nodes": {}})
            sleep.assert_called_once_with(1.0)
        self.assertEqual(client.nodes("KEY", ["1:2"]), {"nodes": {}})
        self.assertEqual((len(calls), client.cache_hits), (2, 1))
        self.assertEqual(calls[0][1]["X-Figma-Token"], "tok")
        self.assertNotIn("tok", calls[0][0])

    def test_forbidden_is_explained_without_token(self):
        fake, _ = self.transport([(403, {}, b'{"err":"Invalid token"}')])
        client = FigmaClient("figd_secret_token_value", transport=fake)
        with mock.patch.dict(os.environ, {"FIGMA_ACCESS_TOKEN": "figd_secret_token_value"}):
            with self.assertRaises(SkillError) as ctx:
                client.nodes("KEY", ["1:2"])
        self.assertEqual(ctx.exception.code, "FIGMA_FORBIDDEN")
        self.assertNotIn("figd_secret", ctx.exception.message)

    def test_file_and_shallow_nodes_pass_depth(self):
        fake, calls = self.transport([(200, {}, b'{"document":{}}'), (200, {}, b'{"nodes":{}}')])
        client = FigmaClient("tok", transport=fake)
        client.file("KEY", depth=2)
        client.nodes("KEY", ["1:2", "1:3"], depth=2)
        self.assertIn("/files/KEY?depth=2", calls[0][0])
        self.assertIn("depth=2", calls[1][0])

    def test_giant_single_node_timeout_degrades_depth_4_2_1_and_reassembles_full_tree_and_components(self):
        from lib import design_ir
        requested_urls = []

        def route(url, headers, max_bytes=None):
            requested_urls.append(url)
            parsed = urllib.parse.urlparse(url)
            qs = urllib.parse.parse_qs(parsed.query)
            ids = (qs.get("ids") or [""])[0].split(",")
            depth = int(qs["depth"][0]) if "depth" in qs else None

            # Unbounded full-tree call times out; depth=4 is still too large (413)
            if ids == ["1:1"] and depth is None:
                return 504, {}, b"Gateway Timeout"
            if ids == ["1:1"] and depth == 4:
                return 413, {}, b"Payload Too Large"
            # depth=2 succeeds for root 1:1: exposes 1:2 (dist 1) -> 1:3 (dist 2 frontier),
            # leaf 1:20 (dist 2 RECTANGLE, must NOT be re-fetched), and hidden 1:99 (dist 2 FRAME, must NOT be expanded)
            if ids == ["1:1"] and depth == 2:
                doc = {
                    "name": "Landing",
                    "lastModified": "2026-12-14T10:00:00Z",
                    "version": "9",
                    "nodes": {
                        "1:1": {
                            "document": {
                                "id": "1:1", "name": "Giant Landing", "type": "FRAME", "visible": True,
                                "layoutMode": "VERTICAL", "itemSpacing": 24,
                                "absoluteBoundingBox": {"x": 0, "y": 0, "width": 1440, "height": 4800},
                                "children": [
                                    {
                                        "id": "1:2", "name": "Hero Wrapper", "type": "FRAME", "visible": True,
                                        "absoluteBoundingBox": {"x": 0, "y": 0, "width": 1440, "height": 900},
                                        "children": [
                                            {"id": "1:3", "name": "CTA Box", "type": "FRAME", "visible": True,
                                             "absoluteBoundingBox": {"x": 80, "y": 400, "width": 320, "height": 120}},
                                            {"id": "1:20", "name": "Divider", "type": "RECTANGLE", "visible": True,
                                             "absoluteBoundingBox": {"x": 80, "y": 560, "width": 1280, "height": 1},
                                             "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.9, "g": 0.9, "b": 0.9, "a": 1}}]},
                                            {"id": "1:99", "name": "Hidden Old Modal", "type": "FRAME", "visible": False,
                                             "absoluteBoundingBox": {"x": 0, "y": 0, "width": 600, "height": 400}},
                                        ],
                                    }
                                ],
                            },
                            "components": {},
                            "componentSets": {},
                        }
                    },
                }
                return 200, {}, json.dumps(doc).encode("utf-8")
            # Frontier fetch for 1:3 at depth=2: returns 1:3 -> 1:4 (INSTANCE, dist 1) -> 1:5 (TEXT, dist 2 leaf)
            if ids == ["1:3"] and depth == 2:
                sub = {
                    "nodes": {
                        "1:3": {
                            "document": {
                                "id": "1:3", "name": "CTA Box", "type": "FRAME", "visible": True,
                                "layoutMode": "HORIZONTAL",
                                "absoluteBoundingBox": {"x": 80, "y": 400, "width": 320, "height": 120},
                                "children": [
                                    {
                                        "id": "1:4", "name": "Primary Action", "type": "INSTANCE", "visible": True,
                                        "componentId": "comp-btn-primary",
                                        "absoluteBoundingBox": {"x": 80, "y": 420, "width": 180, "height": 48},
                                        "children": [
                                            {
                                                "id": "1:5", "name": "Label", "type": "TEXT", "visible": True,
                                                "characters": "Bottom CTA",
                                                "absoluteBoundingBox": {"x": 110, "y": 434, "width": 120, "height": 20},
                                                "style": {"fontFamily": "Inter", "fontSize": 16, "fontWeight": 600, "lineHeightPx": 20},
                                                "fills": [{"type": "SOLID", "visible": True, "color": {"r": 1, "g": 1, "b": 1, "a": 1}}],
                                            }
                                        ],
                                    }
                                ],
                            },
                            "components": {"comp-btn-primary": {"name": "Type=Primary, Size=Large", "componentSetId": "set-btn"}},
                            "componentSets": {"set-btn": {"name": "Button"}},
                        }
                    }
                }
                return 200, {}, json.dumps(sub).encode("utf-8")
            raise AssertionError(f"Unexpected request URL: {url}")

        client = FigmaClient("tok", cache_dir=self.root / "cache", transport=route)
        with mock.patch("lib.figma_api.time.sleep") as sleep:
            payload = client.nodes("KEY", ["1:1"])
            # Fast degrade should NOT waste 3 retries sleeping on the 504/413 oversized endpoints
            sleep.assert_not_called()

        self.assertEqual(client.layered_fallbacks, 1)
        ir = design_ir.build_ir(payload)
        all_nodes = {n["id"]: n for n in design_ir.walk(ir["roots"])}
        self.assertIn("1:5", all_nodes)
        self.assertEqual(all_nodes["1:5"]["characters"], "Bottom CTA")
        self.assertEqual((all_nodes["1:4"].get("component") or {}).get("componentSetName"), "Button")
        hidden_ids = {h["id"] for h in ir["metadata"]["hiddenNodesFiltered"]}
        self.assertIn("1:99", hidden_ids)
        # Re-fetching without refresh hits the assembled full-tree cache in 0 network calls
        before_calls = len(requested_urls)
        cached_payload = client.nodes("KEY", ["1:1"])
        self.assertEqual(len(requested_urls), before_calls)
        self.assertEqual(cached_payload["nodes"]["1:1"]["document"]["id"], "1:1")

    def test_multi_node_batch_timeout_splits_halves_and_isolates_oversized_node(self):
        def route(url, headers, max_bytes=None):
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
            ids = (qs.get("ids") or [""])[0].split(",")
            depth = int(qs["depth"][0]) if "depth" in qs else None

            # 4-node combined request times out
            if len(ids) > 2:
                return 504, {}, b"Gateway Timeout"
            # Second pair ["10:3", "10:4"] still times out because 10:4 is huge
            if ids == ["10:3", "10:4"] and depth is None:
                return 504, {}, b"Gateway Timeout"
            # Single 10:4 without depth also times out -> degrades to depth=4 and succeeds
            if ids == ["10:4"] and depth is None:
                return 0, {}, b"The read operation timed out"
            nodes_out = {
                nid: {"document": {
                    "id": nid, "name": f"Frame {nid}", "type": "FRAME", "visible": True,
                    "absoluteBoundingBox": {"x": 0, "y": 0, "width": 375, "height": 812},
                    "children": [],
                }}
                for nid in ids
            }
            return 200, {}, json.dumps({"name": "BatchApp", "nodes": nodes_out}).encode("utf-8")

        client = FigmaClient("tok", transport=route)
        with mock.patch("lib.figma_api.time.sleep"):
            merged = client.nodes("KEY", ["10:1", "10:2", "10:3", "10:4"])
        self.assertEqual(sorted(merged["nodes"].keys()), ["10:1", "10:2", "10:3", "10:4"])

    def test_true_network_outage_still_raises_unreachable_after_degrade_reaches_depth_1(self):
        def offline(url, headers, max_bytes=None):
            return 0, {}, b"urlopen error [Errno 8] nodename nor servname provided"

        client = FigmaClient("tok", transport=offline)
        with mock.patch("lib.figma_api.time.sleep"):
            with self.assertRaises(SkillError) as ctx:
                client.nodes("KEY", ["1:1"])
        self.assertEqual(ctx.exception.code, "FIGMA_UNREACHABLE")

    def test_oversized_whole_file_index_degrades_to_depth_1_and_expands_canvases(self):
        def route(url, headers, max_bytes=None):
            parsed = urllib.parse.urlparse(url)
            qs = urllib.parse.parse_qs(parsed.query)
            if parsed.path == "/v1/files/BIGKEY":
                if qs.get("depth") == ["2"]:
                    return 504, {}, b"Gateway Timeout"
                if qs.get("depth") == ["1"]:
                    return 200, {}, json.dumps({
                        "name": "MegaFile",
                        "document": {"id": "0:0", "type": "DOCUMENT", "children": [
                            {"id": "0:1", "name": "Page A", "type": "CANVAS"},
                            {"id": "0:2", "name": "Page B", "type": "CANVAS"},
                        ]},
                    }).encode("utf-8")
            if parsed.path == "/v1/files/BIGKEY/nodes":
                return 200, {}, json.dumps({
                    "nodes": {
                        "0:1": {"document": {"id": "0:1", "name": "Page A", "type": "CANVAS", "children": [
                            {"id": "2:1", "name": "Home", "type": "FRAME",
                             "absoluteBoundingBox": {"x": 0, "y": 0, "width": 1440, "height": 900}},
                        ]}},
                        "0:2": {"document": {"id": "0:2", "name": "Page B", "type": "CANVAS", "children": [
                            {"id": "3:1", "name": "Detail", "type": "FRAME",
                             "absoluteBoundingBox": {"x": 0, "y": 0, "width": 375, "height": 812}},
                        ]}},
                    }
                }).encode("utf-8")
            raise AssertionError(f"Unexpected URL: {url}")

        client = FigmaClient("tok", transport=route)
        with mock.patch("lib.figma_api.time.sleep"):
            doc = client.file("BIGKEY", depth=2)
        pages = doc["document"]["children"]
        self.assertEqual(len(pages), 2)
        self.assertEqual(pages[0]["children"][0]["id"], "2:1")
        self.assertEqual(pages[1]["children"][0]["id"], "3:1")

    def test_oversized_reference_png_falls_back_from_2x_to_1x_and_updates_design_meta(self):
        png_bytes = b"\x89PNG\r\n\x1a\nfake"

        def route(url, headers, max_bytes=None):
            parsed = urllib.parse.urlparse(url)
            qs = urllib.parse.parse_qs(parsed.query)
            if parsed.path == "/v1/files/TALL/nodes":
                return 200, {}, json.dumps({
                    "name": "TallLanding",
                    "nodes": {"9:1": {"document": {
                        "id": "9:1", "name": "Tall Page", "type": "FRAME", "visible": True,
                        "absoluteBoundingBox": {"x": 0, "y": 0, "width": 1440, "height": 9600},
                        "children": [],
                    }}},
                }).encode("utf-8")
            if parsed.path == "/v1/images/TALL":
                if qs.get("scale") == ["2"]:
                    return 400, {}, b'{"err":"Image dimensions exceed maximum allowed size"}'
                if qs.get("scale") == ["1"]:
                    return 200, {}, json.dumps({"images": {"9:1": "https://s3.figma.test/ref1x.png"}}).encode("utf-8")
            if url == "https://s3.figma.test/ref1x.png":
                return 200, {}, png_bytes
            raise AssertionError(f"Unexpected URL: {url}")

        client = FigmaClient("tok", transport=route)
        code, out = quiet(figma_fetch.main, [
            "https://www.figma.com/design/TALL/Landing?node-id=9-1", "--project", str(self.root),
        ], client=client)
        self.assertEqual(code, 0)
        summary = json.loads(out)
        self.assertTrue(summary["reference"])
        self.assertEqual(summary.get("layeredFallbacks"), 1)
        ddir = self.root / summary["designDir"]
        design_doc = json.loads((ddir / "design.json").read_text(encoding="utf-8"))
        self.assertEqual(design_doc["meta"]["referenceScale"], 1)


class DesignCompileTest(TempProject):
    def test_offline_fetch_writes_all_outputs(self):
        design_dir, summary = self.fetch_example()
        for name in ("design.json", "outline.txt", "palette.json", "graphics.json", "reference.png"):
            self.assertTrue((design_dir / name).exists(), name)
        self.assertEqual(summary["size"], {"width": 360, "height": 154})
        self.assertEqual(summary["hiddenNodesSkipped"], 1)
        self.assertEqual(summary["texts"], 3)

    def test_outline_carries_layout_and_values(self):
        design_dir, _ = self.fetch_example(reference=False)
        outline = (design_dir / "outline.txt").read_text(encoding="utf-8")
        self.assertIn("flex-direction: column", outline)
        self.assertIn("gap: 12px", outline)
        self.assertIn('text="限时优惠券"', outline)
        self.assertIn("border-radius: 6px", outline)
        self.assertNotIn("Hidden badge", outline)
        self.assertRegex(outline, r'#1:7 INSTANCE "icon/arrow-right" box=\[120,106,16,16\] graphic')

    def test_icon_is_a_graphic_and_button_is_not(self):
        design_dir, _ = self.fetch_example(reference=False)
        graphics = json.loads((design_dir / "graphics.json").read_text())["graphics"]
        self.assertEqual([g["nodeId"] for g in graphics], ["1:7"])
        self.assertEqual(graphics[0]["format"], "svg")

    def test_css_shapes_keep_measured_boxes_and_complex_icons(self):
        box = {"x": 2, "y": 1, "width": 37, "height": 37}
        paint = {"type": "SOLID", "color": {"r": .2, "g": .5, "b": .3, "a": 1}}
        circle = {"name": "Ellipse 1", "type": "ELLIPSE", "fills": [paint],
                  "arcData": {"startingAngle": 0, "endingAngle": 6.28318548, "innerRadius": 0},
                  "absoluteBoundingBox": box}
        line = {"type": "LINE", "name": "Line", "strokes": [paint], "strokeWeight": 1,
                "absoluteBoundingBox": {**box, "width": 185, "height": 0.0001}}
        children = [circle, line, {**line, "strokeDashes": [4, 4]}, {**line, "strokeCap": "ARROW_LINES"},
                    {**circle, "arcData": None}, {**circle, "name": "Icon/Status"},
                    {**circle, "arcData": {**circle["arcData"], "innerRadius": .5}},
                    {**circle, "arcData": {**circle["arcData"], "endingAngle": 2}},
                    {**circle, "effects": [{"type": "DROP_SHADOW", "radius": 2}]},
                    {**circle, "strokes": [paint]}, {**circle, "rotation": 1.2},
                    {**circle, "fills": [{"type": "GRADIENT_LINEAR"}]}]
        frame = {"id": "1:0", "name": "Options", "type": "FRAME", "layoutMode": "VERTICAL",
                 "absoluteBoundingBox": {**box, "width": 400, "height": 500},
                 "children": [dict(n, id=f"1:{i}") for i, n in enumerate(children, 1)]}
        folder, _ = figma_fetch.compile_node_bundle(self.root, "simple", "1:0", {"document": frame})
        listing = json.loads((folder / "graphics.json").read_text())
        self.assertEqual([s["nodeId"] for s in listing["cssShapes"]], ["1:1", "1:2"])
        self.assertEqual(listing["cssShapes"][0]["box"], [0, 0, 37, 37])
        self.assertEqual({s["nodeId"] for s in listing["graphics"]}, {f"1:{i}" for i in range(3, 13)})
        html = (folder / "skeleton.html").read_text()
        self.assertIn("border-radius: 50%", html)
        self.assertIn("border-top: 1px solid", html)
        self.assertNotIn('data-asset-node="1:1"', html)
        self.assertIn('data-figma-node="1:1"', html)

    def test_mask_and_icon_members_never_become_css_shapes(self):
        box = {"x": 0, "y": 0, "width": 30, "height": 30}
        circ = {"type": "ELLIPSE", "name": "dot", "absoluteBoundingBox": box,
                "arcData": {"startingAngle": 0, "endingAngle": 6.28318548, "innerRadius": 0},
                "fills": [{"type": "SOLID", "color": {"r": 0, "g": 0, "b": 0}}]}
        frame = {"id": "1:0", "name": "Page", "type": "FRAME", "layoutMode": "VERTICAL",
                 "absoluteBoundingBox": box, "children": [
                     dict(circ, id="1:1", isMask=True), dict(circ, id="1:2"),
                     {"name": "icon/status", "type": "FRAME", "id": "1:3",
                      "absoluteBoundingBox": box, "children": [dict(circ, id="1:4")]}]}
        folder, _ = figma_fetch.compile_node_bundle(self.root, "icon", "1:0", {"document": frame})
        listing = json.loads((folder / "graphics.json").read_text())
        self.assertFalse(listing.get("cssShapes"))
        self.assertEqual([s["nodeId"] for s in listing["graphics"]], ["1:1", "1:2", "1:3"])

    def test_palette_lists_design_values(self):
        design_dir, _ = self.fetch_example(reference=False)
        palette = json.loads((design_dir / "palette.json").read_text())
        self.assertIn("rgba(51,112,255,1)", [c["value"] for c in palette["colors"]])
        self.assertIn("20px", [t["fontSize"] for t in palette["textStyles"]])
        self.assertIn("12px", [r["value"] for r in palette["radii"]])

    def test_crop_image_transform_yields_css(self):
        from lib import design_ir, graphics, outline
        payload = {"nodes": {"1:1": {"document": {
            "id": "1:1", "name": "Photo", "type": "FRAME", "visible": True,
            "absoluteBoundingBox": {"x": 0, "y": 0, "width": 300, "height": 200},
            "fills": [{"type": "IMAGE", "visible": True, "imageRef": "img1", "scaleMode": "STRETCH",
                       "imageTransform": [[1.0, 0.0, 0.0], [0.0, 0.5, 0.1]]}],
        }}}}
        ir = design_ir.build_ir(payload)
        fills = graphics.image_fills(ir, set())
        self.assertEqual(len(fills), 1)
        self.assertEqual(fills[0]["cropCss"], {
            "position": "absolute", "left": "0px", "top": "-40px", "width": "300px", "height": "400px",
        })
        rendered = outline.render(ir)
        self.assertIn("crop={ position: absolute; left: 0px; top: -40px; width: 300px; height: 400px }", rendered)

    def test_rich_text_segments_in_ir_and_outline(self):
        from lib import design_ir, outline
        payload = {"nodes": {"1:1": {"document": {
            "id": "1:1", "name": "Rating", "type": "TEXT", "visible": True,
            "characters": "5.0 (332 reviews)",
            "absoluteBoundingBox": {"x": 0, "y": 0, "width": 100, "height": 18},
            "style": {"fontFamily": "Inter", "fontSize": 12, "fontWeight": 500, "lineHeightPx": 18},
            "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.0627, "g": 0.0627, "b": 0.0627, "a": 1}}],
            "characterStyleOverrides": [0, 0, 0, 0] + [6] * 13,
            "styleOverrideTable": {
                "6": {"fontSize": 10, "fontWeight": 400, "lineHeightPx": 15,
                      "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.5765, "g": 0.5765, "b": 0.5765, "a": 1}}]},
            },
        }}}}
        ir = design_ir.build_ir(payload)
        segments = ir["roots"][0]["typography"]["segments"]
        self.assertEqual([s["text"] for s in segments], ["5.0 ", "(332 reviews)"])
        self.assertEqual(segments[1]["fontSize"], 10)
        rendered = outline.render(ir)
        self.assertIn('segments=[', rendered)
        self.assertIn('"(332 reviews)"', rendered)
        self.assertIn("font-size: 10px", rendered)


class VerdictTest(unittest.TestCase):
    good = {"fidelity": 0.95, "changedPixelRatio": 0.05}

    def test_restored_needs_valid_numbers_and_nothing_unmeasured(self):
        self.assertEqual(conclude(True, [], self.good, [])["conclusion"], RESTORED)
        self.assertEqual(conclude(True, [], self.good, ["fonts"])["conclusion"], RESTORED_WITH_GAPS)

    def test_any_number_below_the_bar_is_not_restored(self):
        self.assertEqual(conclude(True, [], {"fidelity": 0.89, "changedPixelRatio": 0.01}, [])["conclusion"], NOT_RESTORED)
        self.assertEqual(conclude(True, [], {"fidelity": 0.99, "changedPixelRatio": 0.11}, [])["conclusion"], NOT_RESTORED)

    def test_invalid_measurement_is_never_restored(self):
        result = conclude(False, ["blank"], {"fidelity": 1.0, "changedPixelRatio": 0.0}, [])
        self.assertEqual(result["conclusion"], NOT_RESTORED)
        self.assertIn("measurement invalid: blank", result["reasons"])

    def test_thresholds_are_the_agreed_values(self):
        self.assertEqual((pixels.FIDELITY_MINIMUM, pixels.CHANGED_PIXEL_RATIO_MAXIMUM, pixels.PIXEL_THRESHOLD),
                         (0.90, 0.10, 8))


class PixelTest(unittest.TestCase):
    def image(self, color=(255, 255, 255, 255), size=(40, 40)):
        return Image.new("RGBA", size, color)

    def test_identical_images(self):
        self.assertEqual(pixels.metrics(self.image(), self.image())["fidelity"], 1.0)

    def test_missing_icon_is_caught_by_ink(self):
        ref = self.image()
        ImageDraw.Draw(ref).rectangle([16, 16, 22, 22], fill=(50, 110, 255, 255))
        self.assertEqual(pixels.ink_change(ref, self.image(), (255, 255, 255, 255)), 1.0)
        self.assertEqual(pixels.ink_change(ref, ref.copy(), (255, 255, 255, 255)), 0.0)

    def test_missing_mark_on_solid_surface_inside_a_different_backdrop(self):
        item = {"nodeId": "1:3", "name": "Check", "box": [0, 0, 40, 40]}
        backdrop = (237, 240, 247, 255)
        for surface in ((255, 255, 255, 255), (30, 30, 30, 255)):
            with self.subTest(surface=surface):
                blank = self.image(surface)
                marked = blank.copy()
                ImageDraw.Draw(marked).line([(13, 19), (18, 24), (27, 15)], fill=(40, 150, 230, 255), width=2)
                missing = pixels.graphics(marked, blank, [item], 1, backdrop)[0]
                self.assertEqual(missing["status"], "differs")
                self.assertEqual(pixels.graphics(blank, blank, [item], 1, backdrop)[0]["status"], "ok")
                self.assertEqual(pixels.graphics(marked, marked, [item], 1, backdrop)[0]["status"], "ok")

    def test_subpixel_shifted_thin_icon_is_not_flagged(self):
        ref, got = self.image(), self.image()
        ImageDraw.Draw(ref).line([(10, 10), (30, 30)], fill=(76, 77, 220, 255), width=2)
        # 1 physical px shift (0.5 CSS px rounding at 2x) + minor antialias delta (12 levels)
        ImageDraw.Draw(got).line([(11, 10), (31, 30)], fill=(88, 85, 210, 255), width=2)
        self.assertLessEqual(pixels.ink_change(ref, got, (255, 255, 255, 255)), pixels.GRAPHIC_INK_CHANGED_MAXIMUM)

    def test_misplaced_icon_beyond_rounding_is_caught(self):
        ref, got = self.image(), self.image()
        ImageDraw.Draw(ref).line([(10, 10), (30, 30)], fill=(76, 77, 220, 255), width=2)
        ImageDraw.Draw(got).line([(16, 10), (36, 30)], fill=(76, 77, 220, 255), width=2)
        self.assertGreater(pixels.ink_change(ref, got, (255, 255, 255, 255)), pixels.GRAPHIC_INK_CHANGED_MAXIMUM)

    def test_align_pads_without_scaling(self):
        a, b, padded = pixels.align(self.image(size=(10, 10)), self.image(size=(10, 14)), (255, 255, 255, 255))
        self.assertTrue(padded)
        self.assertEqual(a.size, b.size)
        self.assertEqual(a.size, (10, 14))

    def test_blank_detection(self):
        self.assertTrue(pixels.is_blank(self.image()))
        img = self.image()
        img.putpixel((1, 1), (0, 0, 0, 255))
        self.assertFalse(pixels.is_blank(img))

    def test_exclusion_mask_does_not_dilute_unmasked_error_rate(self):
        ref = Image.new("RGBA", (100, 100), (20, 20, 20, 255))
        act = ref.copy()
        draw = ImageDraw.Draw(act)
        # Left half (50x100 = 5000 unmasked px) has 50x16 = 800 wrong px -> exactly 16.0% of unmasked area
        draw.rectangle([0, 0, 49, 15], fill=(220, 30, 30, 255))
        # Right half (50x100 = 5000 masked px) is 100% dynamic photo difference
        draw.rectangle([50, 0, 99, 99], fill=(40, 180, 240, 255))
        keep, coverage = pixels.exclusion_mask((100, 100), [(50, 0, 50, 100)])
        self.assertAlmostEqual(coverage, 0.5, places=4)
        res = pixels.metrics(ref, act, keep_mask=keep)
        # Must report 0.16 (16% of unmasked UI), NOT 0.08 diluted by the 50% mask!
        self.assertAlmostEqual(res["changedPixelRatio"], 0.16, places=4)

    def test_heatmap_suppresses_red_inside_masked_region(self):
        ref = Image.new("RGBA", (60, 40), (255, 255, 255, 255))
        act = ref.copy()
        draw = ImageDraw.Draw(act)
        draw.rectangle([0, 0, 19, 39], fill=(0, 0, 0, 255))   # unmasked error on left
        draw.rectangle([30, 0, 59, 39], fill=(0, 120, 255, 255))  # masked dynamic photo on right
        keep, _ = pixels.exclusion_mask((60, 40), [(30, 0, 30, 40)])
        heat = pixels.heatmap(ref, act, keep_mask=keep)
        self.assertEqual(heat.getpixel((5, 20)), (230, 30, 30))
        self.assertNotEqual(heat.getpixel((45, 20)), (230, 30, 30))


class PropertyDiffTest(TempProject):
    def test_marker_match_reports_the_exact_property(self):
        design_dir, _ = self.fetch_example(reference=False)
        design = json.loads((design_dir / "design.json").read_text())
        style = {"fontSize": "18px", "fontWeight": "600", "lineHeight": "28px", "color": "rgb(31, 35, 41)"}
        element = {"nodeId": "1:2", "text": "限时优惠券", "path": "h3", "style": style,
                   "bounds": {"x": 24, "y": 24, "width": 312, "height": 28}}
        report = property_diff.compare(design, "1:1", [element])
        found = [(d["nodeId"], d["property"], d["expected"], d["actual"], d["match"]) for d in report["differences"]]
        self.assertIn(("1:2", "fontSize", "20px", "18px", "node-id"), found)
        self.assertGreater(len(report["unmatched"]), 0)

    def test_full_text_override_does_not_false_positive(self):
        from lib import design_ir
        payload = {"nodes": {"1:1": {"document": {
            "id": "1:1", "name": "Root", "type": "FRAME", "visible": True,
            "absoluteBoundingBox": {"x": 0, "y": 0, "width": 327, "height": 36},
            "children": [{
                "id": "1:2", "name": "Bio", "type": "TEXT", "visible": True,
                "characters": "Dr. Carly Angel Read More",
                "absoluteBoundingBox": {"x": 0, "y": 0, "width": 327, "height": 36},
                "style": {"fontFamily": "Inter", "fontSize": 12, "fontWeight": 500, "lineHeightPx": 18},
                "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.5765, "g": 0.5765, "b": 0.5765, "a": 1}}],
                "characterStyleOverrides": [22] * 16 + [19] * 9,
                "styleOverrideTable": {
                    "22": {"fontWeight": 300},
                    "19": {"fontWeight": 300, "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.3, "g": 0.3, "b": 0.86, "a": 1}}]},
                },
            }],
        }}}}
        ir = design_ir.build_ir(payload)
        element = {"nodeId": "1:2", "text": "Dr.CarlyAngelReadMore", "path": "p",
                   "bounds": {"x": 0, "y": 0, "width": 327, "height": 36},
                   "style": {"fontSize": "12px", "fontWeight": "300", "lineHeight": "18px", "color": "rgb(147, 147, 147)"}}
        report = property_diff.compare(ir, "1:1", [element])
        self.assertEqual(report["differences"], [])


class FigmaIndexTest(TempProject):
    def sample_file_payload(self):
        return {
            "name": "Medical App",
            "lastModified": "2026-12-13T00:00:00Z",
            "version": "2",
            "document": {
                "id": "0:0", "name": "Document", "type": "DOCUMENT",
                "children": [
                    {
                        "id": "0:1", "name": "01 Appointment", "type": "CANVAS",
                        "children": [
                            {
                                "id": "10:1", "name": "Phase 1 Core", "type": "SECTION",
                                "children": [
                                    {
                                        "id": "10:2", "name": "Voice Call Detail", "type": "FRAME",
                                        "absoluteBoundingBox": {"x": 0, "y": 0, "width": 375, "height": 812},
                                        "children": [
                                            {"id": "10:3", "name": "Header", "type": "TEXT", "characters": "My Appointment"},
                                            {"id": "10:4", "name": "Doctor", "type": "FRAME", "children": [
                                                {"id": "10:5", "name": "Name", "type": "TEXT", "characters": "Dr. Jenny Wilson"}
                                            ]},
                                        ],
                                    },
                                    {
                                        "id": "10:9", "name": "Old Draft", "type": "FRAME", "visible": False,
                                        "absoluteBoundingBox": {"x": 500, "y": 0, "width": 375, "height": 812},
                                        "children": [],
                                    },
                                ],
                            },
                            {
                                "id": "10:20", "name": "Empty State Modal", "type": "FRAME",
                                "absoluteBoundingBox": {"x": 900, "y": 0, "width": 320, "height": 240},
                                "children": [{"id": "10:21", "name": "Tip", "type": "TEXT", "characters": "No appointments yet"}],
                            },
                        ],
                    }
                ],
            },
        }

    def test_whole_file_url_without_node_id_builds_catalog(self):
        import figma_index
        src = self.root / "file.json"
        src.write_text(json.dumps(self.sample_file_payload()), encoding="utf-8")
        code, out = quiet(figma_index.main, [
            "https://www.figma.com/design/MedFileKey/Medical-App",
            "--from-json", str(src), "--project", str(self.root),
        ])
        self.assertEqual(code, 0)
        summary = json.loads(out)
        self.assertEqual(summary["pages"], 1)
        self.assertEqual(summary["frames"], 2)
        self.assertEqual(summary["hiddenSkipped"], 1)
        index_txt = (self.root / summary["indexTxt"]).read_text(encoding="utf-8")
        self.assertIn('#0:1 "01 Appointment"', index_txt)
        self.assertIn('#10:1 "Phase 1 Core"', index_txt)
        self.assertIn('#10:2 "Voice Call Detail" 375x812', index_txt)
        self.assertIn("My Appointment", index_txt)
        self.assertIn('#10:20 "Empty State Modal" 320x240', index_txt)
        self.assertNotIn("Old Draft", index_txt)

    def test_section_auto_expansion_via_client(self):
        import figma_index
        # When depth=2 truncates a SECTION's children, figma_index expands sections automatically
        shallow_file = {
            "name": "Shop",
            "document": {"id": "0:0", "type": "DOCUMENT", "children": [
                {"id": "0:1", "name": "Home", "type": "CANVAS", "children": [
                    {"id": "20:1", "name": "Checkout Flow", "type": "SECTION"}
                ]}
            ]},
        }
        expanded_section = {
            "nodes": {"20:1": {"document": {
                "id": "20:1", "name": "Checkout Flow", "type": "SECTION",
                "children": [
                    {"id": "20:2", "name": "Coupon Popup", "type": "FRAME",
                     "absoluteBoundingBox": {"x": 0, "y": 0, "width": 360, "height": 420},
                     "children": [{"id": "20:3", "type": "TEXT", "name": "Title", "characters": "Claim Coupon"}]}
                ],
            }}}
        }

        class FakeIndexClient:
            def __init__(self):
                self.requests = 0
                self.cache_hits = 0

            def file(self, file_key, depth=2):
                self.requests += 1
                return shallow_file

            def nodes(self, file_key, ids, geometry=False, depth=None):
                self.requests += 1
                self.last_ids = list(ids)
                self.last_depth = depth
                return expanded_section

        client = FakeIndexClient()
        code, out = quiet(figma_index.main, [
            "https://www.figma.com/design/ShopKey/Shop",
            "--project", str(self.root),
        ], client=client)
        self.assertEqual(code, 0)
        summary = json.loads(out)
        self.assertEqual(client.last_ids, ["20:1"])
        self.assertEqual(summary["frames"], 1)
        index_txt = (self.root / summary["indexTxt"]).read_text(encoding="utf-8")
        self.assertIn('#20:2 "Coupon Popup" 360x420', index_txt)
        self.assertIn("Claim Coupon", index_txt)

    def test_node_drilldown_lists_subblocks_for_splitting(self):
        import figma_index
        nodes_payload = {"nodes": {"99:1": {"document": {
            "id": "99:1", "name": "Landing Page", "type": "FRAME",
            "absoluteBoundingBox": {"x": 0, "y": 0, "width": 1440, "height": 4200},
            "children": [
                {"id": "99:2", "name": "Hero Section", "type": "FRAME",
                 "absoluteBoundingBox": {"x": 0, "y": 0, "width": 1440, "height": 720},
                 "children": [{"id": "99:3", "type": "TEXT", "name": "H1", "characters": "Build Faster"}]},
                {"id": "99:4", "name": "Pricing Section", "type": "FRAME",
                 "absoluteBoundingBox": {"x": 0, "y": 720, "width": 1440, "height": 900},
                 "children": [{"id": "99:5", "type": "TEXT", "name": "H2", "characters": "Simple Pricing"}]},
            ],
        }}}}
        src = self.root / "nodes.json"
        src.write_text(json.dumps(nodes_payload), encoding="utf-8")
        code, out = quiet(figma_index.main, [
            "https://www.figma.com/design/LandKey/Landing?node-id=99-1",
            "--from-json", str(src), "--project", str(self.root),
        ])
        self.assertEqual(code, 0)
        summary = json.loads(out)
        index_txt = (self.root / summary["indexTxt"]).read_text(encoding="utf-8")
        self.assertIn('#99:2 "Hero Section" 1440x720', index_txt)
        self.assertIn('#99:4 "Pricing Section" 1440x900', index_txt)


class ExportAssetsTest(TempProject):
    class FakeClient:
        def __init__(self, payloads):
            self.payloads = payloads

        def images(self, file_key, ids, fmt="png", scale=2, absolute_bounds=True):
            return {node_id: f"https://render/{node_id}.{fmt}" for node_id in ids}

        def image_fills(self, file_key):
            return {}

        def download(self, url, target):
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(self.payloads[url.rsplit("/", 1)[1].split(".")[0]])
            return 1

    def test_identical_graphics_share_one_file(self):
        design_dir, _ = self.fetch_example(reference=False)
        listing = json.loads((design_dir / "graphics.json").read_text())
        listing["graphics"].append({**listing["graphics"][0], "nodeId": "1:99", "name": "icon/arrow-copy"})
        (design_dir / "graphics.json").write_text(json.dumps(listing))
        client = self.FakeClient({"1:7": b"<svg>a</svg>", "1:99": b"<svg>a</svg>"})
        code, out = quiet(export_assets.main, ["--design", str(design_dir), "--out", "src/assets/figma",
                                               "--project", str(self.root)], client=client)
        self.assertEqual(code, 0)
        result = json.loads(out)
        self.assertEqual((result["files"], result["nodes"], result["reused"]), (1, 2, 1))
        self.assertEqual(len(list((self.root / "src/assets/figma").iterdir())), 1)

    def test_output_outside_project_is_refused(self):
        design_dir, _ = self.fetch_example(reference=False)
        with self.assertRaises(SkillError) as ctx:
            quiet(export_assets.main, ["--design", str(design_dir), "--out", "../outside", "--project", str(self.root)],
                  client=self.FakeClient({}))
        self.assertEqual(ctx.exception.code, "UNSAFE_PATH")


class DetectProjectTest(TempProject):
    def test_react_antd_tailwind_project(self):
        (self.root / "package.json").write_text(json.dumps({
            "name": "shop", "scripts": {"dev": "vite"},
            "dependencies": {"react": "^19.0.0", "antd": "^6.0.0", "@ant-design/icons": "^6.0.0"},
            "devDependencies": {"vite": "^8.0.0", "tailwindcss": "^4.0.0"}}))
        (self.root / "pnpm-lock.yaml").write_text("")
        (self.root / "src/components").mkdir(parents=True)
        (self.root / "src/components/Button.tsx").write_text("export {}")
        (self.root / "src/styles.css").write_text(":root { --color-primary: #3370ff; --radius-md: 6px; }")
        code, _ = quiet(detect_project.main, [str(self.root)])
        self.assertEqual(code, 0)
        result = json.loads((self.root / ".d2c/project.json").read_text())
        self.assertEqual(result["framework"]["name"], "react")
        self.assertEqual([u["package"] for u in result["uiLibraries"]], ["antd"])
        self.assertEqual([i["package"] for i in result["iconLibraries"]], ["@ant-design/icons"])
        self.assertIn("Tailwind CSS", result["styling"])
        self.assertEqual(result["devCommand"], "pnpm run dev")
        self.assertIn("--color-primary", [v["name"] for v in result["cssVariables"]])
        self.assertIn("src/components/Button.tsx", result["componentFiles"])
        self.assertFalse(result["dependenciesInstalled"])

    def test_vue_project(self):
        (self.root / "package.json").write_text(json.dumps({"dependencies": {"vue": "^3.5.0", "element-plus": "^2.9.0"}}))
        quiet(detect_project.main, [str(self.root)])
        result = json.loads((self.root / ".d2c/project.json").read_text())
        self.assertEqual(result["framework"]["name"], "vue")
        self.assertEqual(result["uiLibraries"][0]["name"], "Element Plus")

    def test_scans_react_local_components_props_and_skips_noise(self):
        (self.root / "package.json").write_text(json.dumps({"dependencies": {"react": "^18.3.0"}}))
        modal_dir = self.root / "src/components/ModalLarge"
        modal_dir.mkdir(parents=True)
        (modal_dir / "ModalLarge.tsx").write_text(
            "export interface ModalLargeProps {\n"
            "  open?: boolean;\n"
            "  title: string;\n"
            "  badge?: { text: string; count: number };\n"
            "  onConfirm?: () => Promise<() => void>;\n"
            "  variant?: 'default' | 'rare';\n"
            "  onClose?: () => void;\n"
            "}\n"
            "export const ModalLarge = (props: ModalLargeProps) => null;\n",
            encoding="utf-8",
        )
        (modal_dir / "index.tsx").write_text(
            "export { ModalLarge } from './ModalLarge';\n"
            "export type { ModalLargeProps } from './ModalLarge';\n",
            encoding="utf-8",
        )
        (modal_dir / "types.d.ts").write_text("export type X = string;", encoding="utf-8")
        (modal_dir / "mock.ts").write_text("export const MOCK = 1;", encoding="utf-8")
        (modal_dir / "ModalLarge.test.tsx").write_text("test('x', () => {});", encoding="utf-8")
        code, stdout = quiet(detect_project.main, [str(self.root)])
        self.assertEqual(code, 0)
        brief = json.loads(stdout)
        self.assertIn("localComponents", brief)
        by_name = {c["name"]: c for c in brief["localComponents"]}
        self.assertIn("ModalLarge", by_name)
        self.assertEqual(by_name["ModalLarge"]["file"], "src/components/ModalLarge/index.tsx")
        self.assertEqual(
            by_name["ModalLarge"]["props"],
            ["open", "title", "badge", "onConfirm", "variant", "onClose"],
        )
        self.assertNotIn("mock", by_name)
        self.assertNotIn("types.d", by_name)

    def test_scans_vue_sfc_props_slots_and_monorepo_workspace_ui_package(self):
        # Monorepo root with packages/ui (@acme/ui) and apps/web
        (self.root / "package.json").write_text(json.dumps({"name": "mono-root", "private": True}))
        ui_pkg = self.root / "packages/ui"
        (ui_pkg / "src").mkdir(parents=True)
        (ui_pkg / "package.json").write_text(json.dumps({"name": "@acme/ui", "version": "1.0.0"}))
        (ui_pkg / "src/VipBadge.vue").write_text(
            "<script setup lang='ts'>\n"
            "defineProps<{ level: number; label?: string }>()\n"
            "</script>\n"
            "<template><div><slot /><slot name='icon' /></div></template>\n",
            encoding="utf-8",
        )
        web_pkg = self.root / "apps/web"
        (web_pkg / "src/components").mkdir(parents=True)
        (web_pkg / "package.json").write_text(json.dumps({
            "name": "web",
            "dependencies": {"vue": "^3.5.0", "@acme/ui": "workspace:*"},
        }))
        (web_pkg / "src/components/CouponCard.vue").write_text(
            "<script setup>\n"
            "const props = defineProps({ title: String, discount: Number })\n"
            "</script>\n"
            "<template><section><slot name=\"footer\"></slot></section></template>\n",
            encoding="utf-8",
        )
        code, stdout = quiet(detect_project.main, [str(self.root), "--package", "apps/web"])
        self.assertEqual(code, 0)
        brief = json.loads(stdout)
        ui_pkgs = [u["package"] for u in brief["uiLibraries"]]
        self.assertIn("@acme/ui", ui_pkgs)
        by_name = {c["name"]: c for c in brief["localComponents"]}
        self.assertIn("CouponCard", by_name)
        self.assertEqual(by_name["CouponCard"]["props"], ["title", "discount"])
        self.assertEqual(by_name["CouponCard"]["slots"], ["footer"])
        self.assertIn("VipBadge", by_name)
        self.assertEqual(by_name["VipBadge"]["package"], "@acme/ui")
        self.assertEqual(by_name["VipBadge"]["props"], ["level", "label"])
        self.assertEqual(by_name["VipBadge"]["slots"], ["default", "icon"])

    def test_detects_responsive_breakpoints_and_layout_shells(self):
        (self.root / "package.json").write_text(json.dumps({
            "dependencies": {"react": "^19.0.0"},
            "devDependencies": {"tailwindcss": "^3.4.0"},
        }))
        (self.root / "tailwind.config.ts").write_text(
            "export default { theme: { screens: { md: '768px', xl: '1440px' } } };\n",
            encoding="utf-8",
        )
        layouts = self.root / "src/layouts"
        layouts.mkdir(parents=True)
        (layouts / "BasicLayout.tsx").write_text("export const BasicLayout = ({ children }: any) => <main>{children}</main>;\n")
        (layouts / "BasicLayout.css").write_text(
            ".shell { min-width: 1200px; max-width: 1680px; }\n"
            "@media (max-width: 1280px) { .shell { padding: 12px; } }\n"
            "@media (min-width: 1920px) { .shell { padding: 32px; } }\n",
            encoding="utf-8",
        )
        code, stdout = quiet(detect_project.main, [str(self.root)])
        self.assertEqual(code, 0)
        brief = json.loads(stdout)
        self.assertIn("layoutAdaptation", brief)
        adapt = brief["layoutAdaptation"]
        self.assertTrue({768, 1280, 1440, 1920} <= set(adapt["breakpoints"]))
        shell_files = [s["file"] for s in adapt["layoutShells"]]
        self.assertIn("src/layouts/BasicLayout.tsx", shell_files)
        self.assertIn("src/layouts/BasicLayout.css", shell_files)
        css_shell = next(s for s in adapt["layoutShells"] if s["file"].endswith("BasicLayout.css"))
        self.assertEqual(css_shell.get("minWidth"), "1200px")
        self.assertEqual(css_shell.get("maxWidth"), "1680px")


class CleanMarkersTest(TempProject):
    def test_dry_run_then_apply(self):
        src = self.root / "src"
        src.mkdir()
        (src / "Card.tsx").write_text('<div className="a" data-figma-node="1:2"><b data-figma-node={"1:3"}>x</b></div>')
        (src / "Card.vue").write_text("<template><el-button data-figma-node='4:5' type=\"primary\">ok</el-button></template>")
        code, out = quiet(clean_markers.main, [str(self.root)])
        self.assertEqual(json.loads(out)["markers"], 3)
        self.assertIn("data-figma-node", (src / "Card.tsx").read_text())
        quiet(clean_markers.main, [str(self.root), "--apply"])
        self.assertEqual((src / "Card.tsx").read_text(), '<div className="a"><b>x</b></div>')
        self.assertEqual((src / "Card.vue").read_text(), '<template><el-button type="primary">ok</el-button></template>')


class ActionParseTest(unittest.TestCase):
    def test_preserves_interleaved_action_order_and_bracket_equals(self):
        import measure
        args = measure.parse_args([
            "--design", "d", "--url", "http://localhost:5173",
            "--click", "#open-modal",
            "--fill", 'input[data-role="promo"]=VIP=20',
            "--hover", ".submit-btn",
            "--click", ".submit-btn",
        ])
        self.assertEqual(args.actions, [
            {"type": "click", "selector": "#open-modal"},
            {"type": "fill", "selector": 'input[data-role="promo"]', "value": "VIP=20"},
            {"type": "hover", "selector": ".submit-btn"},
            {"type": "click", "selector": ".submit-btn"},
        ])

    def test_invalid_fill_spec_raises_skill_error(self):
        import measure
        with self.assertRaises(SkillError) as ctx:
            measure.parse_args(["--design", "d", "--url", "http://localhost:5173", "--fill", "input.no-equals"])
        self.assertEqual(ctx.exception.code, "ARGUMENT_INVALID")


class TasksLedgerTest(TempProject):
    def test_set_derives_pending_unmeasured_and_measured_states_automatically(self):
        import tasks
        # T1: already fetched and measured as RESTORED
        d1 = self.root / ".d2c" / "KeyA_1-1"
        (d1 / "measure" / "20261213-010000").mkdir(parents=True)
        (d1 / "design.json").write_text("{}", encoding="utf-8")
        (d1 / "measure" / "20261213-010000" / "report.json").write_text(json.dumps({
            "conclusion": "RESTORED",
            "visual": {"fidelity": 0.962, "changedPixelRatio": 0.021},
            "files": {"diff": ".d2c/KeyA_1-1/measure/20261213-010000/diff.png"},
        }), encoding="utf-8")
        # T2: fetched only, not measured yet
        d2 = self.root / ".d2c" / "KeyA_1-2"
        d2.mkdir(parents=True)
        (d2 / "design.json").write_text("{}", encoding="utf-8")
        # T3: not even fetched yet; T4: design missing in Figma

        code, _ = quiet(tasks.main, [
            "set", "--project", str(self.root),
            "--url", "https://www.figma.com/design/KeyA/Shop",
            "主页=1-1",
            "优惠券弹窗=1:2",
            "筛选抽屉=1:3",
            "网络异常空状态=MISSING",
        ])
        self.assertEqual(code, 0)

        code, out = quiet(tasks.main, ["summary", "--project", str(self.root), "--json"])
        self.assertEqual(code, 0)
        summary = json.loads(out)
        by_id = {t["id"]: t for t in summary["tasks"]}
        self.assertEqual(by_id["T1"]["state"], "RESTORED")
        self.assertEqual(by_id["T1"]["fidelity"], 0.962)
        self.assertEqual(by_id["T2"]["state"], "UNMEASURED")
        self.assertEqual(by_id["T3"]["state"], "PENDING")
        self.assertEqual(by_id["T4"]["state"], "DESIGN_MISSING")
        self.assertEqual(summary["nextTask"], "T2")

        # Markdown table output also exits 0 even with UNMEASURED / PENDING items
        code, table = quiet(tasks.main, ["summary", "--project", str(self.root)])
        self.assertEqual(code, 0)
        self.assertIn("UNMEASURED", table)
        self.assertIn("RESTORED", table)

    def test_add_skip_and_full_url_items(self):
        import tasks
        quiet(tasks.main, [
            "set", "--project", str(self.root),
            "T1: 主页=https://www.figma.com/design/UrlKey/App?node-id=9-8",
        ])
        quiet(tasks.main, [
            "add", "--project", str(self.root), "--file-key", "UrlKey",
            "取消弹窗=9-9",
        ])
        quiet(tasks.main, ["skip", "T2", "--reason", "用户确认二期实现", "--project", str(self.root)])
        code, out = quiet(tasks.main, ["summary", "--project", str(self.root), "--json"])
        self.assertEqual(code, 0)
        summary = json.loads(out)
        self.assertEqual([t["id"] for t in summary["tasks"]], ["T1", "T2"])
        self.assertEqual(summary["tasks"][0]["fileKey"], "UrlKey")
        self.assertEqual(summary["tasks"][0]["nodeId"], "9:8")
        self.assertEqual(summary["tasks"][0]["title"], "主页")
        self.assertEqual(summary["tasks"][1]["state"], "SKIPPED")
        self.assertEqual(summary["tasks"][1]["skipReason"], "用户确认二期实现")

    def test_summary_without_tasks_file_exits_zero(self):
        import tasks
        code, out = quiet(tasks.main, ["--project", str(self.root)])
        self.assertEqual(code, 0)
        self.assertIn("No tasks", out)

    def test_wave_parallelism_groups_disjoint_scopes_and_defers_dependents(self):
        import os as _os
        import tasks
        code, _ = quiet(tasks.main, [
            "set", "--project", str(self.root), "--url", "https://www.figma.com/design/KeyW/Shop",
            "公共导航壳层=10:1@src/layouts,src/router",
            "商品列表页=10:2@src/pages/product-list^T1",
            "商品筛选抽屉=10:3@src/pages/product-list/FilterDrawer.tsx^T2",
            "订单中心页=10:4@src/pages/order-center^T1",
            "取消订单弹窗=10:5@src/pages/order-center/CancelModal.tsx^T4",
            "网络异常空状态=MISSING",
        ])
        self.assertEqual(code, 0)
        code, out = quiet(tasks.main, ["summary", "--project", str(self.root), "--json"])
        self.assertEqual(code, 0)
        s1 = json.loads(out)
        self.assertEqual(s1["waves"], [["T1"], ["T2", "T4"], ["T3", "T5"]])
        self.assertEqual(s1["readyWave"], {"wave": 1, "tasks": ["T1"], "parallelizable": False})

        # Complete T1 -> Wave 2 [T2, T4] unlocks as parallelizable!
        d1 = self.root / ".d2c" / "KeyW_10-1"
        (d1 / "measure" / "20261214-010000").mkdir(parents=True)
        (d1 / "design.json").write_text("{}", encoding="utf-8")
        rep_file = d1 / "measure" / "20261214-010000" / "report.json"
        rep_file.write_text(json.dumps({
            "conclusion": "RESTORED",
            "visual": {"fidelity": 0.98, "changedPixelRatio": 0.01},
        }), encoding="utf-8")
        # Modify a file inside T1's @scope AFTER report.json mtime to verify non-blocking stale detection
        shell_dir = self.root / "src/layouts"
        shell_dir.mkdir(parents=True)
        shell_file = shell_dir / "Shell.tsx"
        shell_file.write_text("export const Shell = () => null;\n", encoding="utf-8")
        rep_mtime = rep_file.stat().st_mtime
        _os.utime(shell_file, (rep_mtime + 10, rep_mtime + 10))

        code, out2 = quiet(tasks.main, ["summary", "--project", str(self.root), "--json"])
        self.assertEqual(code, 0)
        s2 = json.loads(out2)
        self.assertEqual(s2["readyWave"], {"wave": 2, "tasks": ["T2", "T4"], "parallelizable": True})
        by_id = {t["id"]: t for t in s2["tasks"]}
        self.assertTrue(by_id["T1"].get("stale"))

    def test_overlapping_or_missing_scopes_never_share_parallel_wave(self):
        import tasks
        quiet(tasks.main, [
            "set", "--project", str(self.root), "--file-key", "KeyO",
            "列表主页=10:2@src/pages/list",
            "列表筛选抽屉=10:3@src/pages/list/FilterDrawer.tsx",  # parent-child path overlap without ^T1!
            "未声明目录页面=10:4",                                  # no @scope -> conservative exclusive wave
        ])
        code, out = quiet(tasks.main, ["summary", "--project", str(self.root), "--json"])
        self.assertEqual(code, 0)
        s = json.loads(out)
        self.assertEqual(s["waves"], [["T1"], ["T2"], ["T3"]])
        self.assertFalse(s["readyWave"]["parallelizable"])

    def test_dependency_cycle_degrades_to_sequential_waves_without_failing(self):
        import tasks
        quiet(tasks.main, [
            "set", "--project", str(self.root), "--file-key", "KeyC",
            "页面A=10:1@src/pages/a^T2",
            "页面B=10:2@src/pages/b^T1,T99",
        ])
        code, out = quiet(tasks.main, ["summary", "--project", str(self.root), "--json"])
        self.assertEqual(code, 0)
        s = json.loads(out)
        self.assertEqual(s["waves"], [["T1"], ["T2"]])
        self.assertTrue(any("cycle" in w.lower() for w in s.get("warnings", [])))
        self.assertTrue(any("T99" in w for w in s.get("warnings", [])))

    def test_prefetch_batches_figma_api_calls_and_compiles_all_pending_bundles(self):
        import tasks
        quiet(tasks.main, [
            "set", "--project", str(self.root), "--file-key", "KeyP",
            "首页=1:1@src/pages/home",
            "详情=1:2@src/pages/detail^T1",
            "弹窗=1:3@src/pages/detail/Modal.tsx^T2",
            "缺稿=MISSING",
        ])

        class FakePrefetchClient:
            def __init__(self):
                self.nodes_calls = 0
                self.images_calls = 0
                self.download_calls = 0
                self.requests = 0
                self.cache_hits = 0

            def nodes(self, file_key, ids, geometry=False, depth=None):
                self.nodes_calls += 1
                return {
                    "name": "PrefetchShop",
                    "nodes": {
                        nid: {"document": {
                            "id": nid, "name": f"Frame {nid}", "type": "FRAME", "visible": True,
                            "absoluteBoundingBox": {"x": 0, "y": 0, "width": 320, "height": 200},
                            "fills": [{"type": "SOLID", "visible": True, "color": {"r": 1, "g": 1, "b": 1, "a": 1}}],
                            "children": [{
                                "id": f"{nid}0", "name": "H1", "type": "TEXT", "visible": True,
                                "characters": f"Hello {nid}",
                                "absoluteBoundingBox": {"x": 16, "y": 16, "width": 120, "height": 24},
                                "style": {"fontFamily": "Inter", "fontSize": 18, "fontWeight": 600, "lineHeightPx": 24},
                                "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.1, "g": 0.1, "b": 0.1, "a": 1}}],
                            }],
                        }}
                        for nid in ids
                    },
                }

            def images(self, file_key, ids, fmt="png", scale=2, absolute_bounds=True):
                self.images_calls += 1
                return {nid: f"https://cdn.fake/{nid}.png" for nid in ids}

            def download(self, url, target):
                self.download_calls += 1
                img = Image.new("RGBA", (640, 400), (255, 255, 255, 255))
                target.parent.mkdir(parents=True, exist_ok=True)
                img.save(target)
                return target.stat().st_size

        fake = FakePrefetchClient()
        code, out = quiet(tasks.main, ["prefetch", "--project", str(self.root), "--workers", "3"], client=fake)
        self.assertEqual(code, 0)
        res = json.loads(out)
        self.assertEqual(res["prefetched"], 3)
        self.assertEqual(res["failed"], [])
        self.assertEqual(fake.nodes_calls, 1)
        self.assertEqual(fake.images_calls, 1)
        self.assertEqual(fake.download_calls, 3)

        for slug_id in ("1-1", "1-2", "1-3"):
            ddir = self.root / ".d2c" / f"KeyP_{slug_id}"
            self.assertTrue((ddir / "design.json").is_file())
            self.assertTrue((ddir / "skeleton.html").is_file())
            self.assertTrue((ddir / "reference.png").is_file())

        _, sum_out = quiet(tasks.main, ["summary", "--project", str(self.root), "--json"])
        states = {t["id"]: t["state"] for t in json.loads(sum_out)["tasks"]}
        self.assertEqual(states, {"T1": "UNMEASURED", "T2": "UNMEASURED", "T3": "UNMEASURED", "T4": "DESIGN_MISSING"})


class WeakModelGuardrailsTest(TempProject):
    def blind_box_like_payload(self):
        # Simulates the failure modes from the real Christmas blind-box task:
        # 1) Root has NO Auto Layout and children are in reverse Figma layer order (bottom action before top header);
        # 2) Large LAYER_BLUR (radius=200) ambient glow ellipse;
        # 3) Two side-by-side panels (left 536px, right 736px) where right panel has a 5x2 freeform card grid;
        # 4) A snow-cap decorative overlay sitting on top of the Generate button.
        cards = []
        for idx in range(10):
            col, row = idx % 5, idx // 5
            cards.append({
                "id": f"20:{100 + idx}", "name": f"Card {idx + 1:02d}", "type": "FRAME", "visible": True,
                "absoluteBoundingBox": {"x": 584 + col * 145, "y": 130 + row * 212, "width": 133, "height": 200},
                "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.35, "g": 0.12, "b": 0.10, "a": 1}}],
                "cornerRadius": 12,
                "children": [{
                    "id": f"20:{200 + idx}", "name": "Num", "type": "TEXT", "visible": True,
                    "characters": f"{idx + 1:02d}",
                    "absoluteBoundingBox": {"x": 596 + col * 145, "y": 142 + row * 212, "width": 24, "height": 18},
                    "style": {"fontFamily": "Inter", "fontSize": 14, "fontWeight": 500, "lineHeightPx": 18},
                    "fills": [{"type": "SOLID", "visible": True, "color": {"r": 1, "g": 1, "b": 1, "a": 0.7}}],
                }],
            })
        return {
            "fileKey": "BLINDBOX",
            "nodes": {"20:1": {"document": {
                "id": "20:1", "name": "Mystery Box", "type": "FRAME", "visible": True,
                "absoluteBoundingBox": {"x": 0, "y": 0, "width": 1320, "height": 570},
                "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.12, "g": 0.04, "b": 0.04, "a": 1}}],
                "clipsContent": True,
                "children": [
                    # Reversed order: right panel & left panel placed BEFORE top title in raw layer list
                    {
                        "id": "20:30", "name": "Right Gallery", "type": "FRAME", "visible": True,
                        "absoluteBoundingBox": {"x": 560, "y": 80, "width": 736, "height": 466},
                        "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.22, "g": 0.08, "b": 0.07, "a": 1}}],
                        "cornerRadius": 16,
                        "children": cards,
                    },
                    {
                        "id": "20:10", "name": "Left Controls", "type": "FRAME", "visible": True,
                        "absoluteBoundingBox": {"x": 24, "y": 80, "width": 512, "height": 466},
                        "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.22, "g": 0.08, "b": 0.07, "a": 1}}],
                        "cornerRadius": 16,
                        "children": [
                            {
                                "id": "20:11", "name": "Generate Btn", "type": "FRAME", "visible": True,
                                "absoluteBoundingBox": {"x": 180, "y": 480, "width": 332, "height": 44},
                                "layoutMode": "HORIZONTAL", "primaryAxisAlignItems": "CENTER", "counterAxisAlignItems": "CENTER",
                                "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.98, "g": 0.82, "b": 0.45, "a": 1}}],
                                "cornerRadius": 22,
                                "children": [{
                                    "id": "20:12", "name": "Label", "type": "TEXT", "visible": True,
                                    "characters": "234 Generate",
                                    "absoluteBoundingBox": {"x": 280, "y": 492, "width": 110, "height": 20},
                                    "style": {"fontFamily": "Inter", "fontSize": 15, "fontWeight": 600, "lineHeightPx": 20},
                                    "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.26, "g": 0.13, "b": 0.04, "a": 1}}],
                                }],
                            },
                            {
                                # Snow overlay overlapping top edge of Generate button
                                "id": "20:13", "name": "Snow Cap", "type": "RECTANGLE", "visible": True,
                                "absoluteBoundingBox": {"x": 184, "y": 472, "width": 120, "height": 16},
                                "fills": [{"type": "SOLID", "visible": True, "color": {"r": 1, "g": 1, "b": 1, "a": 1}}],
                                "cornerRadius": 8,
                            },
                        ],
                    },
                    {
                        "id": "20:2", "name": "Top Title", "type": "TEXT", "visible": True,
                        "characters": "Santa's Mystery Box",
                        "absoluteBoundingBox": {"x": 24, "y": 24, "width": 480, "height": 32},
                        "style": {"fontFamily": "Inter", "fontSize": 24, "fontWeight": 700, "lineHeightPx": 32},
                        "fills": [{"type": "SOLID", "visible": True, "color": {"r": 1, "g": 0.92, "b": 0.7, "a": 1}}],
                    },
                    {
                        "id": "20:3", "name": "Ambient Glow", "type": "ELLIPSE", "visible": True,
                        "absoluteBoundingBox": {"x": 420, "y": -40, "width": 360, "height": 320},
                        "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.75, "g": 0.15, "b": 0.12, "a": 0.45}}],
                        "effects": [{"type": "LAYER_BLUR", "visible": True, "radius": 200}],
                    },
                ],
            }}},
        }

    def _fetch_blind_box(self):
        src = self.root / "blind.json"
        src.write_text(json.dumps(self.blind_box_like_payload()), encoding="utf-8")
        code, out = quiet(figma_fetch.main, ["--from-json", str(src), "--no-reference", "--project", str(self.root)])
        self.assertEqual(code, 0)
        return self.root / ".d2c" / "BLINDBOX_20-1", json.loads(out)

    def test_ambient_blur_ellipse_stays_css_not_cropped_svg_graphic(self):
        ddir, _ = self._fetch_blind_box()
        graphics = json.loads((ddir / "graphics.json").read_text(encoding="utf-8"))["graphics"]
        self.assertNotIn("20:3", [g["nodeId"] for g in graphics])
        outline_txt = (ddir / "outline.txt").read_text(encoding="utf-8")
        # Figma LAYER_BLUR radius=200 maps to CSS Gaussian sigma=100px
        self.assertIn("filter: blur(100px)", outline_txt)
        self.assertIn("border-radius: 50%", outline_txt)

    def test_freeform_reorders_layers_infers_5x2_grid_and_keeps_overlay_coords(self):
        ddir, _ = self._fetch_blind_box()
        outline_txt = (ddir / "outline.txt").read_text(encoding="utf-8")
        # Visual order: Top Title (y=24) appears BEFORE Left Controls / Right Gallery (y=80)
        self.assertLess(outline_txt.index('#20:2 TEXT "Top Title"'), outline_txt.index('#20:10 FRAME "Left Controls"'))
        # 5x2 card gallery inferred as a responsive 5-column CSS grid
        self.assertIn("grid-template-columns: repeat(5, minmax(0, 1fr))", outline_txt)
        # Snow Cap overlay keeps its parent-relative absolute position
        self.assertRegex(outline_txt, r'#20:13 RECTANGLE "Snow Cap".*position: absolute')

    def test_skeleton_html_carries_markers_widths_and_grid(self):
        ddir, _ = self._fetch_blind_box()
        skel = (ddir / "skeleton.html").read_text(encoding="utf-8")
        self.assertIn('data-figma-node="20:1"', skel)
        self.assertIn('data-figma-node="20:10"', skel)
        self.assertIn('data-figma-node="20:30"', skel)
        self.assertRegex(skel, r"flex:\s*512\s+1\s+0%|width:\s*512px")
        self.assertRegex(skel, r"flex:\s*736\s+1\s+0%|width:\s*736px")
        self.assertIn("repeat(5, minmax(0, 1fr))", skel)
        self.assertIn("234 Generate", skel)

    def test_major_container_width_error_ranks_above_text_fontsize(self):
        ddir, _ = self._fetch_blind_box()
        design = json.loads((ddir / "design.json").read_text(encoding="utf-8"))
        # Left panel rendered 260px too wide (772 instead of 512), while title fontSize is off by 2px
        descendants = [
            {"nodeId": "20:2", "text": "Santa'sMysteryBox", "path": "h1",
             "bounds": {"x": 24, "y": 24, "width": 480, "height": 32},
             "style": {"fontSize": "22px", "fontWeight": "700", "lineHeight": "32px", "color": "rgb(255, 235, 178)"}},
            {"nodeId": "20:10", "text": None, "path": "div.left",
             "bounds": {"x": 24, "y": 80, "width": 772, "height": 466},
             "style": {"backgroundColor": "rgb(56, 20, 18)", "borderRadius": "16px"}},
        ]
        report = property_diff.compare(design, "20:1", descendants)
        self.assertEqual(report["differences"][0]["nodeId"], "20:10")
        self.assertEqual(report["differences"][0]["property"], "width")

    def test_high_changed_pixels_emits_structural_warning_and_spatial_grid(self):
        import measure
        fake_report = {
            "conclusion": "NOT_RESTORED",
            "reasons": ["fidelity 0.854 < 0.9", "changed pixels 0.902 > 0.1"],
            "thresholds": {"fidelityMinimum": 0.9, "changedPixelRatioMaximum": 0.1, "pixelThreshold": 8},
            "visual": {"fidelity": 0.854, "changedPixelRatio": 0.902, "meanAbsoluteDiff": 0.12,
                       "spatialGrid3x3": [[0.2, 0.9, 0.8], [0.3, 0.95, 0.92], [0.1, 0.88, 0.91]]},
            "measurement": {"url": "http://localhost:8091/box", "viewport": {"width": 1440, "height": 900},
                            "dpr": 2.0, "rootSizeDelta": {"width": 0, "height": 40}},
            "blocks": [],
            "properties": {"differences": [], "matched": 20, "designItems": 60, "summary": [],
                           "unmatchedMajor": [{"nodeId": "20:30", "name": "Right Gallery", "size": "736x466"}]},
            "graphics": [],
            "issues": [],
            "prescriptions": ["Left/Right panel widths or columns likely mismatched"],
            "unmeasured": [],
            "delta": None,
            "files": {"diff": "d.png", "actual": "a.png", "reference": "r.png"},
        }
        rendered = measure.render(fake_report)
        self.assertIn("STRUCTURAL", rendered)
        self.assertIn("spatial diff (3x3)", rendered)
        self.assertIn("Right Gallery (20:30)", rendered)


class RealBlindBoxPostmortemGuardrailsTest(TempProject):
    def test_progressive_blur_does_not_emit_uniform_css_filter_blur(self):
        payload = {
            "fileKey": "PBLUR",
            "nodes": {"30:1": {"document": {
                "id": "30:1", "name": "Card", "type": "FRAME", "visible": True,
                "absoluteBoundingBox": {"x": 0, "y": 0, "width": 1320, "height": 570},
                "children": [{
                    "id": "30:2", "name": "元素 1", "type": "RECTANGLE", "visible": True,
                    "absoluteBoundingBox": {"x": 991, "y": -10, "width": 285, "height": 96},
                    "fills": [{"type": "IMAGE", "visible": True, "imageRef": "santa_ref", "scaleMode": "FILL"}],
                    "effects": [{
                        "type": "LAYER_BLUR", "visible": True, "blurType": "PROGRESSIVE",
                        "startRadius": 0.0, "radius": 32.0,
                    }],
                }],
            }}},
        }
        src = self.root / "pblur.json"
        src.write_text(json.dumps(payload), encoding="utf-8")
        code, _ = quiet(figma_fetch.main, ["--from-json", str(src), "--no-reference", "--project", str(self.root)])
        self.assertEqual(code, 0)
        ddir = self.root / ".d2c" / "PBLUR_30-1"
        self.assertNotIn("filter: blur(32px)", (ddir / "outline.txt").read_text(encoding="utf-8"))
        self.assertNotIn("filter: blur(32px)", (ddir / "skeleton.html").read_text(encoding="utf-8"))

    def test_right_and_bottom_single_edge_constraints_preserve_width_and_height(self):
        payload = {
            "fileKey": "CONSTR",
            "nodes": {"31:1": {"document": {
                "id": "31:1", "name": "Card", "type": "FRAME", "visible": True,
                "absoluteBoundingBox": {"x": 0, "y": 0, "width": 1320, "height": 570},
                "children": [
                    {
                        "id": "31:2", "name": "Snowflake", "type": "RECTANGLE", "visible": True,
                        "absoluteBoundingBox": {"x": 906, "y": 37, "width": 23, "height": 22},
                        "constraints": {"horizontal": "RIGHT", "vertical": "BOTTOM"},
                        "fills": [{"type": "IMAGE", "visible": True, "imageRef": "snow_ref", "scaleMode": "FILL"}],
                    },
                    {
                        "id": "31:3", "name": "Title", "type": "TEXT", "visible": True,
                        "characters": "Header",
                        "absoluteBoundingBox": {"x": 24, "y": 24, "width": 120, "height": 24},
                        "style": {"fontFamily": "Inter", "fontSize": 20, "fontWeight": 700, "lineHeightPx": 24},
                        "fills": [{"type": "SOLID", "visible": True, "color": {"r": 1, "g": 1, "b": 1, "a": 1}}],
                    },
                    {
                        "id": "31:4", "name": "Body", "type": "FRAME", "visible": True,
                        "absoluteBoundingBox": {"x": 20, "y": 80, "width": 1280, "height": 470},
                        "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.2, "g": 0.08, "b": 0.08, "a": 1}}],
                    },
                ],
            }}},
        }
        src = self.root / "constr.json"
        src.write_text(json.dumps(payload), encoding="utf-8")
        code, _ = quiet(figma_fetch.main, ["--from-json", str(src), "--no-reference", "--project", str(self.root)])
        self.assertEqual(code, 0)
        ddir = self.root / ".d2c" / "CONSTR_31-1"
        outline_txt = (ddir / "outline.txt").read_text(encoding="utf-8")
        self.assertRegex(outline_txt, r'#31:2 RECTANGLE "Snowflake".*width: 23px')
        self.assertRegex(outline_txt, r'#31:2 RECTANGLE "Snowflake".*height: 22px')
        self.assertRegex(outline_txt, r'#31:2 RECTANGLE "Snowflake".*right: 391px')
        self.assertRegex(outline_txt, r'#31:2 RECTANGLE "Snowflake".*bottom: 511px')

    def test_rotated_or_scaled_full_panel_background_stays_behind_content(self):
        payload = {
            "fileKey": "ROTBG",
            "nodes": {"32:1": {"document": {
                "id": "32:1", "name": "Right Panel", "type": "FRAME", "visible": True,
                "absoluteBoundingBox": {"x": 676, "y": 626, "width": 720, "height": 476},
                "children": [
                    {
                        "id": "32:2", "name": "Rectangle 346242383", "type": "VECTOR", "visible": True,
                        "rotation": 3.141592653589793,
                        "constraints": {"horizontal": "SCALE", "vertical": "SCALE"},
                        "absoluteBoundingBox": {"x": 676, "y": 626, "width": 720, "height": 477},
                        "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.27, "g": 0.12, "b": 0.11, "a": 0.2}}],
                    },
                    {
                        "id": "32:3", "name": "Cards Grid", "type": "FRAME", "visible": True,
                        "absoluteBoundingBox": {"x": 696, "y": 685, "width": 680, "height": 400},
                        "children": [{
                            "id": "32:4", "name": "01", "type": "TEXT", "visible": True, "characters": "01",
                            "absoluteBoundingBox": {"x": 709, "y": 695, "width": 20, "height": 19},
                            "style": {"fontFamily": "Inter", "fontSize": 16, "fontWeight": 400, "lineHeightPx": 19},
                            "fills": [{"type": "SOLID", "visible": True, "color": {"r": 1, "g": 1, "b": 1, "a": 1}}],
                        }],
                    },
                    {
                        "id": "32:5", "name": "Header Row", "type": "FRAME", "visible": True,
                        "absoluteBoundingBox": {"x": 696, "y": 640, "width": 684, "height": 30},
                        "children": [{
                            "id": "32:6", "name": "Gift gallery", "type": "TEXT", "visible": True, "characters": "Gift gallery",
                            "absoluteBoundingBox": {"x": 703, "y": 645, "width": 87, "height": 19},
                            "style": {"fontFamily": "Inter", "fontSize": 16, "fontWeight": 500, "lineHeightPx": 19},
                            "fills": [{"type": "SOLID", "visible": True, "color": {"r": 1, "g": 1, "b": 1, "a": 1}}],
                        }],
                    },
                ],
            }}},
        }
        src = self.root / "rotbg.json"
        src.write_text(json.dumps(payload), encoding="utf-8")
        code, _ = quiet(figma_fetch.main, ["--from-json", str(src), "--no-reference", "--project", str(self.root)])
        self.assertEqual(code, 0)
        ddir = self.root / ".d2c" / "ROTBG_32-1"
        skel = (ddir / "skeleton.html").read_text(encoding="utf-8")
        self.assertLess(skel.index('data-figma-node="32:2"'), skel.index('data-figma-node="32:5"'))
        self.assertLess(skel.index('data-figma-node="32:5"'), skel.index('data-figma-node="32:3"'))

    def test_export_assets_writes_compact_asset_manifest_txt_folding_duplicates(self):
        payload = {
            "fileKey": "MANIFEST",
            "nodes": {"33:1": {"document": {
                "id": "33:1", "name": "Gallery", "type": "FRAME", "visible": True,
                "absoluteBoundingBox": {"x": 0, "y": 0, "width": 400, "height": 200},
                "children": [
                    {
                        "id": "33:2", "name": "Star Icon", "type": "VECTOR", "visible": True,
                        "absoluteBoundingBox": {"x": 10, "y": 10, "width": 16, "height": 16},
                        "fills": [{"type": "SOLID", "visible": True, "color": {"r": 1, "g": 0.8, "b": 0.2, "a": 1}}],
                    },
                    {
                        "id": "33:3", "name": "树 1", "type": "RECTANGLE", "visible": True,
                        "absoluteBoundingBox": {"x": 40, "y": 10, "width": 100, "height": 140},
                        "fills": [{"type": "IMAGE", "visible": True, "imageRef": "tree_hash", "scaleMode": "FILL"}],
                    },
                    {
                        "id": "33:4", "name": "树 1", "type": "RECTANGLE", "visible": True,
                        "absoluteBoundingBox": {"x": 160, "y": 10, "width": 100, "height": 140},
                        "fills": [{"type": "IMAGE", "visible": True, "imageRef": "tree_hash", "scaleMode": "FILL"}],
                    },
                ],
            }}},
        }
        src = self.root / "man.json"
        src.write_text(json.dumps(payload), encoding="utf-8")
        quiet(figma_fetch.main, ["--from-json", str(src), "--no-reference", "--project", str(self.root)])
        ddir = self.root / ".d2c" / "MANIFEST_33-1"

        class FakeAssetClient:
            def images(self, file_key, ids, fmt="svg", scale=1, absolute_bounds=True):
                return {nid: f"https://fake/{nid}.{fmt}" for nid in ids}

            def image_fills(self, file_key):
                return {"tree_hash": "https://fake/tree.png"}

            def download(self, url, dest):
                dest.write_bytes(b"<svg/>" if url.endswith(".svg") else b"\x89PNG-tree")

        code, out = quiet(export_assets.main, ["--design", str(ddir), "--out", "src/assets/box", "--project", str(self.root)],
                          client=FakeAssetClient())
        self.assertEqual(code, 0)
        summary = json.loads(out)
        self.assertIn("assetManifest", summary)
        manifest_txt = (ddir / "asset_manifest.txt").read_text(encoding="utf-8")
        self.assertIn("src/assets/box/", manifest_txt)
        self.assertIn("33:2", manifest_txt)
        self.assertIn("33:3", manifest_txt)
        self.assertIn("+1", manifest_txt)

    def test_figma_fetch_drills_shell_wrappers_for_suggested_subblocks(self):
        # Root -> single E-commerce shell -> Main Column -> [HeroInput, MysteryBox (45 nodes), Waterfall]
        box_children = [
            {
                "id": f"34:{100 + i}", "name": f"Item {i}", "type": "TEXT", "visible": True, "characters": f"Gift {i}",
                "absoluteBoundingBox": {"x": 120 + (i % 6) * 80, "y": 580 + (i // 6) * 40, "width": 60, "height": 20},
                "style": {"fontFamily": "Inter", "fontSize": 14, "fontWeight": 500, "lineHeightPx": 20},
                "fills": [{"type": "SOLID", "visible": True, "color": {"r": 1, "g": 1, "b": 1, "a": 1}}],
            }
            for i in range(48)
        ]
        payload = {
            "fileKey": "SCENE",
            "nodes": {"34:1": {"document": {
                "id": "34:1", "name": "默认态", "type": "FRAME", "visible": True,
                "absoluteBoundingBox": {"x": 0, "y": 0, "width": 1440, "height": 1482},
                "children": [{
                    "id": "34:2", "name": "E-commerce Agent-默认", "type": "FRAME", "visible": True,
                    "absoluteBoundingBox": {"x": 0, "y": 0, "width": 1440, "height": 1482},
                    "children": [
                        {
                            "id": "34:3", "name": "Sidebar", "type": "FRAME", "visible": True,
                            "absoluteBoundingBox": {"x": 0, "y": 0, "width": 72, "height": 1482},
                            "children": [
                                {"id": f"34:{10 + i}", "name": f"Nav {i}", "type": "TEXT", "visible": True,
                                 "characters": f"Tab{i}", "absoluteBoundingBox": {"x": 10, "y": 40 * i, "width": 40, "height": 20},
                                 "style": {"fontFamily": "Inter", "fontSize": 12, "fontWeight": 400, "lineHeightPx": 16}}
                                for i in range(5)
                            ],
                        },
                        {
                            "id": "34:4", "name": "Main Content", "type": "FRAME", "visible": True,
                            "absoluteBoundingBox": {"x": 72, "y": 0, "width": 1368, "height": 1482},
                            "children": [
                                {
                                    "id": "34:5", "name": "Santa Mystery Box", "type": "FRAME", "visible": True,
                                    "absoluteBoundingBox": {"x": 96, "y": 553, "width": 1320, "height": 570},
                                    "children": box_children,
                                },
                            ],
                        },
                    ],
                }],
            }}},
        }
        src = self.root / "scene.json"
        src.write_text(json.dumps(payload), encoding="utf-8")
        code, out = quiet(figma_fetch.main, ["--from-json", str(src), "--no-reference", "--project", str(self.root)])
        self.assertEqual(code, 0)
        summary = json.loads(out)
        sub_ids = [b["nodeId"] for b in summary.get("suggestedSubBlocks", [])]
        self.assertIn("34:5", sub_ids)
        self.assertIn("sceneBoardHint", summary)

    def test_image_paint_opacity_and_saturation_filter_emit_css_and_underlay_stays_below_text(self):
        # Exact structure of blind-box card #2591:1752 + snow-topped button #2591:1686
        payload = {
            "fileKey": "CARDTREE",
            "nodes": {"60:1": {"document": {
                "id": "60:1", "name": "Panel", "type": "FRAME", "visible": True,
                "layoutMode": "HORIZONTAL", "itemSpacing": 20,
                "absoluteBoundingBox": {"x": 0, "y": 0, "width": 520, "height": 220},
                "children": [
                    {
                        "id": "60:10", "name": "Button Wrap", "type": "FRAME", "visible": True,
                        "clipsContent": False,
                        "absoluteBoundingBox": {"x": 0, "y": 80, "width": 304, "height": 40},
                        "children": [
                            {
                                "id": "60:11", "name": "按钮状态", "type": "FRAME", "visible": True,
                                "layoutMode": "HORIZONTAL",
                                "absoluteBoundingBox": {"x": 0, "y": 80, "width": 304, "height": 40},
                                "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.99, "g": 0.88, "b": 0.55, "a": 1}}],
                                "children": [{
                                    "id": "60:13", "name": "Label", "type": "TEXT", "visible": True, "characters": "234 Generate",
                                    "absoluteBoundingBox": {"x": 90, "y": 93, "width": 100, "height": 14},
                                    "style": {"fontFamily": "Inter", "fontSize": 15, "fontWeight": 500, "lineHeightPx": 14},
                                    "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.26, "g": 0.13, "b": 0.04, "a": 1}}],
                                }],
                            },
                            {
                                "id": "60:12", "name": "Snow Cap", "type": "RECTANGLE", "visible": True,
                                "absoluteBoundingBox": {"x": 1, "y": 67, "width": 92, "height": 26},
                                "fills": [{"type": "IMAGE", "visible": True, "imageRef": "snow_cap", "scaleMode": "FILL"}],
                            },
                        ],
                    },
                    {
                        "id": "60:20", "name": "Mystery Card 10", "type": "FRAME", "visible": True,
                        "clipsContent": False,
                        "absoluteBoundingBox": {"x": 340, "y": 10, "width": 133.4, "height": 200.1},
                        "children": [
                            {
                                "id": "60:21", "name": "Image/Portrait", "type": "INSTANCE", "visible": True,
                                "componentId": "1555:3",
                                "absoluteBoundingBox": {"x": 340, "y": 10, "width": 128.84, "height": 193.26},
                                "fills": [{"type": "IMAGE", "visible": True, "opacity": 0.7, "scaleMode": "FILL", "imageRef": "card_bg"}],
                                "strokes": [{"type": "SOLID", "visible": True, "opacity": 0.6, "color": {"r": 0.72, "g": 0.31, "b": 0.31, "a": 1}}],
                                "strokeWeight": 1.79, "strokeAlign": "OUTSIDE", "cornerRadius": 6.67,
                            },
                            {
                                "id": "60:22", "name": "Image/Portrait", "type": "INSTANCE", "visible": True,
                                "componentId": "1555:3",
                                "absoluteBoundingBox": {"x": 340, "y": 10, "width": 128.84, "height": 193.26},
                                "fills": [{"type": "IMAGE", "visible": True, "opacity": 0.5, "scaleMode": "FILL",
                                           "imageRef": "card_bg", "filters": {"saturation": -0.7}}],
                                "cornerRadius": 6.67,
                            },
                            {
                                "id": "60:23", "name": "树 1", "type": "RECTANGLE", "visible": True,
                                "absoluteBoundingBox": {"x": 353.04, "y": 28.79, "width": 102.33, "height": 137.79},
                                "fills": [{"type": "IMAGE", "visible": True, "opacity": 0.3, "scaleMode": "FILL",
                                           "imageRef": "tree_img", "filters": {"saturation": -0.45}}],
                            },
                            {
                                "id": "60:24", "name": "10", "type": "TEXT", "visible": True, "characters": "10",
                                "absoluteBoundingBox": {"x": 353.42, "y": 19.84, "width": 20, "height": 19},
                                "style": {"fontFamily": "Inter", "fontSize": 16, "fontWeight": 400, "lineHeightPx": 19},
                                "fills": [{"type": "SOLID", "visible": True, "color": {"r": 1, "g": 0.85, "b": 0.68, "a": 0.6}}],
                            },
                            {
                                "id": "60:25", "name": "?", "type": "TEXT", "visible": True, "characters": "?",
                                "absoluteBoundingBox": {"x": 391.0, "y": 83.37, "width": 28, "height": 54},
                                "style": {"fontFamily": "Inter", "fontSize": 54, "fontWeight": 700, "lineHeightPx": 54},
                                "fills": [{"type": "SOLID", "visible": True, "color": {"r": 1, "g": 0.85, "b": 0.68, "a": 0.3}}],
                            },
                        ],
                    },
                ],
            }}},
        }
        src = self.root / "cardtree.json"
        src.write_text(json.dumps(payload), encoding="utf-8")
        code, _ = quiet(figma_fetch.main, ["--from-json", str(src), "--no-reference", "--project", str(self.root)])
        self.assertEqual(code, 0)
        ddir = self.root / ".d2c" / "CARDTREE_60-1"
        skel = (ddir / "skeleton.html").read_text(encoding="utf-8")
        outline_txt = (ddir / "outline.txt").read_text(encoding="utf-8")

        # 1) Paint-level opacity & saturation filters are emitted in both outline.txt and skeleton.html
        self.assertIn("opacity: 0.3", skel)
        self.assertIn("saturate(0.55)", skel)
        self.assertIn("opacity: 0.5", skel)
        self.assertIn("saturate(0.3)", skel)
        self.assertIn("opacity: 0.7", skel)
        self.assertIn("saturate(0.55)", outline_txt)

        # 2) Underlay '树 1' (60:23) stays BEFORE text '?' (60:25), and in-flow text gets z-index: 1 above underlays
        self.assertLess(skel.index('data-figma-node="60:23"'), skel.index('data-figma-node="60:25"'))
        self.assertRegex(outline_txt, r'#60:25 TEXT "\?".*z-index: 1')

        # 3) Overlay 'Snow Cap' (60:12, placed ABOVE button 60:11 in Figma) stays AFTER button 60:11
        self.assertLess(skel.index('data-figma-node="60:11"'), skel.index('data-figma-node="60:12"'))


def _browser_available() -> bool:
    if not shutil.which("node"):
        return False
    probe = "const p=process.env.DESIGN_RESTORE_PLAYWRIGHT;try{require(p||'playwright');process.exit(0)}catch{process.exit(1)}"
    return subprocess.run(["node", "-e", probe], capture_output=True).returncode == 0


@unittest.skipUnless(_browser_available(), "Playwright not resolvable (set DESIGN_RESTORE_PLAYWRIGHT)")
class MeasureEndToEndTest(TempProject):
    def measure(self, page):
        design_dir, _ = self.fetch_example()
        done = subprocess.run([sys.executable, "-B", str(SCRIPTS / "measure.py"), "--design", str(design_dir),
                               "--url", (EXAMPLE / page).as_uri(), "--project", str(self.root), "--json"],
                              capture_output=True, text=True, timeout=240)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_faithful_implementation_is_restored(self):
        report = self.measure("correct.html")
        self.assertEqual(report["conclusion"], RESTORED)
        self.assertEqual(report["properties"]["differences"], [])
        self.assertTrue(all(g["status"] == "ok" for g in report["graphics"]))

    def test_mistakes_are_named_and_not_restored(self):
        report = self.measure("buggy.html")
        self.assertEqual(report["conclusion"], NOT_RESTORED)
        props = {(d["nodeId"], d["property"]) for d in report["properties"]["differences"]}
        self.assertTrue({("1:2", "fontSize"), ("1:5", "background"), ("1:5", "borderRadius")} <= props)
        self.assertEqual([g["status"] for g in report["graphics"]], ["differs"])
        self.assertEqual(report["measurement"]["rootSizeDelta"]["height"], 8)

    def test_missing_selector_stops_with_a_hint(self):
        design_dir, _ = self.fetch_example()
        done = subprocess.run([sys.executable, "-B", str(SCRIPTS / "measure.py"), "--design", str(design_dir),
                               "--url", (EXAMPLE / "correct.html").as_uri(), "--project", str(self.root),
                               "--selector", ".does-not-exist"], capture_output=True, text=True, timeout=240)
        self.assertEqual(done.returncode, 2)
        self.assertIn("SELECTOR_NOT_FOUND", done.stderr)

    def test_pre_capture_actions_open_modal_and_restore(self):
        design_dir, _ = self.fetch_example()
        # Build a page where the coupon card is hidden until input[data-role="code"] == "OPEN" and #trigger is clicked
        base_html = (EXAMPLE / "correct.html").read_text(encoding="utf-8")
        modal_html = base_html.replace(
            '<section class="coupon" data-figma-node="1:1">',
            '<input data-role="code" value="" />'
            '<button id="trigger" type="button" onclick="if(document.querySelector(\'[data-role=code]\').value===\'OPEN\')'
            '{document.getElementById(\'modal-wrap\').style.display=\'block\'}">Open</button>'
            '<div id="modal-wrap" style="display:none"><section class="coupon" data-figma-node="1:1">',
        ).replace("</section>", "</section></div>")
        page_path = self.root / "modal.html"
        page_path.write_text(modal_html, encoding="utf-8")

        done = subprocess.run([
            sys.executable, "-B", str(SCRIPTS / "measure.py"),
            "--design", str(design_dir), "--url", page_path.as_uri(), "--project", str(self.root),
            "--fill", 'input[data-role="code"]=OPEN',
            "--click", "#trigger",
            "--json",
        ], capture_output=True, text=True, timeout=240)
        self.assertEqual(done.returncode, 0, done.stderr)
        report = json.loads(done.stdout)
        self.assertEqual(report["conclusion"], RESTORED)
        self.assertEqual(len(report["measurement"]["actions"]), 2)

    def test_missing_action_target_reports_clear_code(self):
        design_dir, _ = self.fetch_example()
        done = subprocess.run([
            sys.executable, "-B", str(SCRIPTS / "measure.py"),
            "--design", str(design_dir), "--url", (EXAMPLE / "correct.html").as_uri(), "--project", str(self.root),
            "--click", "#non-existent-trigger",
        ], capture_output=True, text=True, timeout=240)
        self.assertEqual(done.returncode, 2)
        self.assertIn("ACTION_TARGET_NOT_FOUND", done.stderr)

    def test_subnode_measure_crops_reference_and_ignores_outer_debug_toolbar(self):
        # Measure only the Actions sub-block (1:4) from the full coupon design while an external debug toolbar sits above
        design_dir, _ = self.fetch_example()
        base_html = (EXAMPLE / "correct.html").read_text(encoding="utf-8")
        toolbar_html = base_html.replace(
            "<body>",
            '<body><div class="debug-tabs" style="padding:16px;background:#111;color:#fff">默认态 | 生成中 | 集齐弹窗</div>',
        )
        page_path = self.root / "subnode_preview.html"
        page_path.write_text(toolbar_html, encoding="utf-8")
        done = subprocess.run([
            sys.executable, "-B", str(SCRIPTS / "measure.py"),
            "--design", str(design_dir), "--node-id", "1-4",
            "--url", page_path.as_uri(), "--project", str(self.root), "--json",
        ], capture_output=True, text=True, timeout=240)
        self.assertEqual(done.returncode, 0, done.stderr)
        report = json.loads(done.stdout)
        self.assertEqual(report["measurement"]["targetNodeId"], "1:4")
        self.assertEqual(report["conclusion"], RESTORED)

    def test_emoji_placeholder_instead_of_exported_bitmaps_triggers_asset_unused_warning(self):
        payload = {
            "fileKey": "EMOJI",
            "nodes": {"40:1": {"document": {
                "id": "40:1", "name": "Gift Row", "type": "FRAME", "visible": True,
                "layoutMode": "HORIZONTAL", "itemSpacing": 12,
                "paddingTop": 12, "paddingBottom": 12, "paddingLeft": 12, "paddingRight": 12,
                "absoluteBoundingBox": {"x": 0, "y": 0, "width": 260, "height": 72},
                "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.13, "g": 0.03, "b": 0.03, "a": 1}}],
                "children": [
                    {
                        "id": f"40:{2 + i}", "name": f"Gift {i}", "type": "RECTANGLE", "visible": True,
                        "absoluteBoundingBox": {"x": 12 + i * 60, "y": 12, "width": 48, "height": 48},
                        "fills": [{"type": "IMAGE", "visible": True, "imageRef": f"gift_{i}", "scaleMode": "FILL"}],
                    }
                    for i in range(4)
                ],
            }}},
        }
        src = self.root / "emoji.json"
        src.write_text(json.dumps(payload), encoding="utf-8")
        ref_img = Image.new("RGBA", (520, 144), (33, 8, 8, 255))
        for i in range(4):
            ImageDraw.Draw(ref_img).rectangle([24 + i * 120, 24, 24 + i * 120 + 96, 120], fill=(210, 60, 50, 255))
        ref_path = self.root / "emoji_ref.png"
        ref_img.save(ref_path)
        quiet(figma_fetch.main, ["--from-json", str(src), "--reference", str(ref_path), "--project", str(self.root)])
        ddir = self.root / ".d2c" / "EMOJI_40-1"
        (ddir / "assets.json").write_text(json.dumps({
            "outDir": "src/assets/gifts",
            "assets": [{"nodeId": f"40:{2 + i}", "name": f"Gift {i}", "kind": "bitmap-fill",
                        "file": f"src/assets/gifts/gift-{i}.png", "sha256": f"h{i}", "reused": False} for i in range(4)],
            "failed": [],
        }), encoding="utf-8")
        # Implementation uses emojis instead of <img> / background-image url(...)
        html = (
            '<!doctype html><html><body style="margin:0">'
            '<div data-figma-node="40:1" style="width:260px;height:72px;box-sizing:border-box;'
            'background:#210808;display:flex;gap:12px;padding:12px">'
            '<span>🚗</span><span>👜</span><span>🎸</span><span>🎄</span>'
            "</div></body></html>"
        )
        page_path = self.root / "emoji.html"
        page_path.write_text(html, encoding="utf-8")
        done = subprocess.run([
            sys.executable, "-B", str(SCRIPTS / "measure.py"),
            "--design", str(ddir), "--url", page_path.as_uri(), "--project", str(self.root),
        ], capture_output=True, text=True, timeout=240)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("ASSET_UNUSED", done.stdout)

    def test_mask_nodes_turns_dynamic_media_into_restored_with_gaps_and_keeps_raw_score(self):
        payload = {
            "fileKey": "DYN",
            "nodes": {"50:1": {"document": {
                "id": "50:1", "name": "Product Card", "type": "FRAME", "visible": True,
                "layoutMode": "HORIZONTAL", "itemSpacing": 12,
                "paddingTop": 12, "paddingBottom": 12, "paddingLeft": 12, "paddingRight": 12,
                "absoluteBoundingBox": {"x": 0, "y": 0, "width": 240, "height": 120},
                "fills": [{"type": "SOLID", "visible": True, "color": {"r": 1, "g": 1, "b": 1, "a": 1}}],
                "children": [
                    {
                        "id": "50:2", "name": "Live Cover", "type": "RECTANGLE", "visible": True,
                        "absoluteBoundingBox": {"x": 12, "y": 12, "width": 96, "height": 96},
                        "fills": [{"type": "IMAGE", "visible": True, "imageRef": "static_sample", "scaleMode": "FILL"}],
                    },
                    {
                        "id": "50:3", "name": "Info Box", "type": "FRAME", "visible": True,
                        "absoluteBoundingBox": {"x": 120, "y": 12, "width": 108, "height": 96},
                        "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.94, "g": 0.95, "b": 0.97, "a": 1}}],
                    },
                ],
            }}},
        }
        src = self.root / "dyn.json"
        src.write_text(json.dumps(payload), encoding="utf-8")
        # 2x reference (480x240): grey placeholder at [24..216, 24..216], light panel at [240..456, 24..216]
        ref_img = Image.new("RGBA", (480, 240), (255, 255, 255, 255))
        draw = ImageDraw.Draw(ref_img)
        draw.rectangle([24, 24, 215, 215], fill=(180, 180, 180, 255))
        draw.rectangle([240, 24, 455, 215], fill=(240, 242, 247, 255))
        ref_path = self.root / "dyn_ref.png"
        ref_img.save(ref_path)
        quiet(figma_fetch.main, ["--from-json", str(src), "--reference", str(ref_path), "--project", str(self.root)])
        ddir = self.root / ".d2c" / "DYN_50-1"

        # Page renders a completely different bright-orange dynamic API photo inside 50:2 (32% of card pixels!)
        page_html = (
            '<!doctype html><html><body style="margin:0;background:#fff">'
            '<div data-figma-node="50:1" style="width:240px;height:120px;box-sizing:border-box;'
            'background:#fff;display:flex;gap:12px;padding:12px">'
            '<div data-figma-node="50:2" style="width:96px;height:96px;background:rgb(255,90,20)"></div>'
            '<div data-figma-node="50:3" style="width:108px;height:96px;background:rgb(240,242,247)"></div>'
            "</div></body></html>"
        )
        page_path = self.root / "dyn.html"
        page_path.write_text(page_html, encoding="utf-8")

        # 1) Without --mask-nodes: 32% changed pixels -> NOT_RESTORED
        raw_run = subprocess.run([
            sys.executable, "-B", str(SCRIPTS / "measure.py"),
            "--design", str(ddir), "--url", page_path.as_uri(), "--project", str(self.root), "--json",
        ], capture_output=True, text=True, timeout=240)
        self.assertEqual(raw_run.returncode, 0, raw_run.stderr)
        raw_report = json.loads(raw_run.stdout)
        self.assertEqual(raw_report["conclusion"], NOT_RESTORED)

        # 2) With --mask-nodes "#50-2": unmasked UI matches -> RESTORED_WITH_GAPS (never fake RESTORED!)
        masked_run = subprocess.run([
            sys.executable, "-B", str(SCRIPTS / "measure.py"),
            "--design", str(ddir), "--url", page_path.as_uri(), "--project", str(self.root),
            "--mask-nodes", "#50-2", "--json",
        ], capture_output=True, text=True, timeout=240)
        self.assertEqual(masked_run.returncode, 0, masked_run.stderr)
        masked_report = json.loads(masked_run.stdout)
        self.assertEqual(masked_report["conclusion"], "RESTORED_WITH_GAPS")
        self.assertEqual(masked_report["visual"]["changedPixelRatio"], 0.0)
        self.assertGreaterEqual(masked_report["visual"]["unmasked"]["changedPixelRatio"], 0.30)
        self.assertAlmostEqual(masked_report["visual"]["maskCoverage"], 0.32, places=2)
        self.assertTrue(any("--mask-nodes" in u and "50:2" in u for u in masked_report["unmeasured"]))

        # 3) Anti-cheat check: if unmasked UI (#50:3) is wrong AND masked container (#50:2) has wrong width,
        #    conclusion stays NOT_RESTORED and property_diff still flags 50:2's container width!
        broken_html = page_html.replace(
            'data-figma-node="50:2" style="width:96px;height:96px;background:rgb(255,90,20)"',
            'data-figma-node="50:2" style="width:60px;height:96px;background:rgb(255,90,20)"',
        ).replace("rgb(240,242,247)", "rgb(20,20,20)")
        broken_path = self.root / "dyn_broken.html"
        broken_path.write_text(broken_html, encoding="utf-8")
        broken_run = subprocess.run([
            sys.executable, "-B", str(SCRIPTS / "measure.py"),
            "--design", str(ddir), "--url", broken_path.as_uri(), "--project", str(self.root),
            "--mask-nodes", "50:2", "--json",
        ], capture_output=True, text=True, timeout=240)
        self.assertEqual(broken_run.returncode, 0, broken_run.stderr)
        broken_report = json.loads(broken_run.stdout)
        self.assertEqual(broken_report["conclusion"], NOT_RESTORED)
        flagged = {(d["nodeId"], d["property"]) for d in broken_report["properties"]["differences"]}
        self.assertIn(("50:2", "width"), flagged)

    def test_mask_nodes_rejects_root_node_and_unknown_node(self):
        design_dir, _ = self.fetch_example()
        root_try = subprocess.run([
            sys.executable, "-B", str(SCRIPTS / "measure.py"),
            "--design", str(design_dir), "--url", (EXAMPLE / "correct.html").as_uri(),
            "--project", str(self.root), "--mask-nodes", "1:1",
        ], capture_output=True, text=True, timeout=240)
        self.assertEqual(root_try.returncode, 2)
        self.assertIn("MASK_ROOT_FORBIDDEN", root_try.stderr)

        bad_try = subprocess.run([
            sys.executable, "-B", str(SCRIPTS / "measure.py"),
            "--design", str(design_dir), "--url", (EXAMPLE / "correct.html").as_uri(),
            "--project", str(self.root), "--mask-nodes", "99:99",
        ], capture_output=True, text=True, timeout=240)
        self.assertEqual(bad_try.returncode, 2)
        self.assertIn("MASK_NODE_NOT_IN_DESIGN", bad_try.stderr)

    def test_gradient_button_replaced_with_wrong_brand_gradient_and_missing_snow_images_are_flagged(self):
        payload = {
            "fileKey": "GENBTN",
            "nodes": {"70:1": {"document": {
                "id": "70:1", "name": "Action Bar", "type": "FRAME", "visible": True,
                "clipsContent": False,
                "absoluteBoundingBox": {"x": 0, "y": 0, "width": 340, "height": 64},
                "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.14, "g": 0.05, "b": 0.05, "a": 1}}],
                "children": [
                    {
                        "id": "70:2", "name": "按钮状态", "type": "FRAME", "visible": True,
                        "layoutMode": "HORIZONTAL", "primaryAxisAlignItems": "CENTER", "counterAxisAlignItems": "CENTER",
                        "absoluteBoundingBox": {"x": 18, "y": 16, "width": 304, "height": 40},
                        "cornerRadius": 9999,
                        "fills": [{
                            "type": "GRADIENT_LINEAR", "visible": True,
                            "gradientHandlePositions": [{"x": 0.5, "y": 0.0}, {"x": 0.5, "y": 1.0}, {"x": 0.0, "y": 0.0}],
                            "gradientStops": [
                                {"position": 0.0, "color": {"r": 0.996, "g": 0.914, "b": 0.655, "a": 1.0}},
                                {"position": 1.0, "color": {"r": 0.980, "g": 0.773, "b": 0.380, "a": 1.0}},
                            ],
                        }],
                        "children": [{
                            "id": "70:5", "name": "Label", "type": "TEXT", "visible": True, "characters": "234 Generate",
                            "absoluteBoundingBox": {"x": 115, "y": 28, "width": 110, "height": 16},
                            "style": {"fontFamily": "Inter", "fontSize": 15, "fontWeight": 500, "lineHeightPx": 16},
                            "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.26, "g": 0.13, "b": 0.04, "a": 1}}],
                        }],
                    },
                    {
                        "id": "70:3", "name": "Santa Hat Snow", "type": "RECTANGLE", "visible": True,
                        "absoluteBoundingBox": {"x": 19, "y": 3, "width": 92, "height": 26},
                        "fills": [{"type": "IMAGE", "visible": True, "imageRef": "hat_snow", "scaleMode": "FILL"}],
                    },
                    {
                        "id": "70:4", "name": "Right Snow", "type": "RECTANGLE", "visible": True,
                        "absoluteBoundingBox": {"x": 230, "y": 13, "width": 90, "height": 12},
                        "fills": [{"type": "IMAGE", "visible": True, "imageRef": "right_snow", "scaleMode": "FILL"}],
                    },
                ],
            }}},
        }
        src = self.root / "genbtn.json"
        src.write_text(json.dumps(payload), encoding="utf-8")
        ref_img = Image.new("RGBA", (680, 128), (36, 13, 13, 255))
        ImageDraw.Draw(ref_img).rounded_rectangle([36, 32, 644, 112], radius=40, fill=(252, 215, 132, 255))
        ref_path = self.root / "genbtn_ref.png"
        ref_img.save(ref_path)
        quiet(figma_fetch.main, ["--from-json", str(src), "--reference", str(ref_path), "--project", str(self.root)])
        ddir = self.root / ".d2c" / "GENBTN_70-1"

        # Lazy implementation: swaps gold gradient for blue-purple primary Button gradient AND omits snow layers 70:3 & 70:4
        lazy_html = (
            '<!doctype html><html><body style="margin:0">'
            '<div data-figma-node="70:1" style="width:340px;height:64px;position:relative;background:rgb(36,13,13)">'
            '<button data-figma-node="70:2" style="position:absolute;left:18px;top:16px;width:304px;height:40px;'
            'border:0;border-radius:9999px;background:linear-gradient(90deg, rgb(0, 210, 255), rgb(140, 90, 255));'
            'display:flex;align-items:center;justify-content:center">'
            '<span data-figma-node="70:5" style="font:500 15px/16px Inter,sans-serif;color:rgb(66,34,11)">234 Generate</span>'
            "</button></div></body></html>"
        )
        page_path = self.root / "genbtn_lazy.html"
        page_path.write_text(lazy_html, encoding="utf-8")

        done = subprocess.run([
            sys.executable, "-B", str(SCRIPTS / "measure.py"),
            "--design", str(ddir), "--url", page_path.as_uri(), "--project", str(self.root), "--json",
        ], capture_output=True, text=True, timeout=240)
        self.assertEqual(done.returncode, 0, done.stderr)
        report = json.loads(done.stdout)
        flagged = {(d["nodeId"], d["property"]) for d in report["properties"]["differences"]}
        self.assertIn(("70:2", "background"), flagged)
        unmatched_img_ids = {u["nodeId"] for u in report["properties"].get("unmatchedImages", [])}
        self.assertTrue({"70:3", "70:4"} <= unmatched_img_ids)

    def test_responsive_flag_fails_hardcoded_1440_page_and_passes_fluid_page(self):
        # 1440x120 desktop page with 4 equal FILL cards (padding 24, gap 16 -> 4 * 336 + 48 + 48 = 1440)
        cards = [
            {
                "id": f"80:{2 + i}", "name": f"Card {i + 1}", "type": "FRAME", "visible": True,
                "layoutSizingHorizontal": "FILL",
                "absoluteBoundingBox": {"x": 24 + i * 352, "y": 24, "width": 336, "height": 72},
                "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.20, "g": 0.44, "b": 1.0, "a": 1}}],
                "cornerRadius": 8,
            }
            for i in range(4)
        ]
        payload = {
            "fileKey": "RESP",
            "nodes": {"80:1": {"document": {
                "id": "80:1", "name": "Dashboard Page", "type": "FRAME", "visible": True,
                "layoutMode": "HORIZONTAL", "itemSpacing": 16,
                "paddingTop": 24, "paddingBottom": 24, "paddingLeft": 24, "paddingRight": 24,
                "absoluteBoundingBox": {"x": 0, "y": 0, "width": 1440, "height": 120},
                "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.96, "g": 0.97, "b": 0.98, "a": 1}}],
                "children": cards,
            }}},
        }
        src = self.root / "resp.json"
        src.write_text(json.dumps(payload), encoding="utf-8")
        # Build 2x reference (2880x240)
        ref_img = Image.new("RGBA", (2880, 240), (245, 247, 250, 255))
        draw = ImageDraw.Draw(ref_img)
        for i in range(4):
            x0 = (24 + i * 352) * 2
            draw.rounded_rectangle([x0, 48, x0 + 336 * 2 - 1, 48 + 72 * 2 - 1], radius=16, fill=(51, 112, 255, 255))
        ref_path = self.root / "resp_ref.png"
        ref_img.save(ref_path)
        quiet(figma_fetch.main, ["--from-json", str(src), "--reference", str(ref_path), "--project", str(self.root)])
        ddir = self.root / ".d2c" / "RESP_80-1"

        # 1) Hardcoded 1440px implementation: pixel-perfect at 1440, but spills at 1280 and fails to fill 1920!
        hardcoded_html = (
            '<!doctype html><html><body style="margin:0;background:rgb(245,247,250)">'
            '<main data-figma-node="80:1" style="box-sizing:border-box;width:1440px;height:120px;padding:24px;'
            'background:rgb(245,247,250);display:grid;grid-template-columns:repeat(4, 336px);gap:16px">'
            + "".join(
                f'<div data-figma-node="80:{2 + i}" style="height:72px;border-radius:8px;background:rgb(51,112,255)"></div>'
                for i in range(4)
            )
            + "</main></body></html>"
        )
        hard_path = self.root / "resp_hardcoded.html"
        hard_path.write_text(hardcoded_html, encoding="utf-8")
        hard_run = subprocess.run([
            sys.executable, "-B", str(SCRIPTS / "measure.py"),
            "--design", str(ddir), "--url", hard_path.as_uri(), "--project", str(self.root),
            "--responsive", "1280x800,1920x1080", "--responsive-strategy", "fill", "--json",
        ], capture_output=True, text=True, timeout=240)
        self.assertEqual(hard_run.returncode, 0, hard_run.stderr)
        hard_rep = json.loads(hard_run.stdout)
        self.assertEqual(hard_rep["responsive"]["status"], "FAIL")
        issue_kinds = {iss["kind"] for iss in hard_rep["responsive"]["issues"]}
        self.assertIn("responsive-horizontal-overflow", issue_kinds)
        self.assertIn("responsive-not-full-width", issue_kinds)
        self.assertEqual(hard_rep["conclusion"], NOT_RESTORED)

        # 2) Fluid responsive implementation: pixel-perfect at 1440 AND adapts cleanly at 1280 & 1920 -> RESTORED!
        fluid_html = (
            '<!doctype html><html><body style="margin:0;background:rgb(245,247,250)">'
            '<main data-figma-node="80:1" style="box-sizing:border-box;width:100%;min-width:0;height:120px;padding:24px;'
            'background:rgb(245,247,250);display:grid;grid-template-columns:repeat(4, minmax(0, 1fr));gap:16px">'
            + "".join(
                f'<div data-figma-node="80:{2 + i}" style="height:72px;min-width:0;border-radius:8px;background:rgb(51,112,255)"></div>'
                for i in range(4)
            )
            + "</main></body></html>"
        )
        fluid_path = self.root / "resp_fluid.html"
        fluid_path.write_text(fluid_html, encoding="utf-8")
        fluid_run = subprocess.run([
            sys.executable, "-B", str(SCRIPTS / "measure.py"),
            "--design", str(ddir), "--url", fluid_path.as_uri(), "--project", str(self.root),
            "--responsive", "1280x800,1920x1080", "--responsive-strategy", "fill", "--json",
        ], capture_output=True, text=True, timeout=240)
        self.assertEqual(fluid_run.returncode, 0, fluid_run.stderr)
        fluid_rep = json.loads(fluid_run.stdout)
        self.assertEqual(fluid_rep["responsive"]["status"], "PASS")
        self.assertEqual(fluid_rep["conclusion"], RESTORED)

    def test_missing_headline_text_and_accidental_overflow_hidden_clipping_are_named(self):
        payload = {
            "fileKey": "CLIPTXT",
            "nodes": {"90:1": {"document": {
                "id": "90:1", "name": "Mystery Banner", "type": "FRAME", "visible": True,
                "clipsContent": False,
                "absoluteBoundingBox": {"x": 0, "y": 20, "width": 500, "height": 120},
                "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.14, "g": 0.04, "b": 0.04, "a": 1}}],
                "children": [
                    {
                        "id": "90:2", "name": "Headline", "type": "TEXT", "visible": True,
                        "characters": "🎄 Santa's Mystery Box - unwrap surprise",
                        "absoluteBoundingBox": {"x": 20, "y": 40, "width": 360, "height": 24},
                        "style": {"fontFamily": "Inter", "fontSize": 20, "fontWeight": 700, "lineHeightPx": 24},
                        "fills": [{"type": "SOLID", "visible": True, "color": {"r": 1, "g": 1, "b": 1, "a": 1}}],
                    },
                    {
                        # Protrudes 12px ABOVE parent top edge (y=8 vs parent y=20)
                        "id": "90:3", "name": "Santa Hat Mascot", "type": "RECTANGLE", "visible": True,
                        "absoluteBoundingBox": {"x": 380, "y": 8, "width": 100, "height": 50},
                        "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.9, "g": 0.2, "b": 0.2, "a": 1}}],
                    },
                    {
                        "id": "90:4", "name": "Subtitle", "type": "TEXT", "visible": True,
                        "characters": "Choose a template",
                        "absoluteBoundingBox": {"x": 20, "y": 84, "width": 160, "height": 20},
                        "style": {"fontFamily": "Inter", "fontSize": 16, "fontWeight": 500, "lineHeightPx": 20},
                        "fills": [{"type": "SOLID", "visible": True, "color": {"r": 1, "g": 1, "b": 1, "a": 1}}],
                    },
                ],
            }}},
        }
        src = self.root / "cliptxt.json"
        src.write_text(json.dumps(payload), encoding="utf-8")
        ref_img = Image.new("RGBA", (1000, 240), (36, 10, 10, 255))
        ref_path = self.root / "cliptxt_ref.png"
        ref_img.save(ref_path)
        quiet(figma_fetch.main, ["--from-json", str(src), "--reference", str(ref_path), "--project", str(self.root)])
        ddir = self.root / ".d2c" / "CLIPTXT_90-1"

        # 1) Buggy page: omits Headline 90:2 AND adds overflow:hidden on 90:1 (slicing off Santa Hat Mascot's top 12px!)
        buggy_html = (
            '<!doctype html><html><body style="margin:0;padding-top:24px">'
            '<div data-figma-node="90:1" style="width:500px;height:120px;position:relative;overflow:hidden;background:rgb(36,10,10)">'
            '<div data-figma-node="90:3" style="position:absolute;left:380px;top:-12px;width:100px;height:50px;background:rgb(230,51,51)"></div>'
            '<p data-figma-node="90:4" style="position:absolute;left:20px;top:64px;margin:0;font:500 16px/20px Inter,sans-serif;color:#fff">Choose a template</p>'
            "</div></body></html>"
        )
        buggy_path = self.root / "cliptxt_buggy.html"
        buggy_path.write_text(buggy_html, encoding="utf-8")
        run1 = subprocess.run([
            sys.executable, "-B", str(SCRIPTS / "measure.py"),
            "--design", str(ddir), "--url", buggy_path.as_uri(), "--project", str(self.root), "--json",
        ], capture_output=True, text=True, timeout=240)
        self.assertEqual(run1.returncode, 0, run1.stderr)
        rep1 = json.loads(run1.stdout)
        missing_txt_ids = {t["nodeId"] for t in rep1["properties"].get("missingTexts", [])}
        self.assertIn("90:2", missing_txt_ids)
        self.assertNotIn("90:4", missing_txt_ids)
        flagged1 = {(d["nodeId"], d["property"]) for d in rep1["properties"]["differences"]}
        self.assertIn(("90:1", "overflow"), flagged1)

        # 2) Fixed page: renders multi-span rich headline WITHOUT data-figma-node AND removes overflow:hidden -> 0 false positives!
        fixed_html = (
            '<!doctype html><html><body style="margin:0;padding-top:24px">'
            '<div data-figma-node="90:1" style="width:500px;height:120px;position:relative;background:rgb(36,10,10)">'
            '<h2 style="position:absolute;left:20px;top:20px;margin:0;font:700 20px/24px Inter,sans-serif;color:#fff">'
            "<span>🎄 Santa's Mystery Box - </span><span style=\"color:#feef8a\">unwrap surprise</span></h2>"
            '<div data-figma-node="90:3" style="position:absolute;left:380px;top:-12px;width:100px;height:50px;background:rgb(230,51,51)"></div>'
            '<p data-figma-node="90:4" style="position:absolute;left:20px;top:64px;margin:0;font:500 16px/20px Inter,sans-serif;color:#fff">Choose a template</p>'
            "</div></body></html>"
        )
        fixed_path = self.root / "cliptxt_fixed.html"
        fixed_path.write_text(fixed_html, encoding="utf-8")
        run2 = subprocess.run([
            sys.executable, "-B", str(SCRIPTS / "measure.py"),
            "--design", str(ddir), "--url", fixed_path.as_uri(), "--project", str(self.root), "--json",
        ], capture_output=True, text=True, timeout=240)
        self.assertEqual(run2.returncode, 0, run2.stderr)
        rep2 = json.loads(run2.stdout)
        self.assertEqual(rep2["properties"].get("missingTexts"), [])
        flagged2 = {(d["nodeId"], d["property"]) for d in rep2["properties"]["differences"]}
        self.assertNotIn(("90:1", "overflow"), flagged2)


class ResponsiveCheckUnitTest(unittest.TestCase):
    def _obs(self, root_x, root_w, vp_w, children=None):
        desc = [{"nodeId": "1:1", "bounds": {"x": 0, "y": 0, "width": root_w, "height": 200},
                 "viewportBounds": {"x": root_x, "y": 0, "width": root_w, "height": 200}, "clipped": False}]
        for cid, cx, cw, clipped in (children or []):
            desc.append({
                "nodeId": cid,
                "bounds": {"x": cx - root_x, "y": 10, "width": cw, "height": 40},
                "viewportBounds": {"x": cx, "y": 10, "width": cw, "height": 40},
                "clipped": clipped,
            })
        return {"box": {"x": root_x, "y": 0, "width": root_w, "height": 200}, "descendants": desc,
                "viewport": {"width": vp_w, "height": 900}}

    def test_fill_strategy_catches_hardcoded_frame_width_on_wider_screen(self):
        from lib import responsive
        base = self._obs(0, 1440, 1440, [("1:2", 24, 300, False)])
        stiff_wide = self._obs(240, 1440, 1920, [("1:2", 264, 300, False)])
        res = responsive.check_tier(base, stiff_wide, {"width": 1920, "height": 1080}, "1:1",
                                    source_viewport={"width": 1440, "height": 900}, rule={"strategy": "fill"})
        self.assertIn("responsive-not-full-width", {i["kind"] for i in res["issues"]})

        fluid_wide = self._obs(0, 1920, 1920, [("1:2", 24, 420, False)])
        ok = responsive.check_tier(base, fluid_wide, {"width": 1920, "height": 1080}, "1:1",
                                   source_viewport={"width": 1440, "height": 900}, rule={"strategy": "fill"})
        self.assertEqual(ok["issues"], [])

    def test_capped_strategy_checks_centering_overflow_and_new_clipping(self):
        from lib import responsive
        base = self._obs(60, 1320, 1440, [("1:2", 80, 400, False)])
        # Off-center on 1920 (left=20, right=580)
        uncentered = self._obs(20, 1320, 1920, [("1:2", 40, 400, False)])
        res1 = responsive.check_tier(base, uncentered, {"width": 1920, "height": 1080}, "1:1",
                                     source_viewport={"width": 1440, "height": 900},
                                     rule={"strategy": "capped", "maxWidth": 1320, "centered": True})
        self.assertIn("responsive-root-not-centered", {i["kind"] for i in res1["issues"]})

        # Spills past 1280 AND introduces new text clipping on 1:2
        spilled = self._obs(0, 1320, 1280, [("1:2", 20, 400, True)])
        res2 = responsive.check_tier(base, spilled, {"width": 1280, "height": 800}, "1:1",
                                     source_viewport={"width": 1440, "height": 900},
                                     rule={"strategy": "capped", "maxWidth": 1320, "centered": True})
        kinds = {i["kind"] for i in res2["issues"]}
        self.assertIn("responsive-horizontal-overflow", kinds)
        self.assertIn("responsive-content-clipped", kinds)

    def test_scroll_tier_enforces_min_width_and_exempts_horizontal_overflow(self):
        from lib import responsive
        base = self._obs(0, 1440, 1440, [("1:2", 24, 1200, False)])
        # On 1024 screen with scroll minWidth=1200: keeping 1200px width is PASS (scrolls horizontally)
        kept = self._obs(0, 1200, 1024, [("1:2", 24, 1152, False)])
        ok = responsive.check_tier(base, kept, {"width": 1024, "height": 768}, "1:1",
                                   source_viewport={"width": 1440, "height": 900},
                                   rule={"strategy": "scroll", "minWidth": 1200})
        self.assertEqual(ok["issues"], [])

        # Squeezed below 1200px -> responsive-root-below-min-width
        squeezed = self._obs(0, 1024, 1024, [("1:2", 24, 976, False)])
        bad = responsive.check_tier(base, squeezed, {"width": 1024, "height": 768}, "1:1",
                                    source_viewport={"width": 1440, "height": 900},
                                    rule={"strategy": "scroll", "minWidth": 1200})
        self.assertEqual([i["kind"] for i in bad["issues"]], ["responsive-root-below-min-width"])


class InteractiveControlsGuardrailTest(TempProject):
    def _agent_home_payload(self):
        return {
            "name": "AgentHomeV2",
            "fileKey": "AGENTHOME",
            "nodes": {"30:1": {"document": {
                "id": "30:1", "name": "Agent Home V2", "type": "FRAME", "visible": True,
                "layoutMode": "VERTICAL", "itemSpacing": 16,
                "paddingTop": 24, "paddingRight": 24, "paddingBottom": 24, "paddingLeft": 24,
                "absoluteBoundingBox": {"x": 0, "y": 0, "width": 640, "height": 260},
                "fills": [{"type": "SOLID", "visible": True, "color": {"r": 1, "g": 1, "b": 1, "a": 1}}],
                "children": [
                    {
                        "id": "30:2", "name": "Prompt Input Box", "type": "FRAME", "visible": True,
                        "layoutMode": "HORIZONTAL", "itemSpacing": 12,
                        "paddingTop": 10, "paddingRight": 12, "paddingBottom": 10, "paddingLeft": 12,
                        "absoluteBoundingBox": {"x": 24, "y": 24, "width": 592, "height": 48},
                        "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.96, "g": 0.97, "b": 0.98, "a": 1}}],
                        "cornerRadius": 10,
                        "children": [
                            {
                                "id": "30:3", "name": "Placeholder", "type": "TEXT", "visible": True,
                                "characters": "Ask agent anything...",
                                "absoluteBoundingBox": {"x": 36, "y": 38, "width": 460, "height": 20},
                                "style": {"fontFamily": "Inter", "fontSize": 14, "fontWeight": 400, "lineHeightPx": 20},
                                "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.6, "g": 0.62, "b": 0.66, "a": 1}}],
                            },
                            {
                                "id": "30:4", "name": "Send Button", "type": "INSTANCE", "visible": True,
                                "componentId": "900:1",
                                "absoluteBoundingBox": {"x": 532, "y": 32, "width": 72, "height": 32},
                                "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.1, "g": 0.45, "b": 1.0, "a": 1}}],
                                "cornerRadius": 6,
                                "children": [{
                                    "id": "30:5", "name": "Label", "type": "TEXT", "visible": True,
                                    "characters": "发送",
                                    "absoluteBoundingBox": {"x": 554, "y": 38, "width": 28, "height": 20},
                                    "style": {"fontFamily": "Inter", "fontSize": 14, "fontWeight": 500, "lineHeightPx": 20},
                                    "fills": [{"type": "SOLID", "visible": True, "color": {"r": 1, "g": 1, "b": 1, "a": 1}}],
                                }],
                            },
                        ],
                    },
                    {
                        "id": "30:6", "name": "Category Tabs", "type": "FRAME", "visible": True,
                        "layoutMode": "HORIZONTAL", "itemSpacing": 12,
                        "absoluteBoundingBox": {"x": 24, "y": 88, "width": 592, "height": 36},
                        "children": [
                            {
                                "id": "30:7", "name": "Tab Item Active", "type": "INSTANCE", "visible": True,
                                "componentId": "900:2",
                                "absoluteBoundingBox": {"x": 24, "y": 88, "width": 88, "height": 36},
                                "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.9, "g": 0.94, "b": 1, "a": 1}}],
                                "cornerRadius": 18,
                                "children": [{
                                    "id": "30:8", "name": "Tab Text", "type": "TEXT", "visible": True,
                                    "characters": "推荐",
                                    "absoluteBoundingBox": {"x": 54, "y": 96, "width": 28, "height": 20},
                                    "style": {"fontFamily": "Inter", "fontSize": 14, "fontWeight": 500, "lineHeightPx": 20},
                                    "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.1, "g": 0.45, "b": 1, "a": 1}}],
                                }],
                            },
                            {
                                "id": "30:9", "name": "View All Button", "type": "FRAME", "visible": True,
                                "absoluteBoundingBox": {"x": 528, "y": 92, "width": 88, "height": 28},
                                "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.95, "g": 0.95, "b": 0.96, "a": 1}}],
                                "cornerRadius": 6,
                                "children": [{
                                    "id": "30:10", "name": "Text", "type": "TEXT", "visible": True,
                                    "characters": "View All",
                                    "absoluteBoundingBox": {"x": 544, "y": 96, "width": 56, "height": 20},
                                    "style": {"fontFamily": "Inter", "fontSize": 13, "fontWeight": 500, "lineHeightPx": 20},
                                    "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.2, "g": 0.22, "b": 0.26, "a": 1}}],
                                }],
                            },
                        ],
                    },
                ],
            }}},
        }

    def _prepare_agent_design(self):
        src = self.root / "agent_home.json"
        src.write_text(json.dumps(self._agent_home_payload()), encoding="utf-8")
        ref = self.root / "agent_ref.png"
        Image.new("RGBA", (1280, 520), (255, 255, 255, 255)).save(ref)
        code, _ = quiet(figma_fetch.main, [
            "--from-json", str(src), "--reference", str(ref), "--project", str(self.root),
        ])
        self.assertEqual(code, 0)
        return self.root / ".d2c" / "AGENTHOME_30-1"

    def test_skeleton_emits_button_tags_and_input_interactive_comments(self):
        ddir = self._prepare_agent_design()
        skel = (ddir / "skeleton.html").read_text(encoding="utf-8")
        self.assertIn("INTERACTIVE PAGEVIEW RULE", skel)
        self.assertIn("INTERACTIVE INPUT", skel)
        self.assertRegex(skel, r'<button type="button"[^>]*data-figma-node="30:4"')
        self.assertRegex(skel, r'<button type="button"[^>]*data-figma-node="30:7"')
        self.assertRegex(skel, r'<button type="button"[^>]*data-figma-node="30:9"')
        # Outer Prompt Input Box contains Send Button, so 30:2 itself stays a div (never invalid nested <button>)
        self.assertRegex(skel, r'<div[^>]*data-figma-node="30:2"')

    def test_dead_div_page_triggers_dead_controls_warning_and_prescriptions_in_measure(self):
        if not _browser_available():
            self.skipTest("Chromium not available")
        ddir = self._prepare_agent_design()
        dead_html = (
            "<!doctype html><html><body style='margin:0'>"
            "<div data-figma-node='30:1' style='width:640px;height:260px;padding:24px;box-sizing:border-box;background:#fff'>"
            "<div data-figma-node='30:2' style='display:flex;justify-content:space-between;padding:10px 12px;background:#f5f7fa;border-radius:10px'>"
            "<span data-figma-node='30:3' style='color:#999;font-size:14px'>Ask agent anything...</span>"
            "<div data-figma-node='30:4' style='width:72px;height:32px;background:#1973ff;color:#fff;border-radius:6px'><span data-figma-node='30:5'>发送</span></div>"
            "</div>"
            "<div data-figma-node='30:6' style='display:flex;gap:12px;margin-top:16px'>"
            "<div data-figma-node='30:7' style='width:88px;height:36px;background:#e6f0ff;border-radius:18px'><span data-figma-node='30:8'>推荐</span></div>"
            "<div data-figma-node='30:9' style='width:88px;height:28px;background:#f2f3f5;border-radius:6px'><span data-figma-node='30:10'>View All</span></div>"
            "</div></div></body></html>"
        )
        dead_file = self.root / "agent_dead.html"
        dead_file.write_text(dead_html, encoding="utf-8")

        run = subprocess.run([
            sys.executable, "-B", str(SCRIPTS / "measure.py"),
            "--design", str(ddir), "--url", dead_file.as_uri(), "--project", str(self.root), "--json",
        ], capture_output=True, text=True, timeout=240)
        self.assertEqual(run.returncode, 0, run.stderr)
        rep = json.loads(run.stdout)
        dead = rep["properties"].get("deadControls") or []
        dead_by_id = {d["nodeId"]: d["role"] for d in dead}
        self.assertEqual(dead_by_id.get("30:2"), "input")
        self.assertIn("30:4", dead_by_id)
        self.assertIn("30:7", dead_by_id)
        self.assertIn("30:9", dead_by_id)
        self.assertTrue(any("INTERACTION WARNING" in iss for iss in rep["issues"]))
        self.assertTrue(any("<input>" in p or "<button>" in p for p in rep["prescriptions"]))

    def test_real_interactive_controls_clear_all_dead_control_warnings(self):
        if not _browser_available():
            self.skipTest("Chromium not available")
        ddir = self._prepare_agent_design()
        live_html = (
            "<!doctype html><html><body style='margin:0'>"
            "<div data-figma-node='30:1' style='width:640px;height:260px;padding:24px;box-sizing:border-box;background:#fff'>"
            "<div data-figma-node='30:2' style='display:flex;justify-content:space-between;padding:10px 12px;background:#f5f7fa;border-radius:10px'>"
            "<input data-figma-node='30:3' placeholder='Ask agent anything...' style='border:0;background:transparent;font-size:14px;width:460px' />"
            "<button type='button' data-figma-node='30:4' style='width:72px;height:32px;background:#1973ff;color:#fff;border:0;border-radius:6px;cursor:pointer'><span data-figma-node='30:5'>发送</span></button>"
            "</div>"
            "<div data-figma-node='30:6' role='tablist' style='display:flex;gap:12px;margin-top:16px'>"
            "<div role='tab' tabindex='0' data-figma-node='30:7' style='width:88px;height:36px;background:#e6f0ff;border-radius:18px;cursor:pointer'><span data-figma-node='30:8'>推荐</span></div>"
            "<a href='#all' data-figma-node='30:9' style='width:88px;height:28px;background:#f2f3f5;border-radius:6px;text-decoration:none'><span data-figma-node='30:10'>View All</span></a>"
            "</div></div></body></html>"
        )
        live_file = self.root / "agent_live.html"
        live_file.write_text(live_html, encoding="utf-8")

        run = subprocess.run([
            sys.executable, "-B", str(SCRIPTS / "measure.py"),
            "--design", str(ddir), "--url", live_file.as_uri(), "--project", str(self.root), "--json",
        ], capture_output=True, text=True, timeout=240)
        self.assertEqual(run.returncode, 0, run.stderr)
        rep = json.loads(run.stdout)
        self.assertEqual(rep["properties"].get("deadControls"), [])
        self.assertFalse(any("INTERACTION WARNING" in iss for iss in rep["issues"]))


class BatchAndVisualCompareTest(TempProject):
    def _setup_coupon_design(self):
        examples = SCRIPTS.parent / "examples" / "coupon-card"
        code, _ = quiet(figma_fetch.main, [
            "--from-json", str(examples / "figma-nodes.json"),
            "--reference", str(examples / "reference.png"),
            "--project", str(self.root),
        ])
        self.assertEqual(code, 0)
        return self.root / ".d2c" / "EXAMPLEcoupon_1-1", examples

    def test_compose_comparison_creates_triptych_and_caps_oversized_width(self):
        from lib import pixels
        ref = Image.new("RGBA", (720, 400), (255, 255, 255, 255))
        act = Image.new("RGBA", (720, 400), (240, 245, 255, 255))
        diff = pixels.heatmap(ref, act)
        comp = pixels.compose_comparison(ref, act, diff)
        self.assertGreater(comp.size[0], 720 * 2)
        self.assertGreater(comp.size[1], 400)

        huge_ref = Image.new("RGBA", (2880, 1800), (20, 20, 24, 255))
        huge_act = Image.new("RGBA", (2880, 1800), (30, 20, 24, 255))
        huge_diff = pixels.heatmap(huge_ref, huge_act)
        huge_comp = pixels.compose_comparison(huge_ref, huge_act, huge_diff)
        self.assertLessEqual(huge_comp.size[0], 2850)

    def test_measure_outputs_compare_png_visual_focus_and_single_browser_for_responsive(self):
        if not _browser_available():
            self.skipTest("Chromium not available")
        ddir, examples = self._setup_coupon_design()
        run = subprocess.run([
            sys.executable, "-B", str(SCRIPTS / "measure.py"),
            "--design", str(ddir),
            "--url", (examples / "buggy.html").as_uri(),
            "--responsive", "1280x800,1920x1080",
            "--project", str(self.root), "--json",
        ], capture_output=True, text=True, timeout=240)
        self.assertEqual(run.returncode, 0, run.stderr)
        rep = json.loads(run.stdout)
        self.assertEqual(rep["measurement"].get("browserLaunches"), 1)
        comp_rel = rep["files"].get("compare")
        self.assertTrue(comp_rel and (self.root / comp_rel).is_file())
        self.assertTrue(rep.get("visualFocus"))
        import measure
        txt = measure.render(rep)
        self.assertIn("visual focus", txt)
        self.assertIn("compare.png", txt)

    def test_measure_batch_runs_multiple_designs_in_one_chromium_launch(self):
        if not _browser_available():
            self.skipTest("Chromium not available")
        ddir, examples = self._setup_coupon_design()
        cases = [
            {"id": "T1-correct", "design": str(ddir), "url": (examples / "correct.html").as_uri()},
            {"id": "T2-buggy", "design": str(ddir), "url": (examples / "buggy.html").as_uri()},
        ]
        cases_file = self.root / "batch_cases.json"
        cases_file.write_text(json.dumps(cases), encoding="utf-8")

        run = subprocess.run([
            sys.executable, "-B", str(SCRIPTS / "measure.py"),
            "--batch", str(cases_file), "--project", str(self.root), "--json",
        ], capture_output=True, text=True, timeout=240)
        self.assertEqual(run.returncode, 0, run.stderr)
        batch_rep = json.loads(run.stdout)
        self.assertEqual(batch_rep["browserLaunches"], 1)
        self.assertEqual(len(batch_rep["results"]), 2)
        by_id = {r["id"]: r for r in batch_rep["results"]}
        self.assertEqual(by_id["T1-correct"]["conclusion"], "RESTORED_WITH_GAPS" if by_id["T1-correct"].get("unmeasured") else "RESTORED")
        self.assertIn(by_id["T1-correct"]["conclusion"], ("RESTORED", "RESTORED_WITH_GAPS"))
        self.assertEqual(by_id["T2-buggy"]["conclusion"], "NOT_RESTORED")

    def test_all_python_modules_support_python39_annotations_and_import(self):
        py_files = sorted(p for p in SCRIPTS.rglob("*.py") if p.name != "__init__.py")
        missing_future = [
            str(p.relative_to(SCRIPTS)) for p in py_files
            if "from __future__ import annotations" not in p.read_text(encoding="utf-8")
        ]
        self.assertEqual(missing_future, [], f"Missing 'from __future__ import annotations' (breaks Python 3.9): {missing_future}")
        sys_py39 = Path("/usr/bin/python3")
        if sys_py39.is_file():
            cmd = (
                f"import py_compile, pathlib, sys; sys.path.insert(0, {str(SCRIPTS)!r}); "
                f"[py_compile.compile(str(p), doraise=True) for p in pathlib.Path({str(SCRIPTS)!r}).rglob('*.py')]; "
                "import clean_markers, detect_project, figma_index; "
                "from lib import common, design_ir, figma_api, figma_fidelity, graphics, node_classifier, outline, property_diff, responsive, skeleton, style_css, verdict"
            )
            r = subprocess.run([str(sys_py39), "-B", "-c", cmd], capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_freeform_container_with_background_inflow_and_overlay_handles_none_flow_css(self):
        payload = {
            "name": "OverlayCrashRepro",
            "fileKey": "OVCRASH",
            "nodes": {"40:1": {"document": {
                "id": "40:1", "name": "Hero Card", "type": "FRAME", "visible": True,
                "absoluteBoundingBox": {"x": 0, "y": 0, "width": 600, "height": 300},
                "children": [
                    {
                        # Background plate (>= 90% cover, no text, behind content)
                        "id": "40:2", "name": "Bg Plate", "type": "RECTANGLE", "visible": True,
                        "absoluteBoundingBox": {"x": 0, "y": 0, "width": 600, "height": 300},
                        "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.1, "g": 0.1, "b": 0.15, "a": 1}}],
                    },
                    {
                        # In-flow column item 1
                        "id": "40:3", "name": "Header Row", "type": "FRAME", "visible": True,
                        "absoluteBoundingBox": {"x": 24, "y": 24, "width": 400, "height": 48},
                        "children": [{
                            "id": "40:4", "name": "Title", "type": "TEXT", "visible": True,
                            "characters": "Agent Workspace",
                            "absoluteBoundingBox": {"x": 24, "y": 32, "width": 200, "height": 28},
                            "style": {"fontFamily": "Inter", "fontSize": 20, "fontWeight": 600, "lineHeightPx": 28},
                        }],
                    },
                    {
                        # In-flow column item 2
                        "id": "40:5", "name": "Body Row", "type": "FRAME", "visible": True,
                        "absoluteBoundingBox": {"x": 24, "y": 96, "width": 520, "height": 120},
                        "children": [{
                            "id": "40:6", "name": "Desc", "type": "TEXT", "visible": True,
                            "characters": "Build faster",
                            "absoluteBoundingBox": {"x": 24, "y": 104, "width": 160, "height": 22},
                            "style": {"fontFamily": "Inter", "fontSize": 14, "fontWeight": 400, "lineHeightPx": 22},
                        }],
                    },
                    {
                        # Floating badge overlapping Header Row (> 30% overlap of badge area, placed AFTER content -> overlay!)
                        "id": "40:7", "name": "New Badge", "type": "FRAME", "visible": True,
                        "absoluteBoundingBox": {"x": 360, "y": 20, "width": 64, "height": 28},
                        "fills": [{"type": "SOLID", "visible": True, "color": {"r": 1, "g": 0.3, "b": 0.2, "a": 1}}],
                        "children": [],
                    },
                ],
            }}},
        }
        src = self.root / "ov_crash.json"
        src.write_text(json.dumps(payload), encoding="utf-8")
        code, _ = quiet(figma_fetch.main, ["--from-json", str(src), "--no-reference", "--project", str(self.root)])
        self.assertEqual(code, 0)
        ddir = self.root / ".d2c" / "OVCRASH_40-1"
        outline_txt = (ddir / "outline.txt").read_text(encoding="utf-8")
        self.assertIn("z-index: 1", outline_txt)
        self.assertIn("z-index: 2", outline_txt)


class ProjectResponsiveAndFreeformTest(TempProject):
    def test_detect_project_infers_fill_vs_capped_vs_unknown_from_project_code(self):
        # Case A: Fluid dashboard shell (sidebar + flex:1 content + width:100% pages)
        proj_a = self.root / "proj_fill"
        (proj_a / "src" / "layouts").mkdir(parents=True)
        (proj_a / "src" / "pages" / "home").mkdir(parents=True)
        (proj_a / "package.json").write_text(json.dumps({"name": "fill-app", "dependencies": {"react": "^18.2.0"}}), encoding="utf-8")
        (proj_a / "src" / "layouts" / "DashboardLayout.module.less").write_text(
            ".sider { width: 200px; flex-shrink: 0; }\n.content { flex: 1; width: 100%; padding: 0 24px; }\n",
            encoding="utf-8",
        )
        (proj_a / "src" / "pages" / "home" / "index.module.less").write_text(
            ".hotTools { width: 100%; display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); }\n",
            encoding="utf-8",
        )
        info_a = detect_project.detect(proj_a, proj_a)
        la_a = info_a["layoutAdaptation"]
        self.assertEqual(la_a.get("detectedStrategy"), "fill")
        self.assertTrue(la_a.get("evidence"))

        # Case B: Capped centered website shell (max-width: 1200px; margin: 0 auto)
        proj_b = self.root / "proj_capped"
        (proj_b / "src" / "layouts").mkdir(parents=True)
        (proj_b / "package.json").write_text(json.dumps({"name": "cap-site", "dependencies": {"vue": "^3.4.0"}}), encoding="utf-8")
        (proj_b / "src" / "layouts" / "MainLayout.css").write_text(
            ".main-container { width: 100%; max-width: 1200px; margin: 0 auto; padding: 0 20px; }\n",
            encoding="utf-8",
        )
        info_b = detect_project.detect(proj_b, proj_b)
        la_b = info_b["layoutAdaptation"]
        self.assertEqual(la_b.get("detectedStrategy"), "capped")
        self.assertEqual(la_b.get("detectedMaxWidth"), 1200)

        # Case C: Empty project with no layout rules -> None (must ask user, never guess Figma frame width)
        proj_c = self.root / "proj_unknown"
        proj_c.mkdir(parents=True)
        (proj_c / "package.json").write_text(json.dumps({"name": "bare-app", "dependencies": {"react": "^18.2.0"}}), encoding="utf-8")
        info_c = detect_project.detect(proj_c, proj_c)
        self.assertIsNone(info_c["layoutAdaptation"].get("detectedStrategy"))

    def test_freeform_blindbox_groups_panel_plates_splits_row_bands_and_emits_fluid_css(self):
        cards = []
        for idx in range(10):
            col, row = idx % 5, idx // 5
            cards.append({
                "id": f"60:{100 + idx}", "name": f"Card {idx + 1:02d}", "type": "FRAME", "visible": True,
                "absoluteBoundingBox": {"x": 580 + col * 142, "y": 130 + row * 204, "width": 130, "height": 192},
                "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.4, "g": 0.14, "b": 0.12, "a": 1}}],
                "cornerRadius": 10,
                "children": [],
            })
        payload = {
            "name": "FreeformBlindBox",
            "fileKey": "FFBOX",
            "nodes": {"60:1": {"document": {
                "id": "60:1", "name": "Mystery Box Banner", "type": "FRAME", "visible": True,
                "absoluteBoundingBox": {"x": 0, "y": 0, "width": 1320, "height": 570},
                "children": [
                    {
                        # Full-bleed background plate
                        "id": "60:2", "name": "Banner Bg", "type": "RECTANGLE", "visible": True,
                        "absoluteBoundingBox": {"x": 0, "y": 0, "width": 1320, "height": 570},
                        "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.16, "g": 0.04, "b": 0.03, "a": 1}}],
                        "cornerRadius": 16,
                    },
                    {
                        # Top row band: Headline
                        "id": "60:3", "name": "Banner Title", "type": "TEXT", "visible": True,
                        "characters": "Santa's Mystery Box - Snap a photo",
                        "absoluteBoundingBox": {"x": 24, "y": 22, "width": 620, "height": 32},
                        "style": {"fontFamily": "Inter", "fontSize": 22, "fontWeight": 700, "lineHeightPx": 32},
                        "fills": [{"type": "SOLID", "visible": True, "color": {"r": 1, "g": 1, "b": 1, "a": 1}}],
                    },
                    {
                        # Orphan left panel black background RECTANGLE (NO children in Figma! Siblings sit inside its bounds!)
                        "id": "60:10", "name": "Left Panel Bg", "type": "RECTANGLE", "visible": True,
                        "absoluteBoundingBox": {"x": 24, "y": 72, "width": 512, "height": 474},
                        "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.1, "g": 0.05, "b": 0.05, "a": 0.85}}],
                        "cornerRadius": 14,
                    },
                    {
                        # Sibling sitting inside Left Panel Bg (x=44..220, y=92..116)
                        "id": "60:11", "name": "Section Label", "type": "TEXT", "visible": True,
                        "characters": "Choose a gift",
                        "absoluteBoundingBox": {"x": 44, "y": 92, "width": 160, "height": 24},
                        "style": {"fontFamily": "Inter", "fontSize": 16, "fontWeight": 600, "lineHeightPx": 24},
                        "fills": [{"type": "SOLID", "visible": True, "color": {"r": 1, "g": 1, "b": 1, "a": 1}}],
                    },
                    {
                        # Sibling button sitting inside Left Panel Bg (x=44..516, y=482..526)
                        "id": "60:12", "name": "Generate Action", "type": "FRAME", "visible": True,
                        "absoluteBoundingBox": {"x": 44, "y": 482, "width": 472, "height": 44},
                        "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.98, "g": 0.82, "b": 0.45, "a": 1}}],
                        "cornerRadius": 22,
                        "children": [{
                            "id": "60:13", "name": "Btn Text", "type": "TEXT", "visible": True,
                            "characters": "234 Generate",
                            "absoluteBoundingBox": {"x": 220, "y": 493, "width": 110, "height": 22},
                            "style": {"fontFamily": "Inter", "fontSize": 15, "fontWeight": 600, "lineHeightPx": 22},
                        }],
                    },
                    {
                        # Right panel container (x=556..1296, y=72..546) with 5x2 freeform card grid
                        "id": "60:30", "name": "Right Gallery Panel", "type": "FRAME", "visible": True,
                        "absoluteBoundingBox": {"x": 556, "y": 72, "width": 740, "height": 474},
                        "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.12, "g": 0.05, "b": 0.05, "a": 0.85}}],
                        "cornerRadius": 14,
                        "children": [
                            {
                                "id": "60:31", "name": "Gallery Header", "type": "TEXT", "visible": True,
                                "characters": "Gift gallery",
                                "absoluteBoundingBox": {"x": 580, "y": 90, "width": 140, "height": 24},
                                "style": {"fontFamily": "Inter", "fontSize": 16, "fontWeight": 600, "lineHeightPx": 24},
                            },
                            {
                                "id": "60:32", "name": "Cards Area", "type": "FRAME", "visible": True,
                                "absoluteBoundingBox": {"x": 580, "y": 130, "width": 698, "height": 396},
                                "children": cards,
                            },
                        ],
                    },
                    {
                        # Top-right Santa mascot overlay (x=1040..1290 -> right=30px, much closer to right edge than left!)
                        "id": "60:90", "name": "Santa Mascot", "type": "RECTANGLE", "visible": True,
                        "absoluteBoundingBox": {"x": 1040, "y": 4, "width": 250, "height": 76},
                        "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.9, "g": 0.2, "b": 0.2, "a": 1}}],
                    },
                ],
            }}},
        }
        src = self.root / "ff_blindbox.json"
        src.write_text(json.dumps(payload), encoding="utf-8")
        code, _ = quiet(figma_fetch.main, ["--from-json", str(src), "--no-reference", "--project", str(self.root)])
        self.assertEqual(code, 0)
        ddir = self.root / ".d2c" / "FFBOX_60-1"
        skel = (ddir / "skeleton.html").read_text(encoding="utf-8")

        # 1) Full-bleed background uses inset: 0 / width: 100% instead of locked 1320px
        self.assertRegex(skel, r"\.n-60-2\s*\{[^}]*inset:\s*0")
        # 2) Orphan Left Panel Bg (60:10) now wraps 60:11 and 60:12 as real DOM descendants!
        idx_panel_open = skel.index('data-figma-node="60:10"')
        idx_label = skel.index('data-figma-node="60:11"')
        idx_btn = skel.index('data-figma-node="60:12"')
        idx_right = skel.index('data-figma-node="60:30"')
        self.assertLess(idx_panel_open, idx_label)
        self.assertLess(idx_label, idx_btn)
        self.assertLess(idx_btn, idx_right)
        # 3) 2D Row-Band split: Left Panel (60:10) and Right Panel (60:30) use proportional flex, NOT position: absolute!
        self.assertNotRegex(skel, r"\.n-60-10\s*\{[^}]*position:\s*absolute")
        self.assertNotRegex(skel, r"\.n-60-30\s*\{[^}]*position:\s*absolute")
        self.assertRegex(skel, r"\.n-60-10\s*\{[^}]*flex:\s*512\s+1\s+0%")
        self.assertRegex(skel, r"\.n-60-30\s*\{[^}]*flex:\s*740\s+1\s+0%")
        # 4) 5x2 card grid emits responsive repeat(5, minmax(0, 1fr)), NOT repeat(5, 130px)
        self.assertIn("repeat(5, minmax(0, 1fr))", skel)
        # 5) Top-right Santa mascot anchors to right: 30px instead of left: 1040px
        self.assertRegex(skel, r"\.n-60-90\s*\{[^}]*right:\s*30px")

    def test_responsive_auto_uses_project_detected_fill_instead_of_excusing_centered_frame_lock(self):
        from lib import responsive
        # Project was detected as 'fill' in .d2c/project.json
        (self.root / ".d2c").mkdir(parents=True, exist_ok=True)
        (self.root / ".d2c" / "project.json").write_text(
            json.dumps({"layoutAdaptation": {"detectedStrategy": "fill", "evidence": ["src/layouts/Dashboard.less"]}}),
            encoding="utf-8",
        )
        # AI wrongly centered a 1320px box on a 1600px viewport (left=140, width=1320 -> 82.5% < 90%)
        wrong_centered_base = {
            "box": {"x": 140, "y": 0, "width": 1320, "height": 570},
            "descendants": [{"nodeId": "1:1", "bounds": {"x": 0, "y": 0, "width": 1320, "height": 570},
                             "viewportBounds": {"x": 140, "y": 0, "width": 1320, "height": 570}}],
        }
        tiers, rule = responsive.resolve_tiers_and_rule("auto", "auto", {"width": 1600, "height": 900},
                                                        wrong_centered_base, self.root)
        self.assertEqual(rule["strategy"], "fill")
        wrong_wide = {
            "box": {"x": 300, "y": 0, "width": 1320, "height": 570},
            "descendants": [{"nodeId": "1:1", "bounds": {"x": 0, "y": 0, "width": 1320, "height": 570},
                             "viewportBounds": {"x": 300, "y": 0, "width": 1320, "height": 570}}],
        }
        checked = responsive.check_tier(wrong_centered_base, wrong_wide, {"width": 1920, "height": 1080}, "1:1",
                                        source_viewport={"width": 1600, "height": 900}, rule=rule)
        self.assertIn("responsive-not-full-width", {i["kind"] for i in checked["issues"]})

    def test_measure_catches_host_sibling_width_mismatch_and_panel_overflow_and_accepts_fluid_host(self):
        if not _browser_available():
            self.skipTest("Chromium not available")
        payload = {
            "name": "HostBanner",
            "fileKey": "HOSTB",
            "nodes": {"70:1": {"document": {
                "id": "70:1", "name": "Banner", "type": "FRAME", "visible": True,
                "layoutMode": "HORIZONTAL", "itemSpacing": 20,
                "paddingTop": 20, "paddingRight": 20, "paddingBottom": 20, "paddingLeft": 20,
                "absoluteBoundingBox": {"x": 0, "y": 0, "width": 1320, "height": 200},
                "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.16, "g": 0.04, "b": 0.03, "a": 1}}],
                "cornerRadius": 16,
                "children": [
                    {
                        "id": "70:2", "name": "Left Panel", "type": "FRAME", "visible": True,
                        "absoluteBoundingBox": {"x": 20, "y": 20, "width": 500, "height": 160},
                        "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.1, "g": 0.05, "b": 0.05, "a": 1}}],
                        "cornerRadius": 12,
                        "children": [{
                            "id": "70:3", "name": "Action Button", "type": "FRAME", "visible": True,
                            "absoluteBoundingBox": {"x": 40, "y": 116, "width": 460, "height": 44},
                            "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.98, "g": 0.82, "b": 0.45, "a": 1}}],
                            "cornerRadius": 22,
                            "children": [{
                                "id": "70:4", "name": "Label", "type": "TEXT", "visible": True,
                                "characters": "Generate",
                                "absoluteBoundingBox": {"x": 230, "y": 127, "width": 80, "height": 22},
                                "style": {"fontFamily": "Inter", "fontSize": 15, "fontWeight": 600, "lineHeightPx": 22},
                                "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.2, "g": 0.1, "b": 0.04, "a": 1}}],
                            }],
                        }],
                    },
                    {
                        "id": "70:5", "name": "Right Panel", "type": "FRAME", "visible": True,
                        "absoluteBoundingBox": {"x": 540, "y": 20, "width": 760, "height": 160},
                        "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.12, "g": 0.05, "b": 0.05, "a": 1}}],
                        "cornerRadius": 12,
                        "children": [],
                    },
                ],
            }}},
        }
        src = self.root / "host_banner.json"
        src.write_text(json.dumps(payload), encoding="utf-8")
        ref = self.root / "host_banner_ref.png"
        Image.new("RGBA", (2640, 400), (41, 10, 8, 255)).save(ref)
        quiet(figma_fetch.main, ["--from-json", str(src), "--reference", str(ref), "--project", str(self.root)])
        ddir = self.root / ".d2c" / "HOSTB_70-1"

        # 1) Bad implementation in a 1920px host page with 200px sidebar:
        #    - Sibling "热门工具" fills 1672px, while Banner locks max-width: 1320px; margin: 0 auto!
        #    - Action Button (width: 560px) punctures outside Left Panel (width: 500px)!
        bad_host = self.root / "bad_host.html"
        bad_host.write_text(
            "<!doctype html><html><body style='margin:0;display:flex;font-family:Inter,sans-serif'>"
            "<aside style='width:200px;flex-shrink:0;background:#fff'>Nav</aside>"
            "<main style='flex:1;padding:24px;box-sizing:border-box'>"
            "<section data-figma-node='70:1' style='width:100%;max-width:1320px;margin:0 auto;height:200px;padding:20px;box-sizing:border-box;display:flex;gap:20px;background:rgb(41,10,8);border-radius:16px'>"
            "<div data-figma-node='70:2' style='width:500px;height:160px;background:rgb(26,13,13);border-radius:12px;padding:20px;box-sizing:border-box'>"
            "<button type='button' data-figma-node='70:3' style='width:560px;height:44px;background:rgb(250,209,115);border:0;border-radius:22px;cursor:pointer'><span data-figma-node='70:4' style='font-size:15px;font-weight:600;line-height:22px;color:rgb(51,26,10)'>Generate</span></button>"
            "</div>"
            "<div data-figma-node='70:5' style='flex:1;height:160px;background:rgb(31,13,13);border-radius:12px'></div>"
            "</section>"
            "<section class='hot-tools' style='width:100%;height:180px;margin-top:24px;background:#eef3ff'>热门工具</section>"
            "</main></body></html>",
            encoding="utf-8",
        )
        run_bad = subprocess.run([
            sys.executable, "-B", str(SCRIPTS / "measure.py"),
            "--design", str(ddir), "--url", bad_host.as_uri(), "--viewport", "1920x1080",
            "--project", str(self.root), "--json",
        ], capture_output=True, text=True, timeout=240)
        self.assertEqual(run_bad.returncode, 0, run_bad.stderr)
        rep_bad = json.loads(run_bad.stdout)
        self.assertEqual(rep_bad["conclusion"], "NOT_RESTORED")
        self.assertTrue(any("HOST_WIDTH_MISMATCH" in i for i in rep_bad["issues"]), rep_bad["issues"])
        self.assertTrue(any("PANEL_OVERFLOW" in i for i in rep_bad["issues"]), rep_bad["issues"])

        # 2) Good fluid implementation in the same 1920px host page:
        #    - Banner fills 1672px matching sibling "热门工具"; panels scale proportionally; button stays inside panel!
        good_host = self.root / "good_host.html"
        good_host.write_text(
            "<!doctype html><html><body style='margin:0;display:flex;font-family:Inter,sans-serif'>"
            "<aside style='width:200px;flex-shrink:0;background:#fff'>Nav</aside>"
            "<main style='flex:1;padding:24px;box-sizing:border-box'>"
            "<section data-figma-node='70:1' style='width:100%;min-width:0;height:200px;padding:20px;box-sizing:border-box;display:flex;gap:20px;background:rgb(41,10,8);border-radius:16px'>"
            "<div data-figma-node='70:2' style='flex:500 1 0%;min-width:0;height:160px;background:rgb(26,13,13);border-radius:12px;padding:20px;box-sizing:border-box;display:flex;align-items:flex-end'>"
            "<button type='button' data-figma-node='70:3' style='width:100%;height:44px;background:rgb(250,209,115);border:0;border-radius:22px;cursor:pointer'><span data-figma-node='70:4' style='font-size:15px;font-weight:600;line-height:22px;color:rgb(51,26,10)'>Generate</span></button>"
            "</div>"
            "<div data-figma-node='70:5' style='flex:760 1 0%;min-width:0;height:160px;background:rgb(31,13,13);border-radius:12px'></div>"
            "</section>"
            "<section class='hot-tools' style='width:100%;height:180px;margin-top:24px;background:#eef3ff'>热门工具</section>"
            "</main></body></html>",
            encoding="utf-8",
        )
        run_good = subprocess.run([
            sys.executable, "-B", str(SCRIPTS / "measure.py"),
            "--design", str(ddir), "--url", good_host.as_uri(), "--viewport", "1920x1080",
            "--project", str(self.root), "--json",
        ], capture_output=True, text=True, timeout=240)
        self.assertEqual(run_good.returncode, 0, run_good.stderr)
        rep_good = json.loads(run_good.stdout)
        self.assertEqual(rep_good["conclusion"], "RESTORED_WITH_GAPS", rep_good)
        self.assertFalse(any("HOST_WIDTH_MISMATCH" in i for i in rep_good["issues"]))
        self.assertFalse(any("PANEL_OVERFLOW" in i for i in rep_good["issues"]))


class ComponentSelectionFactsTest(TempProject):
    def _instance_payload(self):
        return {
            "fileKey": "COMPSEL",
            "nodes": {"80:1": {
                "document": {
                    "id": "80:1", "name": "Prompt Box", "type": "FRAME", "visible": True,
                    "layoutMode": "HORIZONTAL", "itemSpacing": 8,
                    "absoluteBoundingBox": {"x": 0, "y": 0, "width": 360, "height": 48},
                    "children": [
                        {
                            # Designer renamed the layer; only the top-level dictionaries reveal it is a Select
                            "id": "80:2", "name": "Seedance2.0", "type": "INSTANCE", "visible": True,
                            "componentId": "9:11",
                            "componentProperties": {
                                "Size": {"type": "VARIANT", "value": "Small"},
                                "Label": {"type": "TEXT", "value": "Seedance2.0"},
                            },
                            "absoluteBoundingBox": {"x": 0, "y": 0, "width": 132, "height": 32},
                            "children": [],
                        },
                        {
                            "id": "80:3", "name": "Frame 427319", "type": "INSTANCE", "visible": True,
                            "componentId": "9:21",
                            "absoluteBoundingBox": {"x": 140, "y": 0, "width": 120, "height": 32},
                            "children": [],
                        },
                    ],
                },
                "components": {
                    "9:11": {"key": "k1", "name": "Size=Small, Type=Borderless", "componentSetId": "9:10"},
                    "9:21": {"key": "k2", "name": "State=Active, Shape=Pill", "componentSetId": "9:20"},
                },
                "componentSets": {
                    "9:10": {"key": "s1", "name": "Select"},
                    "9:20": {"key": "s2", "name": "PillTabs"},
                },
            }},
        }

    def test_instance_main_component_set_name_and_variants_are_backfilled(self):
        src = self.root / "compsel.json"
        src.write_text(json.dumps(self._instance_payload()), encoding="utf-8")
        code, out = quiet(figma_fetch.main, ["--from-json", str(src), "--no-reference", "--project", str(self.root)])
        self.assertEqual(code, 0)
        ddir = self.root / ".d2c" / "COMPSEL_80-1"
        design = json.loads((ddir / "design.json").read_text(encoding="utf-8"))
        by_id = {n["id"]: n for n in design_walk(design["roots"])}
        sel = by_id["80:2"]["component"]
        self.assertEqual(sel["componentSetName"], "Select")
        self.assertEqual(sel["componentName"], "Size=Small, Type=Borderless")
        # componentProperties VARIANT value wins, main component name fills the rest
        self.assertEqual(sel["variantProperties"], {"Size": "Small", "Type": "Borderless"})
        self.assertEqual(by_id["80:3"]["component"]["variantProperties"], {"State": "Active", "Shape": "Pill"})
        outline_txt = (ddir / "outline.txt").read_text(encoding="utf-8")
        self.assertRegex(outline_txt, r'#80:2 INSTANCE "Seedance2\.0".*main="Select"')
        skel = (ddir / "skeleton.html").read_text(encoding="utf-8")
        self.assertIn('main="Select"', skel)
        self.assertIn('main="PillTabs"', skel)
        self.assertIn("Seedance2.0 (main: Select)", json.loads(out)["componentInstances"])

    def test_detect_project_extracts_prop_types_and_extends(self):
        (self.root / "package.json").write_text(json.dumps({"dependencies": {"react": "^18.3.0", "antd": "^5.20.0"}}))
        btn_dir = self.root / "src/components/BrandButton"
        btn_dir.mkdir(parents=True)
        (btn_dir / "index.tsx").write_text(
            "import type { ButtonProps as AntButtonProps } from 'antd';\n"
            "export interface BrandButtonProps extends Omit<AntButtonProps, 'color'>, CommonProps {\n"
            "  color?: AntButtonProps['color'] | 'ai' | 'cyan';\n"
            "  size?:\n"
            "    | 'small'\n"
            "    | 'middle'\n"
            "    | 'large';\n"
            "  onClick?: (e: MouseEvent) => void;\n"
            "}\n"
            "export const BrandButton = (props: BrandButtonProps) => null;\n",
            encoding="utf-8",
        )
        (self.root / "src/components/PillSwitch.vue").write_text(
            "<script setup lang='ts'>\n"
            "defineProps<{ tone?: 'blue' | 'dark'; items: string[] }>()\n"
            "</script>\n<template><div><slot /></div></template>\n",
            encoding="utf-8",
        )
        code, stdout = quiet(detect_project.main, [str(self.root)])
        self.assertEqual(code, 0)
        by_name = {c["name"]: c for c in json.loads(stdout)["localComponents"]}
        btn = by_name["BrandButton"]
        self.assertEqual(btn["props"], ["color", "size", "onClick"])
        self.assertEqual(btn["propTypes"]["color"], "AntButtonProps['color'] | 'ai' | 'cyan'")
        self.assertEqual(btn["propTypes"]["size"], "| 'small' | 'middle' | 'large'")
        self.assertEqual(btn["extends"], ["Omit<AntButtonProps, 'color'>", "CommonProps"])
        self.assertEqual(by_name["PillSwitch"]["propTypes"]["tone"], "'blue' | 'dark'")

    def test_skeleton_select_and_tab_controls_carry_reuse_hints(self):
        payload = self._instance_payload()
        doc = payload["nodes"]["80:1"]["document"]
        doc["children"][0]["name"] = "Model Select"
        doc["children"][1]["name"] = "Tab Item"
        src = self.root / "compsel_hint.json"
        src.write_text(json.dumps(payload), encoding="utf-8")
        quiet(figma_fetch.main, ["--from-json", str(src), "--no-reference", "--project", str(self.root)])
        skel = (self.root / ".d2c" / "COMPSEL_80-1" / "skeleton.html").read_text(encoding="utf-8")
        self.assertIn("REUSE HINT (select)", skel)
        self.assertIn("REUSE HINT (tab)", skel)

    def test_detect_project_prioritizes_workspace_ui_and_annotates_library_roles(self):
        (self.root / "package.json").write_text(json.dumps({
            "name": "app-monorepo",
            "dependencies": {"react": "^18.3.0", "antd": "^5.20.0", "@acme/ui": "workspace:*"},
        }), encoding="utf-8")
        # 45 app-level business shared components that previously pushed workspace UI out of brief[:40]
        biz_dir = self.root / "src/components"
        biz_dir.mkdir(parents=True)
        for idx in range(45):
            (biz_dir / f"BizWidget{idx:02d}.tsx").write_text(
                f"export const BizWidget{idx:02d} = ({{ label }}: {{ label: string }}) => <div>{{label}}</div>;\n",
                encoding="utf-8",
            )
        ws_ui = self.root / "packages/ui"
        (ws_ui / "src/components/Button").mkdir(parents=True)
        (ws_ui / "src/components/Modal").mkdir(parents=True)
        (ws_ui / "package.json").write_text(json.dumps({"name": "@acme/ui", "version": "0.1.0"}), encoding="utf-8")
        (ws_ui / "src/components/Button/Button.tsx").write_text(
            "import type { ButtonProps as AntButtonProps } from 'antd';\n"
            "export type ButtonProps = Omit<AntButtonProps, 'size'> & { size?: 'small' | 'large' };\n"
            "export const Button = (props: ButtonProps) => null;\n",
            encoding="utf-8",
        )
        (ws_ui / "src/components/Modal/Modal.tsx").write_text(
            "export interface ModalProps { open?: boolean }\n"
            "export const Modal = (props: ModalProps) => null;\n",
            encoding="utf-8",
        )

        code, stdout = quiet(detect_project.main, [str(self.root)])
        self.assertEqual(code, 0)
        brief = json.loads(stdout)
        self.assertEqual(brief["localComponentsTotal"], 47)
        # Workspace UI package components must sit at the front of localComponents so brief[:40] never drops them
        top_two = brief["localComponents"][:2]
        self.assertEqual([c["name"] for c in top_two], ["Button", "Modal"])
        self.assertTrue(all(c.get("package") == "@acme/ui" for c in top_two))

        ui_by_pkg = {u["package"]: u for u in brief["uiLibraries"]}
        self.assertEqual(ui_by_pkg["@acme/ui"].get("role"), "workspace-wrapper")
        self.assertEqual(ui_by_pkg["antd"].get("role"), "base-library")
        self.assertTrue(ui_by_pkg["antd"].get("cssWhere"))

        # Verify antd v4 does NOT get cssWhere=True
        (self.root / "package.json").write_text(json.dumps({
            "name": "legacy-app",
            "dependencies": {"react": "^18.2.0", "antd": "^4.24.8"},
        }), encoding="utf-8")
        shutil.rmtree(ws_ui)
        code_v4, stdout_v4 = quiet(detect_project.main, [str(self.root)])
        self.assertEqual(code_v4, 0)
        antd_v4 = json.loads(stdout_v4)["uiLibraries"][0]
        self.assertEqual(antd_v4.get("role"), "base-library")
        self.assertFalse(antd_v4.get("cssWhere", False))

    def test_selection_doc_defines_reuse_ladder_and_report_line(self):
        doc = (SKILL / "references" / "component-selection.md").read_text(encoding="utf-8")
        for marker in ("L1", "L2", "L3", "L4", "Dropdown", "Upload", 'type="text"', "autoInsertSpace", "&&"):
            self.assertIn(marker, doc)
        self.assertNotIn("必须走 L4 的情况", doc)
        self.assertLessEqual(len(doc.splitlines()), 125)
        skill_md = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        self.assertLess(doc.index("`localComponents`"), doc.index("### 业务组件拆分"))
        self.assertLess(doc.index("### 业务组件拆分"), doc.index("### 逐控件选型"))
        self.assertLess(doc.index("### 逐控件选型"), doc.index("## 2. 四级复用阶梯"))
        self.assertLess(doc.index("## 7."), doc.index("### 拆分复核"))
        self.assertIn("references/component-selection.md#拆分复核", skill_md)
        self.assertIn("组件选型：", skill_md)
        self.assertNotIn("必须按 `skeleton.html` 原生实现", skill_md)


class AuthSessionMeasureTest(TempProject):
    def test_invalid_header_or_missing_storage_state_raises_clear_error(self):
        ddir, _ = self.fetch_example()
        import measure
        with self.assertRaises(SkillError) as ctx_hdr:
            measure.main(["--design", str(ddir), "--url", "http://127.0.0.1:9/p", "--header", "BrokenHeaderNoColon",
                          "--project", str(self.root)])
        self.assertEqual(ctx_hdr.exception.code, "ARGUMENT_INVALID")

        with self.assertRaises(SkillError) as ctx_ss:
            measure.main(["--design", str(ddir), "--url", "http://127.0.0.1:9/p",
                          "--storage-state", ".d2c/nope.json", "--project", str(self.root)])
        self.assertEqual(ctx_ss.exception.code, "STORAGE_STATE_NOT_FOUND")

    def test_storage_state_auto_discovery_and_same_origin_headers_work_without_cross_origin_leak(self):
        if not _browser_available():
            self.skipTest("Chromium not available")
        import http.server
        import threading

        # Simple 200x80 two-tone card design (non-flat so blank-image detector passes)
        payload = {
            "name": "AuthCard",
            "fileKey": "AUTHC",
            "nodes": {"90:1": {"document": {
                "id": "90:1", "name": "Card", "type": "FRAME", "visible": True,
                "absoluteBoundingBox": {"x": 0, "y": 0, "width": 200, "height": 80},
                "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.1, "g": 0.3, "b": 0.7, "a": 1}}],
                "children": [{
                    "id": "90:2", "name": "Badge", "type": "FRAME", "visible": True,
                    "absoluteBoundingBox": {"x": 20, "y": 20, "width": 60, "height": 40},
                    "fills": [{"type": "SOLID", "visible": True, "color": {"r": 0.95, "g": 0.8, "b": 0.2, "a": 1}}],
                    "children": [],
                }],
            }}},
        }
        src = self.root / "auth_card.json"
        src.write_text(json.dumps(payload), encoding="utf-8")
        ref = self.root / "auth_ref.png"
        ref_img = Image.new("RGBA", (400, 160), (26, 77, 178, 255))
        ImageDraw.Draw(ref_img).rectangle([40, 40, 159, 119], fill=(242, 204, 51, 255))
        ref_img.save(ref)
        quiet(figma_fetch.main, ["--from-json", str(src), "--reference", str(ref), "--project", str(self.root)])
        ddir = self.root / ".d2c" / "AUTHC_90-1"

        # 1x1 transparent PNG on cross-origin CDN server to verify custom auth headers NEVER leak cross-origin
        png_buf = io.BytesIO()
        Image.new("RGBA", (1, 1), (26, 77, 178, 0)).save(png_buf, format="PNG")
        tiny_png = png_buf.getvalue()
        cdn_seen_headers: list[dict] = []
        app_seen_requests: list[dict] = []

        class CdnHandler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                cdn_seen_headers.append({k.lower(): v for k, v in self.headers.items()})
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(tiny_png)

            def log_message(self, *args):
                pass

        cdn_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), CdnHandler)
        cdn_port = cdn_srv.server_address[1]
        cdn_thread = threading.Thread(target=cdn_srv.serve_forever, daemon=True)
        cdn_thread.start()

        class AppHandler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                hdrs = {k.lower(): v for k, v in self.headers.items()}
                app_seen_requests.append(hdrs)
                has_cookie = "sid=cookie-secret-99" in (hdrs.get("cookie") or "")
                has_hdr = hdrs.get("x-test-auth") == "header-secret-77"
                page_html = (
                    "<!doctype html><html><body style='margin:0'>"
                    f"<img src='http://127.0.0.1:{cdn_port}/pixel.png' style='position:fixed;left:0;top:0;width:1px;height:1px;opacity:0' />"
                    "<div id='mount'></div>"
                    "<script>"
                    f"const cookieOk = { 'true' if has_cookie else 'false' };"
                    f"const headerOk = { 'true' if has_hdr else 'false' };"
                    "const lsOk = window.localStorage.getItem('jwt_key') === 'ls-secret-88';"
                    "if ((cookieOk && lsOk) || headerOk) {"
                    "  document.getElementById('mount').innerHTML = \"<div data-figma-node='90:1' style='position:relative;width:200px;height:80px;background:rgb(26,77,178)'><div data-figma-node='90:2' style='position:absolute;left:20px;top:20px;width:60px;height:40px;background:rgb(242,204,51)'></div></div>\";"
                    "} else {"
                    "  document.getElementById('mount').innerHTML = \"<div data-figma-node='90:1' style='width:200px;height:80px;background:rgb(220,30,30)'>LOGIN REQUIRED</div>\";"
                    "}"
                    "</script></body></html>"
                )
                body = page_html.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        app_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), AppHandler)
        app_port = app_srv.server_address[1]
        app_thread = threading.Thread(target=app_srv.serve_forever, daemon=True)
        app_thread.start()
        app_url = f"http://127.0.0.1:{app_port}/dashboard"

        try:
            # Case A: Unauthenticated -> renders red LOGIN REQUIRED screen -> NOT_RESTORED
            r_unauth = subprocess.run([
                sys.executable, "-B", str(SCRIPTS / "measure.py"),
                "--design", str(ddir), "--url", app_url, "--project", str(self.root), "--json",
            ], capture_output=True, text=True, timeout=120)
            self.assertEqual(r_unauth.returncode, 0, r_unauth.stderr)
            self.assertEqual(json.loads(r_unauth.stdout)["conclusion"], "NOT_RESTORED")

            # Case B: Auto-discovered .d2c/auth.json (Playwright storageState with Cookie + localStorage)
            auth_file = self.root / ".d2c" / "auth.json"
            auth_file.write_text(json.dumps({
                "cookies": [{
                    "name": "sid", "value": "cookie-secret-99",
                    "domain": "127.0.0.1", "path": "/", "expires": -1,
                    "httpOnly": True, "secure": False, "sameSite": "Lax",
                }],
                "origins": [{
                    "origin": f"http://127.0.0.1:{app_port}",
                    "localStorage": [{"name": "jwt_key", "value": "ls-secret-88"}],
                }],
            }), encoding="utf-8")
            r_ss = subprocess.run([
                sys.executable, "-B", str(SCRIPTS / "measure.py"),
                "--design", str(ddir), "--url", app_url, "--project", str(self.root), "--json",
            ], capture_output=True, text=True, timeout=120)
            self.assertEqual(r_ss.returncode, 0, r_ss.stderr)
            rep_ss = json.loads(r_ss.stdout)
            self.assertEqual(rep_ss["conclusion"], "RESTORED", rep_ss)
            # Secrets must never leak into report.json
            self.assertNotIn("cookie-secret-99", r_ss.stdout)
            self.assertNotIn("ls-secret-88", r_ss.stdout)

            # Case C: --storage-state none + --header "X-Test-Auth: header-secret-77"
            #         authenticates same-origin app WITHOUT leaking header to cross-origin CDN!
            cdn_seen_headers.clear()
            r_hdr = subprocess.run([
                sys.executable, "-B", str(SCRIPTS / "measure.py"),
                "--design", str(ddir), "--url", app_url, "--project", str(self.root),
                "--storage-state", "none", "--header", "X-Test-Auth: header-secret-77", "--json",
            ], capture_output=True, text=True, timeout=120)
            self.assertEqual(r_hdr.returncode, 0, r_hdr.stderr)
            rep_hdr = json.loads(r_hdr.stdout)
            self.assertEqual(rep_hdr["conclusion"], "RESTORED", rep_hdr)
            self.assertTrue(cdn_seen_headers, "expected cross-origin CDN image request to fire")
            for ch in cdn_seen_headers:
                self.assertNotIn("x-test-auth", ch, "custom auth header leaked to cross-origin CDN!")
            self.assertNotIn("header-secret-77", r_hdr.stdout)
            self.assertEqual(rep_hdr["measurement"]["auth"]["headerNames"], ["X-Test-Auth"])
        finally:
            app_srv.shutdown()
            cdn_srv.shutdown()
            app_srv.server_close()
            cdn_srv.server_close()


def design_walk(roots):
    stack = list(roots)
    while stack:
        node = stack.pop()
        yield node
        stack.extend(c for c in (node.get("children") or []) if isinstance(c, dict))







if __name__ == "__main__":
    unittest.main()
