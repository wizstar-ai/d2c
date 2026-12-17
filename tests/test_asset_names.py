"""Exercise real export paths, naming evidence and manifest consumers offline."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import export_assets
import figma_fetch
from lib.common import SkillError


class Client:
    def __init__(self):
        self.content = {}
        self.calls = 0

    def images(self, key, ids, **kwargs):
        self.calls += 1
        return {nid: nid for nid in reversed(ids)}

    def image_fills(self, key):
        return {"opaque": "photo"}

    def download(self, url, path):
        path.write_bytes(self.content.get(url, f'<svg><title>{url}</title></svg>'.encode()))


class AssetNameTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.design = self.root / ".d2c" / "demo"
        self.design.mkdir(parents=True)
        self.out = self.root / "assets"
        self.client = Client()
        self.nodes = [
            {"id": "152:10978", "type": "INSTANCE", "name": "Frame", "asset": {"vectorOnlySubtree": True},
             "children": [{"id": "152:10979", "type": "VECTOR", "name": "Vector"}],
             "component": {"componentSetName": "Icon/Search", "componentName": "State=Default"}},
            {"id": "152:11283", "type": "FRAME", "name": "Badge", "asset": {"vectorOnlySubtree": True},
             "children": [{"id": "152:11284", "type": "VECTOR", "name": "Visa"}]},
            {"id": "152:10982", "type": "VECTOR", "name": "Frame 22"},
            {"id": "152:11097", "type": "ELLIPSE", "name": "Ellipse 1"},
            {"id": "152:11046", "type": "RECTANGLE", "name": "image 7",
             "fills": [{"type": "IMAGE", "imageRef": "opaque"}]},
        ]

    def export(self, names=None, args=()):
        root = {"id": "1:0", "name": "ProductGallery", "type": "FRAME", "children": self.nodes}
        doc = {"roots": [root], "meta": {"fileKey": "demo"}}
        listing = {"graphics": [{"nodeId": n["id"], "name": n["name"], "format": "svg"}
                                for n in self.nodes[:-1]],
                   "bitmapFills": [{"nodeId": self.nodes[-1]["id"], "name": self.nodes[-1]["name"],
                                    "imageRef": "opaque"}]}
        (self.design / "design.json").write_text(json.dumps(doc))
        (self.design / "graphics.json").write_text(json.dumps(listing))
        if names is not None:
            (self.design / "asset-names.json").write_text(json.dumps(names))
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.code = export_assets.main(
                ["--design", str(self.design), "--out", "assets", "--project", str(self.root), *args],
                client=self.client)
        self.summary = json.loads(output.getvalue())
        entries = json.loads((self.design / "assets.json").read_text())["assets"]
        return {item["nodeId"]: Path(item["file"]).name for item in entries}

    def test_component_child_and_reviewed_names_reach_disk_manifest_and_skeleton(self):
        files = self.export({"152:10982": "icon-cart", "152:11097": "swatch-olive",
                             "152:11046": "gallery-main"})
        self.assertEqual(files, {"152:10978": "icon-search.svg", "152:11283": "badge-visa.svg",
                                 "152:10982": "icon-cart.svg", "152:11097": "swatch-olive.svg",
                                 "152:11046": "gallery-main.png"})
        self.assertEqual(self.summary["nameReview"], [])
        for name in files.values():
            self.assertTrue((self.out / name).is_file())
            self.assertIn("assets/" + name, (self.design / "asset_manifest.txt").read_text())
            self.assertIn("assets/" + name, (self.design / "skeleton.html").read_text())

    def test_open_review_is_not_reported_as_a_complete_export(self):
        self.export()
        self.assertEqual(self.code, 1)
        self.assertEqual(self.summary["status"], "PARTIAL")
        self.assertEqual(self.summary["failed"], [])
        self.assertTrue(self.summary["nameReview"])

    def test_incremental_export_preserves_other_nodes_and_pending_reviews(self):
        before = self.export()
        pending = self.summary["nameReview"]
        self.client.content["152:10978"] = b"<svg>updated</svg>"
        after = self.export(args=("--ids", "152:10978"))
        self.assertEqual(self.code, 1)
        self.assertEqual(self.summary["nameReview"], pending)
        self.assertNotEqual(before.pop("152:10978"), after.pop("152:10978"))
        self.assertEqual(before, after)
        for filename in after.values():
            for target in ("asset_manifest.txt", "skeleton.html"):
                self.assertIn(filename, (self.design / target).read_text())

    def test_numbered_context_is_not_a_reviewed_icon_name(self):
        for placeholder in ("product-gallery-icon-2", "header-icon-1", "footer-badge-1"):
            with self.subTest(placeholder=placeholder), self.assertRaises(SkillError):
                self.export({"152:10982": placeholder})
        self.assertEqual(self.client.calls, 0)

    def test_numbered_context_from_design_also_needs_review(self):
        self.nodes[2]["name"] = "Header Icon 1"
        self.export()
        self.assertIn("152:10982", self.summary["nameReview"])

    def test_ambiguous_layers_keep_context_and_signal_review(self):
        self.nodes[-1]["name"] = "5z65fr8njxcmxrfobql1puak.png"
        files = self.export()
        self.assertEqual(set(self.summary["nameReview"]), {"152:10982", "152:11097", "152:11046"})
        for nid in self.summary["nameReview"]:
            self.assertTrue(files[nid].startswith("product-gallery-"))
            self.assertNotRegex(files[nid], "152-|frame|ellipse|5z65")
        self.assertEqual(len(set(files.values())), 5)
        self.assertEqual(self.export(), files)

    def test_distinct_bytes_never_overwrite_and_duplicates_choose_reviewed_name(self):
        self.out.mkdir()
        prior = self.out / "icon-search.svg"
        prior.write_bytes(b"existing")
        self.client.content.update({"152:10982": b"same", "152:11097": b"same"})
        files = self.export({"152:10982": "icon-cart"})
        self.assertEqual(files["152:10982"], "icon-cart.svg")
        self.assertEqual(files["152:11097"], files["152:10982"])
        self.assertEqual(files["152:10978"], "icon-search-2.svg")
        self.assertEqual(prior.read_bytes(), b"existing")
        self.assertEqual(self.export(), files)
        self.assertEqual(len(list(self.out.iterdir())), 5)

    def test_invalid_names_fail_before_network_or_writes(self):
        for invalid in ["../other", "frame-152-10978", "image-7", "a/b", "icon.svg", "", 42]:
            with self.subTest(invalid=invalid), self.assertRaises(SkillError):
                self.export({"152:10978": invalid})
        self.assertFalse(self.out.exists())
        self.assertEqual(self.client.calls, 0)

    def test_legacy_file_reuse_is_visible_and_does_not_break_existing_imports(self):
        self.out.mkdir()
        old = self.out / "frame-152-10978.svg"
        old.write_bytes(b"original")
        self.client.content["152:10978"] = b"original"
        files = self.export()
        self.assertEqual(files["152:10978"], old.name)
        self.assertIn("152:10978", self.summary["nameReview"])
        self.assertEqual(old.read_bytes(), b"original")

    def test_reviewed_collision_stays_resolved_across_exports(self):
        names = {"152:10982": "icon-cart", "152:11097": "icon-cart", "152:11046": "gallery-main"}
        files = self.export(names)
        self.assertEqual(files["152:10982"], "icon-cart.svg")
        self.assertEqual(files["152:11097"], "icon-cart-2.svg")
        self.assertEqual(self.export(), files)
        self.assertEqual(self.summary["nameReview"], [])

    def test_generic_names_without_separators(self):
        self.nodes[2]["name"] = "Frame10982"
        self.nodes[3]["name"] = "Ellipse01"
        self.nodes[4]["name"] = "Image9"
        files = self.export()
        for nid in ["152:10982", "152:11097", "152:11046"]:
            self.assertIn(nid, self.summary["nameReview"])
            self.assertNotRegex(files[nid], "frame|ellipse|image9")

    def test_component_variant_and_localized_generic_name(self):
        self.nodes[0]["component"] = {"componentSetName": "Icons", "componentName": "Property 1=Download"}
        self.nodes[2]["name"] = "图层22"
        files = self.export()
        self.assertEqual(files["152:10978"], "icon-download.svg")
        self.assertIn("152:10982", self.summary["nameReview"])
        self.assertNotIn("图层", files["152:10982"])

    def test_fetch_identifies_unresolved_graphics_before_export(self):
        box = {"x": 0, "y": 0, "width": 24, "height": 24}
        root = {"type": "FRAME", "id": "1:0", "name": "ProductGallery", "absoluteBoundingBox": box,
                "layoutMode": "HORIZONTAL", "children": [
                    {"type": "VECTOR", "id": "1:1", "name": "Frame", "absoluteBoundingBox": box},
                    {"type": "VECTOR", "id": "1:2", "name": "ArrowRight", "absoluteBoundingBox": box}]}
        ddir, summary = figma_fetch.compile_node_bundle(self.root, "demo", "1:0", {"document": root})
        graphics = json.loads((ddir / "graphics.json").read_text())["graphics"]
        self.assertEqual(summary["assetNamesToReview"], 1)
        self.assertTrue(graphics[0]["needsNameReview"])
        self.assertEqual(graphics[1]["suggestedName"], "arrow-right")
        blueprint = (ddir / "skeleton.html").read_text()
        self.assertNotIn("frame-1-1.svg", blueprint)
        self.assertIn('data-asset-node="1:1"', blueprint)
