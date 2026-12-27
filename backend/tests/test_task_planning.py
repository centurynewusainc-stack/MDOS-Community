from __future__ import annotations

import unittest
from types import SimpleNamespace
from uuid import UUID, uuid4

from app.services.task_planning import (
    TaskPlanningError,
    build_task_candidates,
    parse_and_validate_task_plan,
    render_task_description,
)


SOURCE = """# 发布计划

王芳在 2026-09-10 前提交安全审查材料，李明负责审查。
审查通过后才能发布；发布清单必须包含回滚步骤。
"""


def _valid_plan() -> str:
    return """
    {
      "summary": "先完成安全审查，再按含回滚步骤的清单发布。",
      "tasks": [
        {
          "key": "T1",
          "title": "提交安全审查材料",
          "description": "整理并提交当前版本的安全审查材料。",
          "objective": "让发布进入安全审查阶段",
          "next_step": "王芳整理安全审查材料目录",
          "suggested_owner": "王芳",
          "due_date": "2026-09-10",
          "estimated_minutes": 120,
          "dependencies": [],
          "acceptance_criteria": ["安全审查材料已提交", "提交记录可查询"],
          "risk": "材料不完整会延迟审查",
          "source_quote": "王芳在 2026-09-10 前提交安全审查材料，李明负责审查。",
          "uncertainty": null,
          "priority": "P0",
          "tags": ["安全审查"]
        },
        {
          "key": "T2",
          "title": "执行发布检查",
          "description": "按发布清单完成上线前检查。",
          "objective": "安全地完成发布",
          "next_step": "补齐发布清单中的回滚步骤",
          "suggested_owner": null,
          "due_date": null,
          "estimated_minutes": 60,
          "dependencies": ["T1"],
          "acceptance_criteria": ["安全审查已通过", "发布清单包含回滚步骤"],
          "risk": "没有回滚步骤会扩大故障影响",
          "source_quote": "审查通过后才能发布；发布清单必须包含回滚步骤。",
          "uncertainty": "材料没有给出发布负责人和发布日期",
          "priority": "P1",
          "tags": ["发布"]
        }
      ]
    }
    """


class TaskPlanningTests(unittest.TestCase):
    def test_complete_plan_maps_dependencies_to_candidate_ids(self):
        plan = parse_and_validate_task_plan(_valid_plan(), SOURCE)
        candidates = build_task_candidates(
            plan,
            evidence={
                "kind": "document",
                "document_id": str(uuid4()),
                "document_title": "发布计划",
                "document_version": 3,
            },
        )

        self.assertEqual(len(candidates), 2)
        first_id = UUID(candidates[0]["id"])
        self.assertEqual(candidates[1]["dependency_candidate_ids"], [str(first_id)])
        self.assertEqual(candidates[0]["due_date"], "2026-09-10")
        self.assertEqual(candidates[0]["acceptance_criteria"][0], "安全审查材料已提交")
        self.assertEqual(candidates[0]["evidence"]["source_quote"], "王芳在 2026-09-10 前提交安全审查材料，李明负责审查。")

    def test_source_quote_must_exist_exactly_in_current_source(self):
        with self.assertRaisesRegex(TaskPlanningError, "source_quote"):
            parse_and_validate_task_plan(
                _valid_plan().replace("李明负责审查", "赵敏负责审查"),
                SOURCE,
            )

    def test_duplicate_and_unknown_dependency_keys_are_rejected(self):
        duplicate = _valid_plan().replace('"key": "T2"', '"key": "T1"')
        with self.assertRaisesRegex(TaskPlanningError, "duplicate_task_key"):
            parse_and_validate_task_plan(duplicate, SOURCE)

        unknown = _valid_plan().replace('"dependencies": ["T1"]', '"dependencies": ["T9"]')
        with self.assertRaisesRegex(TaskPlanningError, "unknown_dependency"):
            parse_and_validate_task_plan(unknown, SOURCE)

    def test_circular_dependencies_are_rejected(self):
        circular = _valid_plan().replace(
            '"dependencies": [],',
            '"dependencies": ["T2"],',
            1,
        )

        with self.assertRaisesRegex(TaskPlanningError, "circular_dependency"):
            parse_and_validate_task_plan(circular, SOURCE)

    def test_zero_action_plan_is_valid_and_renders_editable_description(self):
        empty = parse_and_validate_task_plan(
            '{"summary":"没有明确行动项。","tasks":[]}',
            "这是一段背景说明，没有行动要求。",
        )
        self.assertEqual(empty.tasks, [])

        plan = parse_and_validate_task_plan(_valid_plan(), SOURCE)
        candidate = build_task_candidates(
            plan,
            evidence={"kind": "document", "document_id": str(uuid4())},
        )[0]
        description = render_task_description(candidate, dependency_titles={})
        self.assertIn("## 目标", description)
        self.assertIn("## 下一步", description)
        self.assertIn("## 验收标准", description)
        self.assertIn("> 王芳在 2026-09-10 前提交安全审查材料", description)


if __name__ == "__main__":
    unittest.main()
