"""Model-only inline transport; canonical persistence contracts stay unchanged."""
from copy import deepcopy
from importlib.util import find_spec
import json
import unittest

from app.services.ai_grounding import GroundingError


SOURCES = [
    {"citation_id":"S1","chunk_content":"2026-09-07 09:00–09:30 与 09:15–09:45 Asia/Shanghai。范围需要评估。"},
    {"citation_id":"S2","chunk_content":"另一份材料提供待核对安排。"},
]


def inline_report():
    return {
        "conclusion":"需要核对安排", "conclusion_citation_ids":["S1:1"],
        "findings":[{"span_ids":["S1:1"]}],
        "conflicts":[{"description":"来源安排需要核对", "citation_ids":["S1:1","S2:1"]}],
        "inferences":[
            {"statement":"等待服务器计算", "basis_citation_ids":["S1:1"], "uncertainty":"安排可能变化",
             "derivation":{"kind":"interval_overlap","inputs":[{"span_id":"S1:1","range_index":0},{"span_id":"S1:1","range_index":1}]}},
            {"statement":"相关期限可能受影响", "basis_citation_ids":["S1:2"], "uncertainty":"范围仍需评估",
             "derivation":{"kind":"deadline_dependency","evidence_ref_ids":["S1:2"]}},
        ],
        "missing_information":["范围尚未确定"],
        "recommended_actions":[
            {"operation":{"kind":"obtain_information", "target":"M1", "requires":["X1"],"evidence_ref_ids":["S1:2"]}},
            {"operation":{"kind":"decide_or_execute", "target":"I2", "requires":["I1","M1"],"evidence_ref_ids":["S1:1","S1:2"]}},
        ],
    }


