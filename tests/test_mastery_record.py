import unittest

from modules.stages.ai_smart_stage import _mastery_counts


class MasteryRecordCountsTests(unittest.TestCase):
    """掌握度记录口径: 本来就达标的(被跳过)也要算进达标数."""

    def test_counts_already_mastered_skipped_nodes(self):
        summary = {
            "done": [{"name": "刷到达标的", "after": 100}],
            "failed": [{"name": "没刷上去的", "after": 96}],
            "skipped": [
                {"name": "本来就达标", "mastery": 100},
                {"name": "免考", "reason": "免考", "mastery": 100},
            ],
        }
        done, total, free = _mastery_counts(summary, 100)
        self.assertEqual(done, 2)  # 1 个本轮刷上去 + 1 个本来达标
        self.assertEqual(total, 3)  # 2 条记录 + 1 个非免考跳过
        self.assertEqual(free, 1)

    def test_ignores_free_exam_and_low_mastery(self):
        summary = {
            "done": [],
            "failed": [{"name": "低分", "after": 80}],
            "skipped": [
                {"name": "免考", "reason": "免考", "mastery": 100},
                {"name": "未达标跳过", "mastery": 90},
            ],
        }
        done, total, free = _mastery_counts(summary, 100)
        self.assertEqual(done, 0)
        self.assertEqual(total, 2)
        self.assertEqual(free, 1)

    def test_empty_summary(self):
        self.assertEqual(_mastery_counts({}, 100), (0, 0, 0))


if __name__ == "__main__":
    unittest.main()