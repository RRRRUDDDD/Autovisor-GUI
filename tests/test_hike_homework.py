# encoding=utf-8
import threading
import types
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from modules import course_fetcher, hike_homework, homework, quiz_page
from modules.question_bank import QuestionBankResult


HIKE_HW_URL_1 = (
    "https://hiexam.zhihuishu.com/atHomeworkExam/stu/homeworkQ/"
    "exerciseList/3931467/exerciseList/6/6/11528980?formFlag=1"
)
HIKE_HW_URL_2 = (
    "https://hiexam.zhihuishu.com/atHomeworkExam/stu/homeworkQ/"
    "exerciseList/4093623/exerciseList/6/6/11528980?formFlag=1"
)
HIKE_EXAM_URL = (
    "https://hiexam.zhihuishu.com/atHomeworkExam/stu/examQ/"
    "examexercise/509988/examexercise/6/6/11528980?formFlag=1"
)
HIKE_CHECK_URL = (
    "https://hiexam.zhihuishu.com/atHomeworkExam/stu/homeworkQ/"
    "checkHomework/3931467/6/6/11528980"
)


class _QuietLogger:
    def __getattr__(self, _name):
        return lambda *args, **kwargs: None


class HikeHomeworkHelpersTest(unittest.TestCase):
    def test_url_detection_and_classification(self):
        self.assertTrue(hike_homework.is_hike_homework_url(HIKE_HW_URL_1))
        self.assertTrue(hike_homework.is_hike_homework_url(HIKE_HW_URL_2))
        self.assertTrue(hike_homework.is_hike_homework_url(HIKE_EXAM_URL))
        self.assertFalse(hike_homework.is_hike_homework_url(HIKE_CHECK_URL))
        self.assertTrue(homework.is_hike_homework_url(HIKE_HW_URL_1))
        self.assertTrue(homework.is_non_quiz_exam_page(HIKE_CHECK_URL))
        self.assertFalse(homework.is_non_quiz_exam_page(HIKE_HW_URL_1))

        self.assertEqual(course_fetcher.classify_course_url(HIKE_HW_URL_1), "校内课作业")
        self.assertEqual(course_fetcher.classify_course_url(HIKE_EXAM_URL), "校内课考试")
        self.assertIsNone(course_fetcher.classify_course_url(HIKE_CHECK_URL))

    def test_resolve_question_type(self):
        self.assertEqual(
            hike_homework.resolve_question_type(
                {"typeText": "1.单选题", "options": [{"inputType": "radio"}], "fillCount": 0}
            ),
            "single",
        )
        self.assertEqual(
            hike_homework.resolve_question_type(
                {"typeText": "2.多选题", "options": [{"inputType": "checkbox"}], "fillCount": 0}
            ),
            "multiple",
        )
        self.assertEqual(
            hike_homework.resolve_question_type(
                {"typeText": "3.判断题", "options": [{"inputType": "radio"}], "fillCount": 0}
            ),
            "judge",
        )
        self.assertEqual(
            hike_homework.resolve_question_type(
                {"typeText": "4.简答题", "options": [], "fillCount": 1}
            ),
            "fill",
        )
        self.assertEqual(
            hike_homework.resolve_question_type(
                {"typeText": "", "options": [], "fillCount": 2}
            ),
            "fill",
        )

    def test_parse_ai_reply_for_choices_and_fills(self):
        opts = ["A. 选项一", "B. 选项二", "C. 选项三"]
        self.assertEqual(
            hike_homework.parse_hike_ai_reply('```answer\n[{"id": 0}]\n```', "single", opts),
            ([0], []),
        )
        self.assertEqual(
            hike_homework.parse_hike_ai_reply('```answer\n[0]\n```', "single", opts),
            ([0], []),
        )
        self.assertEqual(
            hike_homework.parse_hike_ai_reply('```answer\n[{"id": 1}]\n```', "single", opts),
            ([1], []),
        )
        self.assertEqual(
            hike_homework.parse_hike_ai_reply(
                '```answer\n[{"id": 0}, {"id": 2}]\n```', "multiple", opts
            ),
            ([0, 2], []),
        )
        self.assertEqual(
            hike_homework.parse_hike_ai_reply("AC", "multiple", opts),
            ([0, 2], []),
        )
        self.assertEqual(
            hike_homework.parse_hike_ai_reply('```answer\n["选项一"]\n```', "single", opts),
            ([0], []),
        )
        self.assertEqual(
            hike_homework.parse_hike_ai_reply('```answer\n{"id": 0}\n```', "single", opts),
            ([0], []),
        )
        self.assertEqual(
            hike_homework.parse_hike_ai_reply("```answer\n[{'id': 0}]\n```", "single", opts),
            ([0], []),
        )
        self.assertEqual(
            hike_homework.parse_hike_ai_reply(
                '```answer\n["A. 选项一 (id=0)", "id=2"]\n```', "multiple", opts
            ),
            ([0, 2], []),
        )
        self.assertEqual(
            hike_homework.parse_hike_ai_reply(
                '```answer\n["光的折射", "全反射"]\n```', "fill", [], fill_count=2
            ),
            ([], ["光的折射", "全反射"]),
        )
        self.assertEqual(
            hike_homework.parse_hike_ai_reply("FILL: 牛顿第二定律", "fill", [], fill_count=1),
            ([], ["牛顿第二定律"]),
        )

    def test_parse_ai_reply_for_judge_polarity_and_id_zero(self):
        judge_opts = ["A. 对", "B. 错"]
        self.assertEqual(
            hike_homework.parse_hike_ai_reply('```answer\n[{"id": 0}]\n```', "judge", judge_opts),
            ([0], []),
        )
        self.assertEqual(
            hike_homework.parse_hike_ai_reply('```answer\n["正确"]\n```', "judge", judge_opts),
            ([0], []),
        )
        self.assertEqual(
            hike_homework.parse_hike_ai_reply('```answer\n["错误"]\n```', "judge", judge_opts),
            ([1], []),
        )
        self.assertEqual(
            hike_homework.parse_hike_ai_reply('```answer\n[true]\n```', "judge", judge_opts),
            ([0], []),
        )
        self.assertEqual(
            hike_homework.parse_hike_ai_reply('```answer\n["F"]\n```', "judge", judge_opts),
            ([1], []),
        )
        self.assertEqual(
            hike_homework.parse_hike_ai_reply("答案：正确", "judge", judge_opts),
            ([0], []),
        )
        self.assertEqual(
            hike_homework.parse_hike_ai_reply("本题说法错误", "judge", judge_opts),
            ([1], []),
        )

    def test_question_needs_vision(self):
        self.assertTrue(
            hike_homework.question_needs_vision(
                {"hasImage": True, "stemHasImage": True, "title": "", "optionEmptyWithImage": False}
            )
        )
        self.assertTrue(
            hike_homework.question_needs_vision(
                {
                    "hasImage": True,
                    "stemHasImage": False,
                    "title": "下列图像中正确的是",
                    "optionEmptyWithImage": True,
                }
            )
        )
        self.assertFalse(
            hike_homework.question_needs_vision(
                {
                    "hasImage": True,
                    "stemHasImage": True,
                    "title": "如下图所示，电路的等效电阻为多少欧姆？",
                    "optionEmptyWithImage": False,
                }
            )
        )


