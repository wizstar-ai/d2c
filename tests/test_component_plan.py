"""A single frame can still need several real business components."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL / "scripts"))
import figma_fetch


def node(index, name, *children, kind="FRAME"):
    return {"id": f"1:{index}", "name": name, "type": kind, "layoutMode": "VERTICAL",
            "absoluteBoundingBox": {"x": 0, "y": 0, "width": 320, "height": 80},
            "children": list(children), **({"characters": name} if kind == "TEXT" else {})}


def page():
    cards = [node(i, f"Frame {i}", node(i+1, author, kind="TEXT"), node(i+2, "Body", kind="TEXT"))
             for i, author in ((10, "Ali"), (20, "Lin"), (30, "Chen"))]
    root = node(0, "Details", node(1, "Gallery", node(2, "Preview", kind="TEXT"),
                                  node(3, "Back", kind="TEXT"), node(4, "Next", kind="TEXT")),
                node(5, "Reviews", *cards), node(40, "Icon/Search", node(41, "Vector", kind="VECTOR")))
    root["absoluteBoundingBox"]["height"] = 600
    return root


class ComponentPlanTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def compile(self, root):
        self.ddir, summary = figma_fetch.compile_node_bundle(self.root, "demo", root["id"], {"document": root})
        plan = json.loads((self.ddir / "component-plan.json").read_text())
        self.assertEqual(summary["componentPlan"]["splitRecommended"], plan["splitRecommended"])
        return plan

    def test_small_page_has_sections_and_nested_reusable_group_without_icons(self):
        plan = self.compile(page())
        self.assertTrue(plan["splitRecommended"])
        self.assertEqual([s["nodeId"] for s in plan["sections"]], ["1:1", "1:5"])
        self.assertEqual(len(plan["repeatedGroups"]), 1)
        cards = plan["repeatedGroups"][0]
        self.assertEqual(cards["parentId"], "1:5")
        self.assertEqual(cards["nodeIds"], ["1:10", "1:20", "1:30"])
        self.assertNotIn("1:40", json.dumps(plan))

    def test_repeated_items_alone_prompt_extraction(self):
        plan = self.compile(page()["children"][1])
        self.assertTrue(plan["splitRecommended"])
        self.assertEqual(plan["sections"], [])
        self.assertEqual(len(plan["repeatedGroups"]), 1)

    def test_synthetic_rows_preserve_one_repeated_group_for_the_whole_grid(self):
        root = page()["children"][1]
        items = root["children"]
        root["children"] = [{**node(50 + i, "Row Band", item), "synthetic": True}
                            for i, item in enumerate(items)]
        plan = figma_fetch.component_plan(root, set(), [])
        self.assertEqual([g["nodeIds"] for g in plan["repeatedGroups"]], [["1:10", "1:20", "1:30"]])
        self.assertEqual(plan["repeatedGroups"][0]["parentId"], root["id"])

    def test_prefetch_includes_plan_without_extra_requests(self):
        import tasks

        class Local:
            calls = 0

            def nodes(self, key, ids):
                self.calls += 1
                return {"nodes": {nid: {"document": {**page(), "id": nid}} for nid in ids}}

        client = Local()
        with contextlib.redirect_stdout(io.StringIO()):
            tasks.main(["set", "--project", str(self.root), "--file-key", "Pages", "A=9:1", "B=9:2"])
            tasks.main(["prefetch", "--project", str(self.root), "--no-reference"], client=client)
        self.assertEqual(client.calls, 1)
        for slug in ["9-1", "9-2"]:
            ddir = self.root / ".d2c" / ("Pages_" + slug)
            self.assertTrue(json.loads((ddir / "component-plan.json").read_text())["splitRecommended"])
            self.assertIn("suggestedName", json.loads((ddir / "graphics.json").read_text())["graphics"][0])

    def test_non_rendering_imports_in_inline_comments_are_not_evidence(self):
        self.compile(page())
        (self.root / "Header.tsx").write_text("export default () => <h1>Title</h1>")
        result = self.check("Page.tsx", """import Header from './Header'; // <Header/>
            export default function Page() { return <main/>; }""")
        self.assertIn("COMPONENT_SPLIT_REVIEW", result["warnings"])

    def test_simple_coupon_does_not_require_files_for_buttons_or_icons(self):
        fixture = json.loads((SKILL / "examples/coupon-card/figma-nodes.json").read_text())
        plan = self.compile(fixture["nodes"]["1:1"]["document"])
        self.assertFalse(plan["splitRecommended"])
        self.assertEqual(plan["repeatedGroups"], [])

    def test_plain_frames_receive_library_hints_without_component_instances(self):
        self.compile(node(1, "Newsletter", node(2, "Email Input"), node(3, "Subscribe Button")))
        html = (self.ddir / "skeleton.html").read_text()
        self.assertIn("project.json", html)
        self.assertIn("REUSE HINT (button)", html)
        self.assertIn("REUSE HINT (input)", html)
        self.assertIn('data-figma-node="1:3"', html)

    def check(self, entry, code):
        import check_components
        (self.root / entry).write_text(code)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            status = check_components.main(["--project", str(self.root), "--design", str(self.ddir),
                                            "--entry", entry])
        self.assertEqual(status, 0)
        return json.loads(out.getvalue())

    def project(self, *libraries, **extra):
        self.compile(page())
        (self.root / ".d2c/project.json").write_text(json.dumps({"uiLibraries": libraries, **extra}))

    @staticmethod
    def names(result):
        return {cat: [c["component"] for c in items] for cat, items in result["reuseCandidates"].items()}

    def test_project_controls_in_nested_children_are_reviewed_even_without_instances(self):
        self.project({"package": "antd-mobile", "usedComponents": ["Button"], "exports": ["Input", "Tabs"]})
        (self.root / "Panel.jsx").write_text("""import { Button, Input } from 'antd-mobile'
