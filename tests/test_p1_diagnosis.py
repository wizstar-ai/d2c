"""Unit tests for P1 diagnostics: non-text row-band diff diagnosis and convergence guard."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

from lib import diff_diagnosis, measure_report, pixels  # noqa: E402


class TestRowBandDiagnosis(unittest.TestCase):
    def test_identical_images_yield_none_pattern(self):
        img = Image.new("RGBA", (200, 400), (20, 20, 20, 255))
        res = diff_diagnosis.row_band_diagnosis(img, img.copy(), scale=2.0)
        self.assertEqual(res["pattern"], "none")
        self.assertEqual(res["totalChangedPixels"], 0)
        self.assertEqual(res["bands"], [])

    def test_contiguous_large_block_detects_block_shift_likely(self):
        # 200x400 @2x (= 100x200 CSS px): contiguous diff in y=120..280px (y=60..140 CSS px, 40% height)
        ref = Image.new("RGBA", (200, 400), (18, 12, 14, 255))
        act = ref.copy()
        ImageDraw.Draw(act).rectangle([20, 120, 180, 279], fill=(220, 180, 80, 255))
        res = diff_diagnosis.row_band_diagnosis(ref, act, scale=2.0)
        self.assertEqual(res["pattern"], "block-shift-likely")
        self.assertEqual(len(res["bands"]), 1)
        band = res["bands"][0]
        self.assertEqual(band["yStartCss"], 60)
        self.assertEqual(band["yEndCss"], 140)
        self.assertGreaterEqual(band["shareOfDiff"], 0.99)
        self.assertIn("y=60px", res["hint"])

    def test_narrow_isolated_band_detects_localized_bands(self):
        # 200x400 @2x: narrow 24px (12 CSS px) stripe at y=40..63
        ref = Image.new("RGBA", (200, 400), (18, 12, 14, 255))
        act = ref.copy()
        ImageDraw.Draw(act).rectangle([30, 40, 170, 63], fill=(255, 60, 60, 255))
        res = diff_diagnosis.row_band_diagnosis(ref, act, scale=2.0)
        self.assertEqual(res["pattern"], "localized-bands")
        self.assertEqual(res["bands"][0]["yStartCss"], 20)
        self.assertEqual(res["bands"][0]["yEndCss"], 32)

    def test_keep_mask_excludes_masked_dynamic_area(self):
        ref = Image.new("RGBA", (200, 400), (18, 12, 14, 255))
        act = ref.copy()
        ImageDraw.Draw(act).rectangle([10, 100, 190, 200], fill=(255, 255, 255, 255))
        keep_mask, _ = pixels.exclusion_mask((200, 400), [(10, 100, 181, 101)])
        res = diff_diagnosis.row_band_diagnosis(ref, act, scale=2.0, keep_mask=keep_mask)
        self.assertEqual(res["pattern"], "none")
        self.assertEqual(res["totalChangedPixels"], 0)


class TestConvergenceGuard(unittest.TestCase):
    @staticmethod
    def _run_doc(fidelity: float, changed: float, diffs: list[tuple[str, str]]) -> dict:
        return {
            "visual": {"fidelity": fidelity, "changedPixelRatio": changed},
            "properties": {"differences": [{"nodeId": nid, "property": prop} for nid, prop in diffs]},
        }

    def test_first_run_and_improving_and_converged(self):
        c1 = diff_diagnosis.evaluate_convergence([], {"fidelity": 0.80, "changedPixelRatio": 0.25},
                                                 {"differences": []}, "NOT_RESTORED")
        self.assertEqual(c1["status"], "FIRST_RUN")
        self.assertEqual(c1["round"], 1)

        h1 = [self._run_doc(0.80, 0.25, [("1:1", "width"), ("1:2", "color")])]
        c2 = diff_diagnosis.evaluate_convergence(
            h1, {"fidelity": 0.88, "changedPixelRatio": 0.14},
            {"differences": [{"nodeId": "1:2", "property": "color"}]}, "NOT_RESTORED",
        )
        self.assertEqual(c2["status"], "IMPROVING")
        self.assertEqual(c2["round"], 2)

        c3 = diff_diagnosis.evaluate_convergence(
            h1, {"fidelity": 0.96, "changedPixelRatio": 0.03},
            {"differences": []}, "RESTORED",
        )
        self.assertEqual(c3["status"], "CONVERGED")

    def test_regressed_detects_worse_metrics(self):
        h1 = [self._run_doc(0.88, 0.12, [("1:1", "width")])]
        c2 = diff_diagnosis.evaluate_convergence(
            h1, {"fidelity": 0.82, "changedPixelRatio": 0.20},
            {"differences": [{"nodeId": "1:1", "property": "width"}]}, "NOT_RESTORED",
        )
        self.assertEqual(c2["status"], "REGRESSED")
        self.assertIn("revert", c2["recommendation"].lower())

    def test_stalled_then_unresolved_on_round_three(self):
        h1 = [self._run_doc(0.85, 0.18, [("1:1", "width"), ("1:2", "padding")])]
        c2 = diff_diagnosis.evaluate_convergence(
            h1, {"fidelity": 0.851, "changedPixelRatio": 0.178},
            {"differences": [{"nodeId": "1:1", "property": "width"}, {"nodeId": "1:2", "property": "padding"}]},
            "NOT_RESTORED",
        )
        self.assertEqual(c2["status"], "STALLED")
        self.assertIn("1:1 width", c2["stalledProperties"])

        h2 = h1 + [self._run_doc(0.851, 0.178, [("1:1", "width"), ("1:2", "padding")])]
        c3 = diff_diagnosis.evaluate_convergence(
            h2, {"fidelity": 0.851, "changedPixelRatio": 0.178},
            {"differences": [{"nodeId": "1:1", "property": "width"}, {"nodeId": "1:2", "property": "padding"}]},
            "NOT_RESTORED",
        )
        self.assertEqual(c3["status"], "UNRESOLVED")
        self.assertEqual(c3["round"], 3)

    def test_measure_report_renders_diff_bands_and_convergence_warning(self):
        report = {
            "conclusion": "NOT_RESTORED",
            "reasons": ["changedPixelRatio 0.220 > 0.10"],
            "thresholds": {"fidelityMinimum": 0.90, "changedPixelRatioMaximum": 0.10},
            "visual": {
                "fidelity": 0.86, "changedPixelRatio": 0.22,
                "textMasked": {"fidelity": 0.87, "changedPixelRatio": 0.20},
                "diffBands": {
                    "pattern": "block-shift-likely",
                    "bands": [{"yStartCss": 60, "yEndCss": 140, "shareOfDiff": 0.85}],
                },
            },
            "measurement": {
                "url": "http://localhost:5173", "viewport": {"width": 1440, "height": 900},
                "dpr": 2, "rootSizeDelta": {"width": 0, "height": 0},
            },
            "blocks": [],
            "properties": {"differences": [], "matched": 5, "designItems": 5, "summary": []},
            "graphics": [],
            "issues": [],
            "prescriptions": [],
            "visualFocus": [],
            "unmeasured": [],
            "delta": {"fidelity": -0.03, "changedPixelRatio": 0.05, "resolved": 0, "remaining": ["a"], "new": []},
            "convergence": {"round": 2, "status": "REGRESSED", "recommendation": "revert the last edit"},
            "files": {"compare": "c.png", "diff": "d.png", "actual": "a.png", "reference": "r.png"},
        }
        text = measure_report.render(report)
        self.assertIn("non-text row bands (block-shift-likely): y=60..140px (85% of diff)", text)
        self.assertIn("CONVERGENCE [REGRESSED] (round 2): revert the last edit", text)


if __name__ == "__main__":
    unittest.main()
