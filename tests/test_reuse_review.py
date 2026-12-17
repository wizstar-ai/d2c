"""Reuse review must follow the project's own selection order, not one library or one page."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL / "scripts"))
import check_components  # noqa: E402
import figma_fetch  # noqa: E402
from lib import component_discovery  # noqa: E402
from lib.control_semantics import component_category, file_control_usage, native_category, tag_attributes  # noqa: E402

PAGE = {"id": "1:0", "name": "Page", "type": "FRAME", "layoutMode": "VERTICAL",
        "absoluteBoundingBox": {"x": 0, "y": 0, "width": 320, "height": 200}, "children": []}


def lib(package, role="base-library", **fields):
    return {"package": package, "role": role, **fields}


class ControlSemanticsTest(unittest.TestCase):
    def native(self, markup):
        tag = markup[1:].split()[0].rstrip("/>")
        return native_category(tag, tag_attributes(markup, 1 + len(tag)))

    def test_native_markup_maps_to_categories(self):
        cases = {
            "<button>": "action", '<input type="submit" />': "action", "<input />": "text",
            '<input type="email" />': "text", "<input type={kind} />": "text", '<input type="number" />': "number",
            '<input type="checkbox" />': "checkbox", '<input type="checkbox" role="switch" />': "switch",
            "<input type='radio' />": "radio", '<input type="range" />': "range", '<input type="date" />': "date",
            '<input type="file" />': "file", '<input type="hidden" />': None, '<input type="color" />': None,
            "<textarea />": "textarea", "<select>": "select", "<dialog open>": "dialog",
            '<button role="tab">': "tabs", '<button aria-pressed={on}>': "choice",
            "<button className={size === s ? a : b}>": "choice", '<button :class="{ on: id == cur }">': "choice",
        }
        for markup, expected in cases.items():
            self.assertEqual(self.native(markup), expected, markup)

    def test_arrow_functions_do_not_end_attributes(self):
        self.assertEqual(self.native('<input onChange={e => set(e)} type="file" />'), "file")
        self.assertEqual(self.native("<button onClick={() => go(a > b)} className={x === y ? 1 : 2}>"), "choice")

    def test_component_names_use_first_matching_category(self):
        cases = {"Button": "action", "ElButton": "action", "IconButton": "action", "DatePicker": "date",
                 "InputNumber": "number", "VanStepper": "number", "SearchInput": "text", "TextArea": "textarea",
                 "CascadePicker": "select", "CheckboxGroup": "checkbox", "CapsuleTabs": "tabs",
                 "Selector": "choice", "Popup": "dialog", "ImageUploader": "file",
                 "ButtonGroup": None, "Card": None, "Toast": None, "PageHeader": None}
        for name, expected in cases.items():
            self.assertEqual(component_category(name), expected, name)

    def test_file_usage_counts_rendered_components_and_vue_global_tags(self):
        native, components = file_control_usage(
            "import { Button, Input } from 'kit'\nexport default () => <><Button/><button/></>", vue=False)
        self.assertEqual((native, components), ({"action"}, {"action"}))
        native, components = file_control_usage(
            '<template><el-button/><van-stepper/><input type="checkbox"/><router-link/></template>', vue=True)
        self.assertEqual((native, components), ({"checkbox"}, {"action", "number"}))


class DiscoveryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def test_control_exports_survive_the_export_sample_limit(self):
        pkg = self.root / "node_modules/kit"
        pkg.mkdir(parents=True)
        names = [f"Atom{i:02d}" for i in range(70)] + ["Selector", "Button"]
        (pkg / "index.d.ts").write_text("".join(f"export declare const {n}: any;\n" for n in names))
        sample, controls = component_discovery.extract_package_exports(pkg, {"types": "index.d.ts"})
        self.assertNotIn("Selector", sample[:40])
        self.assertEqual(controls, ["Button", "Selector"])

    def test_one_source_pass_counts_control_usage_per_file(self):
        src = self.root / "src"
        src.mkdir()
        (src / "A.jsx").write_text("import { Button } from 'kit'\nexport default () => <><Button/><button/></>")
        (src / "B.jsx").write_text("export default () => <button>Go</button>")
        (src / "C.vue").write_text('<template><el-button/><input type="checkbox"/></template>')
        usage = {}
        component_discovery.scan_source_imports(src, controls=usage)
        self.assertEqual(usage, {"action": {"native": 2, "component": 2}, "checkbox": {"native": 1, "component": 0}})


class ReuseReviewMatrixTest(unittest.TestCase):
    """One fixture per project shape; each asserts the warning and the first suggested component."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.ddir, _ = figma_fetch.compile_node_bundle(self.root, "demo", "1:0", {"document": PAGE})

    def review(self, project, source, entry="Page.jsx"):
        if project is not None:
            (self.root / ".d2c/project.json").write_text(json.dumps(project))
        (self.root / entry).write_text(source)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            check_components.main(["--project", str(self.root), "--design", str(self.ddir), "--entry", entry])
        return json.loads(out.getvalue())

    @staticmethod
    def first(result, category):
        return result["reuseCandidates"][category][0]["component"]

    BUTTON = "export default () => <button>Buy</button>"

    def test_mobile_library_suggests_its_own_controls(self):
        result = self.review({"uiLibraries": [lib("vant", exports=["Button", "Checkbox", "Switch"])]},
                             '<template><input type="checkbox"/></template>', "Page.vue")
        self.assertIn("COMPONENT_REUSE_REVIEW", result["warnings"])
        self.assertEqual([c["component"] for c in result["reuseCandidates"]["checkbox"]],
                         ["vant:Checkbox", "vant:Switch"])

    def test_desktop_library_suggests_select(self):
        result = self.review({"uiLibraries": [lib("antd", exports=["Button", "Select", "DatePicker"])]},
                             "export default () => <select/>")
        self.assertEqual(self.first(result, "select"), "antd:Select")
        self.assertEqual(len(result["reuseCandidates"]["select"]), 1)

    def test_local_wrapper_ranks_before_base_library(self):
        project = {"uiLibraries": [lib("antd", exports=["Button"])],
                   "localComponents": [{"name": "Button", "file": "src/components/Button/index.jsx"}]}
        result = self.review(project, self.BUTTON)
        self.assertEqual([c["component"] for c in result["reuseCandidates"]["action"]], ["local:Button", "antd:Button"])
        self.assertEqual(result["reuseCandidates"]["action"][0]["source"], "local")

    def test_base_library_named_in_rules_keeps_its_rank(self):
        project = {"uiLibraries": [lib("antd", exports=["Button"], mentionedInRules=True)],
                   "localComponents": [{"name": "Button", "file": "src/Button.jsx"}]}
        self.assertEqual(self.first(self.review(project, self.BUTTON), "action"), "antd:Button")

    def test_workspace_package_and_its_components_rank_first(self):
        project = {"uiLibraries": [lib("@acme/ui", "workspace-wrapper"), lib("antd", exports=["Button"])],
                   "localComponents": [{"name": "AcmeButton", "file": "packages/ui/Button.tsx", "package": "@acme/ui"}]}
        result = self.review(project, self.BUTTON)
        self.assertEqual(self.first(result, "action"), "@acme/ui:AcmeButton")
        self.assertEqual(result["ambiguousCategories"], [])

    def test_copied_primitives_point_to_local_files(self):
        project = {"uiLibraries": [lib("shadcn/ui", "copied-primitives")],
                   "localComponents": [{"name": "Button", "file": "src/components/ui/button.tsx"}]}
        result = self.review(project, self.BUTTON)
        self.assertEqual(self.first(result, "action"), "local:Button")
        self.assertIn("COMPONENT_REUSE_REVIEW", result["warnings"])

    def test_project_without_component_library_stays_quiet(self):
        result = self.review({"uiLibraries": [], "localComponents": [{"name": "PageHeader", "file": "a.jsx"}]},
                             self.BUTTON + '\nconst F = () => <input type="text"/>')
        self.assertNotIn("COMPONENT_REUSE_REVIEW", result["warnings"])
        self.assertEqual(result["reuseCandidates"], {})

    def test_two_platform_libraries_are_flagged_and_sibling_usage_leads(self):
        project = {"uiLibraries": [lib("antd-mobile", usedComponents=["Button"]), lib("antd", exports=["Button"])]}
        result = self.review(project, self.BUTTON)
        self.assertEqual(result["ambiguousCategories"], ["action"])
        self.assertEqual(result["reuseCandidates"]["action"][0],
                         {"component": "antd-mobile:Button", "source": "base-library", "usedInProject": True})
        self.assertIn("sibling pages", result["next"])

    def test_native_project_convention_downgrades_the_category(self):
        project = {"uiLibraries": [lib("antd", exports=["Button", "Input"])],
                   "controlUsage": {"action": {"native": 5, "component": 0}, "text": {"native": 4, "component": 2}}}
        result = self.review(project, self.BUTTON + "\nconst F = () => <input/>")
        self.assertEqual(result["projectConvention"], {"action": {"native": 5, "component": 0}})
        self.assertEqual(list(result["reuseCandidates"]), ["text"])
        quiet = self.review(project, self.BUTTON)
        self.assertNotIn("COMPONENT_REUSE_REVIEW", quiet["warnings"])

    def test_selected_state_buttons_suggest_choice_controls(self):
        project = {"uiLibraries": [lib("antd-mobile", exports=["Button", "Selector", "Tabs", "Radio"])]}
        result = self.review(project, "export default () => <button className={a === b ? x : y}>S</button>")
        self.assertEqual([c["component"] for c in result["reuseCandidates"]["choice"]],
                         ["antd-mobile:Selector", "antd-mobile:Tabs", "antd-mobile:Radio"])

    def test_truncated_legacy_exports_without_match_ask_for_refresh(self):
        project = {"uiLibraries": [lib("kit", exports=[f"Widget{i:02d}" for i in range(40)])]}
        result = self.review(project, '<template><input type="range"/></template>', "Page.vue")
        self.assertIn("COMPONENT_REUSE_REVIEW", result["warnings"])
        self.assertIn("Re-run detect_project.py", result["next"])
        project["uiLibraries"][0]["controlExports"] = []
        self.assertNotIn("COMPONENT_REUSE_REVIEW",
                         self.review(project, '<template><input type="range"/></template>', "Page.vue")["warnings"])


if __name__ == "__main__":
    unittest.main()