/* <Button />
   <Input /> */
const example = '<Button/><input/>'
export default () => <><button>Buy</button>
    <input type="email" /></>""")
        result = self.check("Page.jsx", "import Panel from './Panel'; export default () => <><Panel/><Panel/></>")
        self.assertEqual(result["warnings"], ["COMPONENT_REUSE_REVIEW"])
        self.assertEqual(result["uiLibraries"], ["antd-mobile"])
        self.assertEqual(result["usedLibraryComponents"], [])
        self.assertEqual(result["nativeControls"], {"action": 1, "text": 1})
        self.assertEqual(result["nativeLocations"]["text"], ["Panel.jsx:6"])
        self.assertEqual(self.names(result), {"action": ["antd-mobile:Button"], "text": ["antd-mobile:Input"]})
        self.assertTrue(result["reuseCandidates"]["action"][0]["usedInProject"])

    def test_rendered_imports_only_and_partial_reuse_still_needs_review(self):
        self.project({"package": "@team/ui", "exports": ["Button", "Input", "Tabs"]})
        source = """import { Button as Buy, Tabs, type Input } from '@team/ui'
import type { Dialog } from '@team/ui'
import Form from '@team/ui/Form'
import Panel from '@team/ui-extra'
// <Tabs />
export default () => <Form><Buy/><Panel/><Dialog/><Input/><input /></Form>"""
        result = self.check("Page.tsx", source)
        self.assertEqual(result["usedLibraryComponents"], ["@team/ui:Button", "@team/ui:Form"])
        self.assertIn("COMPONENT_REUSE_REVIEW", result["warnings"])
        self.assertEqual(self.names(result), {"text": ["@team/ui:Input"]})
        fixed = self.check("Page.tsx", source.replace("type Input", "Input").replace("<input />", ""))
        self.assertIn("@team/ui:Input", fixed["usedLibraryComponents"])
        self.assertNotIn("COMPONENT_REUSE_REVIEW", fixed["warnings"])

    def test_vue_kebab_case_and_native_controls_are_distinct(self):
        self.project({"package": "element-plus", "exports": ["ElButton", "ElInput", "ElSelect"]})
        source = """<script setup>
import { ElButton, ElInput as EmailField, ElSelect } from 'element-plus'
</script>
<template><!-- <ElSelect/><button/> -->
  <el-button/><email-field/><a href="/">Back</a><select/><input type="hidden"/>
</template>"""
        result = self.check("Page.vue", source)
        self.assertEqual(result["usedLibraryComponents"], ["element-plus:ElButton", "element-plus:ElInput"])
        self.assertEqual(result["nativeControls"], {"select": 1})
        self.assertEqual(self.names(result), {"select": ["element-plus:ElSelect"]})
        self.assertIn("COMPONENT_REUSE_REVIEW", result["warnings"])

    def test_missing_project_and_unrelated_libraries_do_not_imply_a_match(self):
        source = 'export default () => <><button>Next</button><textarea/><input type="file" /></>'
        self.compile(page())
        missing = self.check("Page.jsx", source)
        self.assertIsNone(missing["uiLibraries"])
        self.assertIn("detect_project.py", missing["next"])
        for libraries in [[], [{"package": "alerts", "exports": ["Toast"]}]]:
            self.project(*libraries)
            result = self.check("Page.jsx", source)
            self.assertEqual(result["warnings"], ["COMPONENT_SPLIT_REVIEW"])
            self.assertEqual(result["reuseCandidates"], {})
        self.project({"package": "forms", "exports": ["TextArea", "Input"]})
        self.assertEqual(self.names(self.check("Page.jsx", source)), {"textarea": ["forms:TextArea"]})

    def test_incomplete_inventory_uses_observed_components_and_ignores_type_arguments(self):
        self.project({"package": "ui"})
        source = """import { Input, Button } from 'ui'
