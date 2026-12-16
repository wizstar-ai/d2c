"""Unit tests for whitelist-free UI component library discovery."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import detect_project  # noqa: E402
from lib import component_discovery  # noqa: E402


class TestWhitelistFreeComponentDiscovery(unittest.TestCase):
    def test_discovers_arbitrarily_named_private_library_from_imports_dts_and_rules(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "package.json").write_text(json.dumps({
                "name": "demo-app",
                "dependencies": {
                    "react": "^18.2.0",
                    "antd": "^5.12.0",
                    "@acme/nebula": "^2.1.0",
                    "axios": "^1.6.0",
                },
            }), encoding="utf-8")
            # AGENTS.md mentions @acme/nebula before antd
            (root / "AGENTS.md").write_text(
                "Component priority: @acme/nebula -> src/components -> antd\n",
                encoding="utf-8",
            )
            # node_modules/@acme/nebula with .d.ts re-exports (name has NO 'ui' or 'design' keyword)
            nebula = root / "node_modules" / "@acme" / "nebula"
            (nebula / "dist").mkdir(parents=True)
            (nebula / "package.json").write_text(json.dumps({
                "name": "@acme/nebula",
                "version": "2.1.0",
                "types": "dist/index.d.ts",
                "peerDependencies": {"react": ">=18"},
            }), encoding="utf-8")
            (nebula / "dist" / "index.d.ts").write_text(
                "export { Button, Drawer, Switch, InputNumber, BadgeNumber, DesignSystemProvider } from './components';\n",
                encoding="utf-8",
            )
            # Source files importing from @acme/nebula
            (root / "src").mkdir()
            (root / "src" / "Page.tsx").write_text(
                "import { Button, Drawer, Switch } from '@acme/nebula';\n"
                "import axios from 'axios';\n"
                "export const Page = () => <Drawer><Button /><Switch /></Drawer>;\n",
                encoding="utf-8",
            )

            info = detect_project.detect(root, root)
            ui_pkgs = [u["package"] for u in info["uiLibraries"]]
            self.assertIn("@acme/nebula", ui_pkgs)
            self.assertIn("antd", ui_pkgs)
            self.assertNotIn("axios", ui_pkgs)
            # @acme/nebula must rank ahead of antd
            self.assertEqual(ui_pkgs[0], "@acme/nebula")

            neb = info["uiLibraries"][0]
            self.assertEqual(neb["role"], "design-system")
            self.assertTrue(neb.get("mentionedInRules"))
            self.assertEqual(neb.get("importCount"), 1)
            self.assertIn("Drawer", neb.get("exports", []))
            self.assertIn("BadgeNumber", neb.get("exports", []))
            self.assertIn("DesignSystemProvider", neb.get("exports", []))

    def test_discovers_private_design_system_from_node_modules_even_before_first_import(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "package.json").write_text(json.dumps({
                "name": "fresh-app",
                "dependencies": {
                    "react": "^18.2.0",
                    "@corp/aurora": "^1.0.0",
                },
            }), encoding="utf-8")
            aurora = root / "node_modules" / "@corp" / "aurora"
            (aurora / "es").mkdir(parents=True)
            (aurora / "package.json").write_text(json.dumps({
                "name": "@corp/aurora",
                "version": "1.0.0",
                "exports": {".": {"types": "./es/index.d.ts"}},
                "peerDependencies": {"react": ">=18"},
            }), encoding="utf-8")
            (aurora / "es" / "index.d.ts").write_text(
                "export * from './controls';\n", encoding="utf-8"
            )
            (aurora / "es" / "controls.d.ts").write_text(
                "export declare const Button: any;\n"
                "export declare const Modal: any;\n"
                "export declare const Select: any;\n"
                "export declare const Input: any;\n",
                encoding="utf-8",
            )
            # No source imports yet, no AGENTS.md, and name '@corp/aurora' has no 'ui'/'design' keyword
            info = detect_project.detect(root, root)
            ui_pkgs = [u["package"] for u in info["uiLibraries"]]
            self.assertEqual(ui_pkgs, ["@corp/aurora"])
            self.assertIn("Modal", info["uiLibraries"][0]["exports"])
            self.assertIn("Button", info["uiLibraries"][0]["exports"])

    def test_ignores_non_ui_utility_packages_even_if_imported_with_pascal_case(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "package.json").write_text(json.dumps({
                "name": "util-app",
                "dependencies": {
                    "react": "^18.2.0",
                    "react-router-dom": "^6.0.0",
                    "lucide-react": "^0.400.0",
                    "zustand": "^4.5.0",
                },
            }), encoding="utf-8")
            (root / "src").mkdir()
            (root / "src" / "App.tsx").write_text(
                "import { BrowserRouter, Route } from 'react-router-dom';\n"
                "import { Search, X } from 'lucide-react';\n",
                encoding="utf-8",
            )
            info = detect_project.detect(root, root)
            ui_pkgs = [u["package"] for u in info["uiLibraries"]]
            icon_pkgs = [i["package"] for i in info["iconLibraries"]]
            self.assertNotIn("react-router-dom", ui_pkgs)
            self.assertNotIn("zustand", ui_pkgs)
            self.assertNotIn("lucide-react", ui_pkgs)
            self.assertIn("lucide-react", icon_pkgs)

    def test_detects_tailwind_centered_capped_layout_strategy(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "package.json").write_text(json.dumps({
                "name": "tw-capped-app",
                "dependencies": {"react": "^18.2.0", "tailwindcss": "^3.4.0"},
            }), encoding="utf-8")
            (root / "src" / "layouts").mkdir(parents=True)
            (root / "src" / "layouts" / "MainLayout.tsx").write_text(
                'export const MainLayout = ({ children }: any) => (\n'
                '  <div className="max-w-7xl mx-auto px-6">{children}</div>\n'
                ');\n',
                encoding="utf-8",
            )
            info = detect_project.detect(root, root)
            la = info["layoutAdaptation"]
            self.assertEqual(la["detectedStrategy"], "capped")
            self.assertEqual(la["detectedMaxWidth"], 1280)
            self.assertIn("src/layouts/MainLayout.tsx", la["evidence"])


if __name__ == "__main__":
    unittest.main()
