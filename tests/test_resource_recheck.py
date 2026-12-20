import unittest

from modules.stages.ai_smart_stage import _nodes_pending_recheck


class ResourceRecheckSelectionTests(unittest.TestCase):
    """「必学资源补齐」第二阶段只补查漏项, 不再全量重复扫."""

    def test_skips_already_checked_nodes(self):
        nodes = [{"name": "知识点A"}, {"name": "知识点B"}]
        self.assertEqual(_nodes_pending_recheck(nodes, {"知识点A", "知识点B"}), [])

    def test_keeps_nodes_missing_from_first_pass(self):
        nodes = [{"name": "知识点A"}, {"name": "绪论"}, {"name": "知识点C"}]
        pending = _nodes_pending_recheck(nodes, {"知识点A", "知识点C"})
        self.assertEqual([n["name"] for n in pending], ["绪论"])

    def test_keeps_failed_and_uncertain_nodes(self):
        nodes = [{"name": "知识点A"}, {"name": "知识点B"}, {"name": "知识点C"}]
        pending = _nodes_pending_recheck(
            nodes, {"知识点A", "知识点B", "知识点C"}, {"知识点B"}, {"知识点C"}
        )
        self.assertEqual([n["name"] for n in pending], ["知识点B", "知识点C"])

    def test_empty_checked_set_falls_back_to_full_scan(self):
        nodes = [{"name": "知识点A"}]
        self.assertEqual(_nodes_pending_recheck(nodes, set()), nodes)

    def test_nodes_without_name_are_kept(self):
        nodes = [{"nodeUid": "1"}, {"name": "知识点A"}]
        pending = _nodes_pending_recheck(nodes, {"知识点A"})
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0].get("nodeUid"), "1")


if __name__ == "__main__":
    unittest.main()