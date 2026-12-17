"""Doc contract: with a PRD, read it and stop only on ambiguity; otherwise proceed without waiting."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]


def _section(text: str, heading: str) -> str:
    """Return the body under a markdown heading, up to the next heading of the same or higher level."""
    match = re.search(rf"^(#+) {re.escape(heading)}\s*$", text, re.M)
    if not match:
        raise AssertionError(f"missing heading: {heading}")
    level = len(match.group(1))
    rest = text[match.end():]
    end = re.search(rf"^#{{1,{level}}} ", rest, re.M)
    return rest[:end.start()] if end else rest


class RequirementGateDocTest(unittest.TestCase):
    """SKILL.md and requirement-mapping.md describe the same PRD ambiguity gate."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.skill = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        cls.mapping = (SKILL / "references" / "requirement-mapping.md").read_text(encoding="utf-8")
        cls.gate = _section(cls.skill, "需求理解与歧义检查")

    def test_single_node_with_prd_still_reads_prd(self) -> None:
        single = next(line for line in self.skill.splitlines() if "**单节点直通**" in line)
        self.assertIn("PRD", single)
        self.assertIn("需求理解与歧义检查", single)

    def test_gate_lists_prd_ambiguity_types(self) -> None:
        for phrase in ("与设计稿冲突", "未定义", "数据来源", "现有逻辑"):
            self.assertIn(phrase, self.gate)

    def test_gate_stops_only_on_ambiguity(self) -> None:
        self.assertIn("确认前不改业务代码", self.gate)
        self.assertIn("直接推进", self.gate)
        self.assertIn("不等待", self.gate)
        self.assertIn("自行假设", self.gate)

    def test_report_has_requirement_coverage(self) -> None:
        report = _section(self.skill, "报告格式")
        self.assertIn("需求覆盖", report)
        self.assertIn("自行假设", report)

    def test_mapping_reference_points_to_same_gate(self) -> None:
        self.assertIn("需求理解与歧义检查", self.mapping)
        for phrase in ("与设计稿冲突", "未定义", "数据来源", "现有逻辑"):
            self.assertIn(phrase, self.mapping)


if __name__ == "__main__":
    unittest.main()
