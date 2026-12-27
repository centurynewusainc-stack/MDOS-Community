import unittest

from app.services.ai_grounding import (
    GroundingError,
    extract_citation_ids,
    parse_and_validate_research_report,
    render_research_report,
    research_report_citation_ids,
    validate_chat_grounding,
)


class ChatGroundingTests(unittest.TestCase):
    def test_repeated_citations_keep_first_seen_order(self):
        self.assertEqual(extract_citation_ids("先看 [S2]，再看 [S1]。补充 [S2]。"), ["S2", "S1"])

    def test_repeated_unknown_citation_is_rejected(self):
        with self.assertRaisesRegex(GroundingError, "unknown_citation"):
            validate_chat_grounding(
                "参考 [S9]，再次引用 [S9]。",
                allowed_ids={"S1", "S2"},
                evidence_available=True,
            )

    def test_unknown_citation_is_rejected(self):
        with self.assertRaisesRegex(GroundingError, "unknown_citation"):
            validate_chat_grounding(
                "现金流存在风险 [S9]",
                allowed_ids={"S1", "S2"},
                evidence_available=True,
            )

    def test_evidence_requires_a_citation_unless_answer_declares_insufficiency(self):
        with self.assertRaisesRegex(GroundingError, "citation_required"):
            validate_chat_grounding(
                "现金流存在明显风险。",
                allowed_ids={"S1"},
                evidence_available=True,
            )

        citation_ids = validate_chat_grounding(
            "现有文档不足以判断现金流风险。",
            allowed_ids={"S1"},
            evidence_available=True,
        )
        self.assertEqual(citation_ids, [])

    def test_no_evidence_requires_explicit_insufficiency(self):
        with self.assertRaisesRegex(GroundingError, "insufficient_evidence_required"):
            validate_chat_grounding(
                "项目一定可以按期交付。",
                allowed_ids=set(),
                evidence_available=False,
            )

        self.assertEqual(
            validate_chat_grounding(
                "现有文档不足以判断项目能否按期交付。",
                allowed_ids=set(),
                evidence_available=False,
            ),
            [],
        )


class ResearchGroundingTests(unittest.TestCase):
    def test_conflict_requires_at_least_two_sources(self):
        raw = """
        {
          "conclusion": "项目存在交付风险",
          "conclusion_citation_ids": ["S1"],
          "findings": [
            {"statement": "材料尚未送达", "citation_ids": ["S1"]}
          ],
          "conflicts": [
            {"description": "同一来源中的进度存在压力", "citation_ids": ["S1"]}
          ],
          "inferences": [],
          "missing_information": [],
          "recommended_actions": []
        }
        """
        with self.assertRaisesRegex(GroundingError, "invalid_report:schema"):
            parse_and_validate_research_report(raw, {"S1"})

    def test_every_structured_claim_must_reference_allowed_evidence(self):
        raw = """
        {
          "conclusion": "延期风险很高",
          "conclusion_citation_ids": ["S1"],
          "findings": [
            {"statement": "负责人尚未确认", "citation_ids": ["S8"]}
          ],
          "conflicts": [],
          "inferences": [],
          "missing_information": ["缺少最新排期"],
          "recommended_actions": []
        }
        """
        with self.assertRaisesRegex(GroundingError, "unknown_citation"):
            parse_and_validate_research_report(raw, {"S1", "S2"})

    def test_rendered_report_separates_facts_inferences_and_gaps(self):
        raw = """
        {
          "conclusion": "项目存在延期风险",
          "conclusion_citation_ids": ["S1", "S2"],
          "findings": [
            {"statement": "交付日期是 9 月 20 日", "citation_ids": ["S1"]}
          ],
          "conflicts": [
            {"description": "两份计划的发布日期不同", "citation_ids": ["S1", "S2"]}
          ],
          "inferences": [
            {
              "statement": "审批可能成为关键路径",
              "basis_citation_ids": ["S2"],
              "uncertainty": "没有审批时长数据"
            }
          ],
          "missing_information": ["审批负责人", "真实剩余工时"],
          "recommended_actions": [
            {"action": "今天确认审批负责人", "basis_citation_ids": ["S2"]}
          ]
        }
        """
        report = parse_and_validate_research_report(raw, {"S1", "S2"})
        rendered = render_research_report(report)

        self.assertIn("## 文档事实", rendered)
        self.assertIn("## 推断与不确定性", rendered)
        self.assertIn("## 信息缺口", rendered)
        self.assertIn("审批可能成为关键路径 [S2]", rendered)
        self.assertEqual(research_report_citation_ids(report), ["S1", "S2"])


if __name__ == "__main__":
    unittest.main()
