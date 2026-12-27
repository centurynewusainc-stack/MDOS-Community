import unittest
from types import SimpleNamespace

from app.services.organize_service import _local_merge, _local_title


class OrganizeFallbackTests(unittest.TestCase):
    def test_uses_markdown_h1_as_concise_title(self):
        self.assertEqual(_local_title("very-long-file-name-that-is-bad.md", "# 客户续费决策\n\n正文"), "客户续费决策")

    def test_keeps_good_existing_title(self):
        self.assertIsNone(_local_title("客户续费决策", "正文内容"))

    def test_local_merge_keeps_master_and_marks_unique_source(self):
        master = SimpleNamespace(content="# 母版\n\n共同内容", tags={"category": "战略", "labels": ["战略"]})
        merged = _local_merge(master, [{"title": "补充", "content": "独有信息"}])
        self.assertIn("# 母版", merged["content"])
        self.assertIn('class="ai-source-2"', merged["content"])
        self.assertEqual(merged["add_count"], 1)


if __name__ == "__main__":
    unittest.main()