type Field = React.ComponentProps<typeof Input>
const refs = useRef<Input>(null)
export default () => <><Button/><button>More</button></>"""
        result = self.check("Page.tsx", source)
        self.assertEqual(result["usedLibraryComponents"], ["ui:Button"])
        self.assertEqual(self.names(result), {"action": ["ui:Button"]})
        self.assertIn("COMPONENT_REUSE_REVIEW", result["warnings"])

    def test_global_vue_tags_need_manual_review_when_exports_are_unknown(self):
        self.project({"package": "element-plus"})
        result = self.check("Page.vue", "<template><el-input/><button>Buy</button></template>")
        self.assertEqual(result["usedLibraryComponents"], [])
        self.assertEqual(result["reuseCandidates"], {})
        self.assertIn("COMPONENT_REUSE_REVIEW", result["warnings"])
        self.assertNotIn("COMPONENT_REUSE_REVIEW", self.check("Page.vue", "<template><article/></template>")["warnings"])

    def test_vue_rejects_cosmetic_split_and_detects_rendered_child(self):
        self.compile(page())
        (self.root / "assets.ts").write_text("export const Images = {}")
        (self.root / "ReviewCard.vue").write_text("<template><article>{{ review }}</article></template>")
        source = """<script setup>
          import { Images } from './assets'
          import { ElButton } from 'element-plus'
          import ReviewCard from './ReviewCard.vue'
        </script>
        <template><ElButton/><!-- <ReviewCard/> --><article v-for="review in reviews" /></template>"""
        single = self.check("ProductPage.vue", source)
        self.assertEqual(single["localComponents"], [])
        self.assertIn("COMPONENT_SPLIT_REVIEW", single["warnings"])
        split = self.check("ProductPage.vue", source.replace("<article ", "<review-card "))
        self.assertEqual(split["localComponents"], ["ReviewCard.vue"])
        self.assertEqual(split["warnings"], [])

    def test_line_review_covers_actual_children_and_never_counts_data(self):
        self.compile(page())
        (self.root / "data.js").write_text("export default []\n" * 400)
        child = self.root / "Body.vue"
        child.write_text("<template><div/></template>\n" + "<!-- x -->\n" * 350)
        code = """<script setup>
import data from './data.js'
import Body from './Body.vue'
</script>
<template><Body :data="data" /></template>
"""
        entry = code + "<!-- x -->\n" * (350 - len(code.splitlines()))
        result = self.check("App.vue", entry)
        self.assertIn("COMPONENT_SIZE_REVIEW", result["warnings"])
        self.assertEqual(result["longFiles"], {"Body.vue": 351})
        child.write_text("<template><article /></template>")
        self.assertEqual(self.check("App.vue", entry)["longFiles"], {})
        self.assertEqual(self.check("App.vue", entry + "<!-- x -->")["longFiles"], {"App.vue": 351})

    def test_only_header_with_several_sections_prompts_review(self):
        self.compile(page())
        (self.root / "Header.tsx").write_text("export default () => <header />")
        code = """import Header from './Header'
export default () => <main><Header /><div data-figma-node="1:1" /><div data-figma-node="1:5" /></main>"""
        self.assertIn("COMPONENT_SPLIT_REVIEW", self.check("Page.tsx", code)["warnings"])

    def test_react_alias_and_extension_resolution_in_older_design_bundle(self):
        self.compile(page())
        (self.ddir / "component-plan.json").unlink()
        (self.root / "cards.tsx").write_text("export const ReviewCard = () => <article />")
        result = self.check("Page.tsx", """import { ReviewCard as Card } from './cards';
            export const Page = () => <main>{items.map(r => <Card key={r.id} />)}</main>""")
        self.assertEqual(result["localComponents"], ["cards.tsx"])
        self.assertEqual(result["warnings"], [])
        self.assertIn("COMPONENT_SPLIT_REVIEW", self.check("Page.tsx", "export default () => <main />")["warnings"])