class _FakeOption:
    def __init__(self, checked: bool = False):
        self.checked = checked
        self.clicks = 0

    async def evaluate(self, js):
        if "checked" in js and "active" in js:
            return self.checked
        self.checked = not self.checked
        return True

    async def scroll_into_view_if_needed(self, **_kwargs):
        return None

    async def click(self, **_kwargs):
        self.clicks += 1
        self.checked = not self.checked


class _FakeQuestionHandle:
    def __init__(self, info: dict, options: list | None = None):
        self.info = info
        self.options = options or []
        self.filled_values = []

    async def evaluate(self, js, arg=None):
        if js == hike_homework.JS_EXTRACT_HIKE_QUESTION:
            return self.info
        if js == hike_homework.JS_FILL_HIKE_INPUTS:
            self.filled_values = list(arg or [])
            return len(self.filled_values)
        return True

    async def screenshot(self, **_kwargs):
        return b"fake-png"


class _FakePage:
    def __init__(self, url: str):
        self.url = url

    async def wait_for_load_state(self, *_args, **_kwargs):
        return None

    async def wait_for_timeout(self, _ms):
        return None


class HikeHomeworkFlowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        patcher = patch.object(hike_homework, "logger", _QuietLogger())
        patcher.start()
        self.addCleanup(patcher.stop)

    async def test_answers_single_fill_and_skips_answered_question(self):
        opt0, opt1 = _FakeOption(), _FakeOption()
        q1 = _FakeQuestionHandle(
            {
                "questionId": "1001",
                "typeText": "1.单选题",
                "title": "中国的首都是？",
                "options": [
                    {"idx": 0, "text": "A. 上海", "checked": False, "inputType": "radio", "hasImage": False},
                    {"idx": 1, "text": "B. 北京", "checked": False, "inputType": "radio", "hasImage": False},
                ],
                "fillCount": 0,
                "hasAnswer": False,
                "hasImage": False,
                "stemHasImage": False,
                "optionEmptyWithImage": False,
            },
            options=[opt0, opt1],
        )
        q2 = _FakeQuestionHandle(
            {
                "questionId": "1002",
                "typeText": "2.单选题",
                "title": "已有答案的题目",
                "options": [
                    {"idx": 0, "text": "A. 是", "checked": True, "inputType": "radio", "hasImage": False},
                ],
                "fillCount": 0,
                "hasAnswer": True,
                "hasImage": False,
                "stemHasImage": False,
                "optionEmptyWithImage": False,
            },
            options=[_FakeOption(checked=True)],
        )
        q3 = _FakeQuestionHandle(
            {
                "questionId": "1003",
                "typeText": "3.填空题",
                "title": "水的化学式是___",
                "options": [],
                "fillCount": 1,
                "hasAnswer": False,
                "hasImage": False,
                "stemHasImage": False,
                "optionEmptyWithImage": False,
            },
            options=[],
        )

        questions = [q1, q2, q3]
        cursor = {"idx": 0}

        async def fake_visible(_page):
            return questions[cursor["idx"]]

        async def fake_visible_opts(handle):
            return handle.options

        async def fake_goto_next(_page, _sig, _seen, _visited=None):
            if cursor["idx"] + 1 < len(questions):
                cursor["idx"] += 1
                return True, True
            return False, False

        ai_replies = iter(['```answer\n[{"id": 1}]\n```', '```answer\n["H2O"]\n```'])
        save_submit = AsyncMock(return_value=False)

        with (
            patch.object(hike_homework.llm, "conf", return_value={"auto_submit": False}),
            patch.object(hike_homework.llm, "enabled", return_value=True),
            patch.object(hike_homework.llm, "provider_label", return_value="DeepSeek"),
            patch.object(hike_homework.llm, "chat_sync", side_effect=lambda *_a, **_kw: next(ai_replies)),
            patch("modules.slider.captcha_visible", new=AsyncMock(return_value=False)),
            patch("modules.quiz_page.make_zhidao_answerer", new=AsyncMock(return_value=None)),
            patch.object(hike_homework, "_wait_question", new=AsyncMock(return_value=q1)),
            patch.object(hike_homework, "_visible_question", new=fake_visible),
            patch.object(hike_homework, "_visible_options", new=fake_visible_opts),
            patch.object(
                hike_homework,
                "_answer_card_info",
                new=AsyncMock(
                    return_value=[
                        {"idx": 0, "qid": "1001", "active": True},
                        {"idx": 1, "qid": "1002", "active": False},
                        {"idx": 2, "qid": "1003", "active": False},
                    ]
                ),
            ),
            patch.object(hike_homework, "_goto_next", new=fake_goto_next),
            patch.object(hike_homework, "_save_or_submit", new=save_submit),
        ):
            cfg = types.SimpleNamespace(forceRedoAnswered=False, proxy="")
            stats = await hike_homework.auto_answer_hike_homework(_FakePage(HIKE_HW_URL_1), config=cfg)

        self.assertEqual(stats["ok"], 1)
        self.assertEqual(stats["fill"], 1)
        self.assertEqual(stats["skipped"], 1)
        self.assertEqual(stats["fail"], 0)
        self.assertEqual(stats["answered"], 2)
        self.assertFalse(stats["submitted"])
        self.assertTrue(opt1.checked)
        self.assertFalse(opt0.checked)
        self.assertEqual(q3.filled_values, ["H2O"])
        save_submit.assert_awaited_once_with(unittest.mock.ANY, False, label="校内课作业")

    async def test_direct_first_question_bank_bypasses_llm(self):
        opt0, opt1 = _FakeOption(), _FakeOption()
        q1 = _FakeQuestionHandle(
            {
                "questionId": "2001",
                "typeText": "1.判断题",
                "title": "地球绕太阳公转",
                "options": [
                    {"idx": 0, "text": "A. 正确", "checked": False, "inputType": "radio", "hasImage": False},
                    {"idx": 1, "text": "B. 错误", "checked": False, "inputType": "radio", "hasImage": False},
                ],
                "fillCount": 0,
                "hasAnswer": False,
                "hasImage": False,
                "stemHasImage": False,
                "optionEmptyWithImage": False,
            },
            options=[opt0, opt1],
        )

        fake_bank = MagicMock()
        fake_bank.is_direct_first.return_value = True
        fake_bank.can_query.return_value = True
        fake_bank.query_result.return_value = QuestionBankResult(answer="正确", ai=False)
        fake_bank.resolve_direct_options.return_value = [0]

        with (
            patch.object(hike_homework, "QuestionBankHelper", return_value=fake_bank),
            patch.object(hike_homework.llm, "conf", return_value={"auto_submit": True}),
            patch.object(hike_homework.llm, "enabled", return_value=False),
            patch.object(hike_homework.llm, "vision_enabled", return_value=False),
            patch("modules.slider.captcha_visible", new=AsyncMock(return_value=False)),
            patch("modules.quiz_page.make_zhidao_answerer", new=AsyncMock(return_value=None)),
            patch.object(hike_homework, "_wait_question", new=AsyncMock(return_value=q1)),
            patch.object(hike_homework, "_visible_question", new=AsyncMock(return_value=q1)),
            patch.object(hike_homework, "_visible_options", new=AsyncMock(return_value=[opt0, opt1])),
            patch.object(
                hike_homework,
                "_answer_card_info",
                new=AsyncMock(return_value=[{"idx": 0, "qid": "2001", "active": True}]),
            ),
            patch.object(hike_homework, "_goto_next", new=AsyncMock(return_value=(False, False))),
            patch.object(hike_homework, "_save_or_submit", new=AsyncMock(return_value=True)) as save_submit,
        ):
            stats = await hike_homework.auto_answer_hike_homework(_FakePage(HIKE_HW_URL_2))

        self.assertEqual(stats["ok"], 1)
        self.assertTrue(opt0.checked)
        self.assertTrue(stats["submitted"])
        save_submit.assert_awaited_once_with(unittest.mock.ANY, True, label="校内课作业")

    async def test_cancel_event_aborts_without_auto_submit(self):
        q1 = _FakeQuestionHandle(
            {
                "questionId": "3001",
                "typeText": "1.单选题",
                "title": "测试题",
                "options": [{"idx": 0, "text": "A. 1", "checked": False, "inputType": "radio", "hasImage": False}],
                "fillCount": 0,
                "hasAnswer": False,
                "hasImage": False,
                "stemHasImage": False,
                "optionEmptyWithImage": False,
            }
        )
        cancel_ev = threading.Event()
        cancel_ev.set()
        save_submit = AsyncMock(return_value=True)

        with (
            patch.object(hike_homework.llm, "conf", return_value={"auto_submit": True}),
            patch.object(hike_homework.llm, "enabled", return_value=True),
            patch("modules.slider.captcha_visible", new=AsyncMock(return_value=False)),
            patch("modules.quiz_page.make_zhidao_answerer", new=AsyncMock(return_value=None)),
            patch.object(hike_homework, "_wait_question", new=AsyncMock(return_value=q1)),
            patch.object(hike_homework, "_answer_card_info", new=AsyncMock(return_value=[])),
            patch.object(hike_homework, "_save_or_submit", new=save_submit),
        ):
            cfg = types.SimpleNamespace(_cancel_event=cancel_ev, proxy="")
            stats = await hike_homework.auto_answer_hike_homework(_FakePage(HIKE_EXAM_URL), config=cfg)

        self.assertEqual(stats["answered"], 0)
        self.assertFalse(stats["submitted"])
        save_submit.assert_not_awaited()

    async def test_custom_llm_fallback_passes_proxy_and_resolves_option_a(self):
        q1 = _FakeQuestionHandle(
            {
                "questionId": "4001",
                "typeText": "1.判断题",
                "title": "中国特色社会主义理论体系的开篇之作是邓小平理论。",
                "options": [
                    {"idx": 0, "text": "A. 对", "checked": False, "inputType": "radio", "hasImage": False},
                    {"idx": 1, "text": "B. 错", "checked": False, "inputType": "radio", "hasImage": False},
                ],
                "fillCount": 0,
                "hasAnswer": False,
                "hasImage": False,
                "stemHasImage": False,
                "optionEmptyWithImage": False,
            }
        )
        captured_kwargs = {}

        def fake_chat_sync(_prompt, **kwargs):
            captured_kwargs.update(kwargs)
            return '```answer\n[{"id": 0}]\n```'

        fake_bank = MagicMock()
        fake_bank.query_result.return_value = None

        with (
            patch.object(hike_homework.llm, "enabled", return_value=True),
            patch.object(hike_homework.llm, "provider_label", return_value="DeepSeek"),
            patch.object(hike_homework.llm, "chat_sync", side_effect=fake_chat_sync),
        ):
            idxs, fills, source = await hike_homework._solve_question(
                q1,
                q1.info,
                "judge",
                bank_helper=fake_bank,
                llm_breaker=hike_homework.LlmCircuitBreaker(),
                zhidao_answerer=lambda _p: "无法解析的内容",
                proxy="http://127.0.0.1:7890",
            )

        self.assertEqual(idxs, [0])
        self.assertEqual(fills, [])
        self.assertEqual(source, "DeepSeek")
        self.assertEqual(captured_kwargs.get("proxy"), "http://127.0.0.1:7890")
        self.assertTrue(captured_kwargs.get("stream"))

    async def test_homework_facade_and_quiz_page_capture_dispatch_to_hike_engine(self):
        hike_handler = AsyncMock(return_value={"ok": 2, "fill": 0, "fail": 0, "answered": 2, "submitted": False})
        page = _FakePage(HIKE_HW_URL_1)

        with patch.object(homework, "auto_answer_hike_homework", hike_handler):
            res = await homework.auto_answer_homework(page, config=None)
        self.assertEqual(res["answered"], 2)
        hike_handler.assert_awaited_once()

        quiz_page.ANSWERED.clear()
        hike_handler2 = AsyncMock(return_value={"answered": 1, "submitted": False})
        with (
            patch.object(quiz_page.asyncio, "sleep", new=AsyncMock()),
            patch.object(homework, "auto_answer_hike_homework", hike_handler2),
        ):
            await quiz_page.auto_answer_new_page(page, config=None)
        hike_handler2.assert_awaited_once_with(page, None)


if __name__ == "__main__":
    unittest.main()