class ResearchGenerationTests(unittest.TestCase):
    def test_coordinator_requires_positive_complete_verified_intersection(self):
        value = inline_report()
        value["recommended_actions"] = [{"operation":{"kind":"coordinate","target":"I1","requires":[],"evidence_ref_ids":["S1:1"]}}]
        for content in (
            "2026-09-07 09:00–09:30 与 09:30–10:00 Asia/Shanghai。范围需要评估。",
            "2026-09-07 09:00–09:30 与 10:00–10:30 Asia/Shanghai。范围需要评估。",
            "2026-09-07 09:00–09:30 与 09:15–09:45。范围需要评估。",
        ):
            sources = deepcopy(SOURCES)
            sources[0]["chunk_content"] = content
            with self.subTest(content=content), self.assertRaises(GroundingError):
                self.adapter().parse_research_generation(json.dumps(value), sources)
        parsed = self.adapter().parse_research_generation(json.dumps(value), SOURCES)
        self.assertIn("09:15–09:30", parsed.recommended_actions[0].action)
        self.assertEqual(parsed.semantic_contract["action_contracts"][0]["resolves_constraint_ids"], ["C2"])

    def test_source_backed_execution_retains_exact_requirement_and_selected_inputs(self):
        source = [{"citation_id":"S1", "chunk_content":"须在2026-09-08提交核对清单。当前提交状态未知。"}]
        value = inline_report()
        value.update(conflicts=[], inferences=[], missing_information=["当前提交状态"], recommended_actions=[
            {"operation":{"kind":"obtain_information","target":"M1","requires":[],"evidence_ref_ids":["S1:2"]}},
            {"operation":{"kind":"execute","target":"S1:1","requires":["M1"],"evidence_ref_ids":["S1:1"]}},
        ])
        parsed = self.adapter().parse_research_generation(json.dumps(value), source).model_dump(mode="json")
        self.assertEqual(parsed["recommended_actions"][1]["action"], "执行以下原文要求并记录结果：须在2026-09-08提交核对清单。")
        self.assertEqual(parsed["semantic_contract"]["action_contracts"][1]["requires_constraint_ids"], ["C1"])
        self.assertEqual(parsed["semantic_contract"]["action_contracts"][1]["resolves_constraint_ids"], [])
        value["recommended_actions"][1]["operation"]["target"] = "A1"
        with self.assertRaises(GroundingError):
            self.adapter().parse_research_generation(json.dumps(value), source)

    def test_extractive_finding_keeps_unknown_rescheduling_and_rejects_rewrites(self):
        source = [{"citation_id":"S1", "chunk_content":"会议尚未取消，没有提供会议改期结果。"}]
        value = inline_report()
        value.update(conflicts=[], inferences=[], missing_information=[], recommended_actions=[])
        result = self.adapter().parse_research_generation(json.dumps(value), source)
        self.assertEqual(result.findings[0].statement, "会议尚未取消，没有提供会议改期结果。")
        self.assertEqual(result.findings[0].citation_ids, ["S1"])
        for refs in ([], ["S1"], ["A1"], ["C1"], ["S1:9"]):
            bad = deepcopy(value)
            bad["findings"][0]["span_ids"] = refs
            with self.subTest(refs=refs), self.assertRaises(GroundingError):
                self.adapter().parse_research_generation(json.dumps(bad), source)
        value["findings"][0]["statement"] = "会议尚未取消或改期"
        with self.assertRaises(GroundingError):
            self.adapter().parse_research_generation(json.dumps(value), source)

    def test_operations_produce_targets_and_cannot_consume_or_bundle_own_output(self):
        value = inline_report()
        value["recommended_actions"].append({"operation":{"kind":"coordinate", "target":"I1", "requires":[], "evidence_ref_ids":["S1:1"]}})
        parsed = self.adapter().parse_research_generation(json.dumps(value), SOURCES).model_dump(mode="json")
        self.assertIn("范围尚未确定", parsed["recommended_actions"][0]["action"])
        self.assertIn("09:15–09:30", parsed["recommended_actions"][2]["action"])
        self.assertEqual(parsed["semantic_contract"]["action_contracts"][2]["resolves_constraint_ids"], ["C2"])
        self.assertEqual(parsed["semantic_contract"]["action_contracts"][2]["requires_constraint_ids"], [])
        for mutation in (
            {"requires":["M1"]}, {"target":["M1","M2"]}, {"target":"I2"},
            {"resolves":["I2"]}, {"evidence_ref_ids":["A1"]}, {"evidence_ref_ids":["C1"]},
        ):
            bad = deepcopy(value)
            bad["recommended_actions"][0]["operation"].update(mutation)
            with self.subTest(mutation=mutation), self.assertRaises(GroundingError):
                self.adapter().parse_research_generation(json.dumps(bad), SOURCES)
        value["recommended_actions"][2]["operation"]["target"] = "I2"
        with self.assertRaises(GroundingError):
            self.adapter().parse_research_generation(json.dumps(value), SOURCES)

    def test_downstream_decision_depends_on_information_producer(self):
        from app.services.research_semantics import derive_task_relationships
        value = inline_report()
        value["recommended_actions"][0]["operation"]["requires"] = []
        value["recommended_actions"][1]["operation"]["requires"] = ["M1"]
        parsed = self.adapter().parse_research_generation(json.dumps(value), SOURCES).model_dump(mode="json")
        graph = derive_task_relationships(parsed, [{"key":"T1","research_action_ids":["A1"]}, {"key":"T2","research_action_ids":["A2"]}], SOURCES)
        self.assertEqual(graph["tasks"]["T1"]["blocked_by_constraint_ids"], [])
        self.assertEqual(graph["tasks"]["T2"]["dependencies"], ["T1"])

    def adapter(self):
        self.assertIsNotNone(find_spec("app.services.research_generation"), "inline adapter is missing")
        from app.services import research_generation
        return research_generation

    def test_inline_fields_lift_to_server_ids_sources_and_all_constraint_offsets(self):
        original = inline_report()
        result = self.adapter().parse_research_generation(json.dumps(original), SOURCES).model_dump(mode="json")
        self.assertEqual(result["conclusion_citation_ids"], ["S1"])
        self.assertEqual(result["conflicts"][0]["citation_ids"], ["S1","S2"])
        self.assertEqual(result["inferences"][0]["statement"], "时间交集：2026-09-07 09:15–09:30（Asia/Shanghai）。")
        proof = result["semantic_contract"]
        self.assertEqual([x["claim_id"] for x in proof["temporal_derivations"]], ["I1","I2"])
        self.assertEqual(proof["temporal_derivations"][1]["certainty"], "conditional")
        self.assertEqual([x["action_id"] for x in proof["action_contracts"]], ["A1","A2"])
        self.assertEqual(proof["action_contracts"][0]["requires_constraint_ids"], ["C1"])
        self.assertEqual(proof["action_contracts"][0]["resolves_constraint_ids"], ["C4"])
        self.assertEqual(proof["action_contracts"][1]["requires_constraint_ids"], ["C2","C4"])
        self.assertEqual(proof["action_contracts"][1]["resolves_constraint_ids"], ["C3"])
        self.assertNotIn("derivation", result["inferences"][0])
        self.assertNotIn("operation", result["recommended_actions"][0])
        self.assertNotIn("semantic_contract", original)

    def test_reordered_inference_carries_own_derivation_without_parallel_array_drift(self):
        value = inline_report()
        value["inferences"].reverse()
        value["recommended_actions"][1]["operation"].update(target="I1", requires=["I2","M1"])
        result = self.adapter().parse_research_generation(json.dumps(value), SOURCES).model_dump(mode="json")
        self.assertEqual(result["semantic_contract"]["temporal_derivations"][0]["kind"], "deadline_dependency")
        self.assertEqual(result["semantic_contract"]["temporal_derivations"][1]["claim_id"], "I2")
        self.assertEqual(result["inferences"][1]["statement"], "时间交集：2026-09-07 09:15–09:30（Asia/Shanghai）。")

    def test_unknown_out_of_range_mixed_partial_and_contradictory_forms_reject(self):
        mutations = [
            lambda r: r.update(semantic_contract={"version":1,"temporal_derivations":[],"action_contracts":[]}),
            lambda r: r["inferences"][0].pop("derivation"),
            lambda r: r["recommended_actions"][0].pop("operation"),
            lambda r: r["inferences"][0]["derivation"].update(claim_id="I1"),
            lambda r: r["recommended_actions"][0]["operation"].update(action_id="A1"),
            lambda r: r["recommended_actions"][0]["operation"].update(requires=["C1"]),
            lambda r: r["recommended_actions"][0]["operation"].update(requires=["X2"]),
            lambda r: r["recommended_actions"][0]["operation"].update(requires=["I3"]),
            lambda r: r["recommended_actions"][0]["operation"].update(requires=["M2"]),
            lambda r: r.update(conclusion_citation_ids=["S1:999"]),
            lambda r: r["inferences"][1]["derivation"].update(evidence_ref_ids=["S1"]),
            lambda r: r["inferences"][1]["derivation"].update(certainty="certain"),
        ]
        for mutate in mutations:
            value = inline_report()
            mutate(value)
            with self.subTest(mutation=mutate):
                with self.assertRaises(GroundingError):
                    self.adapter().parse_research_generation(json.dumps(value), SOURCES)

    def test_partial_inline_feedback_reports_each_missing_attachment_together(self):
        value = inline_report()
        value["inferences"][0].pop("derivation")
        value["recommended_actions"][0].pop("operation")
        with self.assertRaises(GroundingError) as raised:
            self.adapter().parse_research_generation(json.dumps(value), SOURCES)
        self.assertIn("inferences.0.derivation", str(raised.exception))
        self.assertIn("recommended_actions.0.operation", str(raised.exception))

    def test_canonical_transport_cannot_bypass_new_active_generation_boundary(self):
        adapter = self.adapter()
        canonical = adapter.parse_research_generation(json.dumps(inline_report()), SOURCES).model_dump(mode="json")
        with self.assertRaises(GroundingError):
            adapter.parse_research_generation(json.dumps(canonical), SOURCES)
        canonical.pop("semantic_contract")
        with self.assertRaises(GroundingError):
            adapter.parse_research_generation(json.dumps(canonical), SOURCES)
