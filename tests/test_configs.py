import json
import os
import tempfile
import unittest
from unittest.mock import patch

from modules.configs import Config, ConfigError, ensure_config_files


class ConfigTests(unittest.TestCase):
    def test_exam_api_switch_defaults_on_and_can_be_disabled(self):
        with tempfile.TemporaryDirectory() as directory:
            config_path = os.path.join(directory, "config.ini")
            mirrors_path = os.path.join(directory, "mirrors.json")
            with open(mirrors_path, "w", encoding="utf-8") as file:
                file.write('{"primary":"https://mirror.example/simple"}')
            template = (
                "[user-account]\nusername=\npassword=\n"
                "[browser-option]\ndriver=chrome\nEXE_PATH=\n"
                "[script-option]\n"
                "[course-option]\nsoundOff=true\n{option}\n"
                "[course-url]\nURL1=\n"
            )
            for option, expected in (
                ("", True),
                ("enableExamApi=False", False),
                ("enableExamApi=True", True),
            ):
                with self.subTest(option=option):
                    with open(config_path, "w", encoding="utf-8") as file:
                        file.write(template.format(option=option))
                    config = Config(config_path, mirrors_path)
                    self.assertIs(config.enableExamApi, expected)

    def test_hide_window_defaults_on_and_can_be_disabled(self):
        with tempfile.TemporaryDirectory() as directory:
            config_path = os.path.join(directory, "config.ini")
            mirrors_path = os.path.join(directory, "mirrors.json")
            with open(mirrors_path, "w", encoding="utf-8") as file:
                file.write('{"primary":"https://mirror.example/simple"}')
            template = (
                "[user-account]\nusername=\npassword=\n"
                "[browser-option]\ndriver=chrome\nEXE_PATH=\n"
                "[script-option]\n{option}\n"
                "[course-option]\nsoundOff=true\n"
                "[course-url]\nURL1=\n"
            )
            for option, expected in (
                ("", True),
                ("enableHideWindow=False", False),
                ("enableHideWindow=True", True),
            ):
                with self.subTest(option=option):
                    with open(config_path, "w", encoding="utf-8") as file:
                        file.write(template.format(option=option))
                    config = Config(config_path, mirrors_path)
                    self.assertIs(config.enableHideWindow, expected)

    def test_notification_provider_defaults_to_windows_and_can_be_disabled(self):
        with tempfile.TemporaryDirectory() as directory:
            config_path = os.path.join(directory, "config.ini")
            mirrors_path = os.path.join(directory, "mirrors.json")
            with open(mirrors_path, "w", encoding="utf-8") as file:
                file.write('{"primary":"https://mirror.example/simple"}')
            base = (
                "[user-account]\nusername=\npassword=\n"
                "[browser-option]\ndriver=chrome\nEXE_PATH=\n"
                "[script-option]\n"
                "[course-option]\nsoundOff=true\n"
                "[course-url]\nURL1=\n"
            )
            cases = (
                ("", "Windows"),
                ("[notification]\nurl=\n", "Windows"),
                ("[notification]\nprovider=\n", ""),
                ("[notification]\nprovider=Windows\n", "Windows"),
                ("[notification]\nprovider=Bark\nurl=https://api.day.app/key/\n", "Bark"),
            )
            for extra, expected in cases:
                with self.subTest(extra=extra):
                    with open(config_path, "w", encoding="utf-8") as file:
                        file.write(base + extra)
                    config = Config(config_path, mirrors_path)
                    self.assertEqual(config.notification_provider, expected)

    def test_review_exam_and_zhidao_quiz_switches(self):
        with tempfile.TemporaryDirectory() as directory:
            config_path = os.path.join(directory, "config.ini")
            mirrors_path = os.path.join(directory, "mirrors.json")
            with open(mirrors_path, "w", encoding="utf-8") as file:
                file.write('{"primary":"https://mirror.example/simple"}')
            template = (
                "[user-account]\nusername=\npassword=\n"
                "[browser-option]\ndriver=chrome\nEXE_PATH=\n"
                "[script-option]\n"
                "[course-option]\nsoundOff=true\n{option}\n"
                "[course-url]\nURL1=\n"
            )
            for option, review, zhidao in (
                ("", False, True),
                ("enableReviewExamApi=True\nenableZhidaoQuiz=False", True, False),
                ("enableReviewExamApi=False\nenableZhidaoQuiz=True", False, True),
            ):
                with self.subTest(option=option):
                    with open(config_path, "w", encoding="utf-8") as file:
                        file.write(template.format(option=option))
                    config = Config(config_path, mirrors_path)
                    self.assertIs(config.enableReviewExamApi, review)
                    self.assertIs(config.enableZhidaoQuiz, zhidao)

    def test_review_mode_defaults_off_and_supports_ini_and_cli_override(self):
        from types import SimpleNamespace

        with tempfile.TemporaryDirectory() as directory:
            config_path = os.path.join(directory, "config.ini")
            mirrors_path = os.path.join(directory, "mirrors.json")
            with open(mirrors_path, "w", encoding="utf-8") as file:
                file.write('{"primary":"https://mirror.example/simple"}')
            template = (
                "[user-account]\nusername=\npassword=\n"
                "[browser-option]\ndriver=chrome\nEXE_PATH=\n"
                "[script-option]\n"
                "[course-option]\nsoundOff=true\n{option}\n"
                "[course-url]\nURL1=\n"
            )
            for option, expected in (
                ("", False),
                ("reviewMode=True", True),
                ("reviewMode=False", False),
            ):
                with self.subTest(option=option):
                    with open(config_path, "w", encoding="utf-8") as file:
                        file.write(template.format(option=option))
                    config = Config(config_path, mirrors_path)
                    self.assertIs(config.reviewMode, expected)

            with open(config_path, "w", encoding="utf-8") as file:
                file.write(template.format(option="reviewMode=False"))
            config = Config(config_path, mirrors_path)
            config.apply_cli_overrides(SimpleNamespace(review=True))
            self.assertTrue(config.reviewMode)
            self.assertFalse(config.quizOnlyMode)

    def test_quiz_only_mode_defaults_off_supports_ini_and_cli_override(self):
        from types import SimpleNamespace

        with tempfile.TemporaryDirectory() as directory:
            config_path = os.path.join(directory, "config.ini")
            mirrors_path = os.path.join(directory, "mirrors.json")
            with open(mirrors_path, "w", encoding="utf-8") as file:
                file.write('{"primary":"https://mirror.example/simple"}')
            template = (
                "[user-account]\nusername=\npassword=\n"
                "[browser-option]\ndriver=chrome\nEXE_PATH=\n"
                "[script-option]\n"
                "[course-option]\nsoundOff=true\n{option}\n"
                "[course-url]\nURL1=\n"
            )
            for option, expected in (
                ("", False),
                ("quizOnlyMode=True", True),
                ("quizOnlyMode=False", False),
            ):
                with self.subTest(option=option):
                    with open(config_path, "w", encoding="utf-8") as file:
                        file.write(template.format(option=option))
                    config = Config(config_path, mirrors_path)
                    self.assertIs(config.quizOnlyMode, expected)

            with open(config_path, "w", encoding="utf-8") as file:
                file.write(template.format(option="reviewMode=True\nquizOnlyMode=False"))
            config = Config(config_path, mirrors_path)
            config.apply_cli_overrides(SimpleNamespace(quiz_only=True, review=False))
            self.assertTrue(config.quizOnlyMode)
            self.assertFalse(config.reviewMode)

            with self.assertRaisesRegex(ConfigError, "不能同时启用"):
                config.apply_cli_overrides(SimpleNamespace(quiz_only=True, review=True))

    def test_reports_missing_config_file(self):
        with self.assertRaisesRegex(ConfigError, "未找到配置文件"):
            Config("missing-config.ini")

    def test_reports_missing_required_sections(self):
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False) as file:
            file.write("[user-account]\nusername =\n")
            path = file.name
        try:
            with self.assertRaisesRegex(ConfigError, "缺少必要配置段"):
                Config(path)
        finally:
            os.remove(path)

    def test_reads_configured_mirrors(self):
        mirrors_path = None
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False) as file:
            file.write(
                "[user-account]\nusername=\npassword=\n"
                "[browser-option]\ndriver=edge\nEXE_PATH=\n"
                "[script-option]\nenableAutoCaptcha=true\nenableHideWindow=false\n"
                "[course-option]\nsoundOff=true\n"
                "[course-url]\nURL1=\n"
                "[mirrors]\nprimary=https://mirror.example/simple\n"
            )
            path = file.name
        mirrors_path = path + ".json"
        with open(mirrors_path, "w", encoding="utf-8") as file:
            file.write('{"primary": "https://mirror.example/simple"}')
        try:
            self.assertEqual(
                Config(path, mirrors_path).mirrors,
                {"primary": "https://mirror.example/simple"},
            )
        finally:
            os.remove(path)
            os.remove(mirrors_path)

    def test_frozen_default_mirrors_path_is_next_to_executable(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            data_dir = os.path.join(temp_dir, "data")
            os.mkdir(data_dir)
            mirrors_path = os.path.join(data_dir, "mirrors.json")
            with open(mirrors_path, "w", encoding="utf-8") as file:
                file.write('{"primary": "https://mirror.example/simple"}')
            with patch("modules.configs.sys.frozen", True, create=True), \
                    patch("modules.configs.sys.executable", os.path.join(temp_dir, "Autovisor.exe")):
                self.assertEqual(
                    Config().mirrors,
                    {"primary": "https://mirror.example/simple"},
                )


    def test_reads_config_with_utf8_bom(self):
        with tempfile.NamedTemporaryFile("w", encoding="utf-8-sig", delete=False) as file:
            file.write(
                "[user-account]\nusername=\npassword=\n"
                "[browser-option]\ndriver=edge\nEXE_PATH=\n"
                "[script-option]\nenableAutoCaptcha=false\nenableHideWindow=false\n"
                "[course-option]\nsoundOff=true\n"
                "[course-url]\nURL1=\n"
            )
            path = file.name
        mirrors_path = path + ".json"
        with open(mirrors_path, "w", encoding="utf-8") as file:
            file.write('{"primary": "https://mirror.example/simple"}')
        try:
            self.assertEqual(Config(path, mirrors_path).driver, "edge")
        finally:
            os.remove(path)
            os.remove(mirrors_path)

    def test_reads_mirrors_with_utf8_bom(self):
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False) as file:
            file.write(
                "[user-account]\nusername=\npassword=\n"
                "[browser-option]\ndriver=edge\nEXE_PATH=\n"
                "[script-option]\nenableAutoCaptcha=false\nenableHideWindow=false\n"
                "[course-option]\nsoundOff=true\n"
                "[course-url]\nURL1=\n"
            )
            path = file.name
        mirrors_path = path + ".json"
        with open(mirrors_path, "w", encoding="utf-8-sig") as file:
            file.write('{"primary": "https://mirror.example/simple"}')
        try:
            self.assertEqual(
                Config(path, mirrors_path).mirrors,
                {"primary": "https://mirror.example/simple"},
            )
        finally:
            os.remove(path)
            os.remove(mirrors_path)

    def test_dynamic_properties_use_mtime_cache_and_reload_on_change(self):
        with tempfile.TemporaryDirectory() as directory:
            config_path = os.path.join(directory, "config.ini")
            mirrors_path = os.path.join(directory, "mirrors.json")
            with open(mirrors_path, "w", encoding="utf-8") as file:
                file.write('{"primary":"https://mirror.example/simple"}')
            template = (
                "[user-account]\nusername=\npassword=\n"
                "[browser-option]\ndriver=chrome\nEXE_PATH=\n"
                "[script-option]\n"
                "[course-option]\nsoundOff=true\nlimitSpeed={speed}\nlimitMaxTime={limit}\nmasteryTarget={mastery}\n"
                "[course-url]\nURL1=\n"
            )
            with open(config_path, "w", encoding="utf-8") as file:
                file.write(template.format(speed="1.2", limit="30", mastery="90"))

            config = Config(config_path, mirrors_path)
            with patch.object(config, "_read_config", wraps=config._read_config) as spy:
                self.assertEqual(config.limitSpeed, 1.2)
                self.assertEqual(config.limitMaxTime, 30.0)
                self.assertEqual(config.masteryTarget, 90.0)
                self.assertEqual(spy.call_count, 0)

                with open(config_path, "w", encoding="utf-8") as file:
                    file.write(template.format(speed="1.5", limit="45", mastery="80"))
                new_mtime = (config._config_mtime or 0.0) + 5.0
                os.utime(config_path, (new_mtime, new_mtime))

                # Within 2s throttle window, hot-path property reads skip stat()
                self.assertEqual(config.limitSpeed, 1.2)
                self.assertEqual(spy.call_count, 0)

                # Once >= 2s elapsed, _reload_if_changed stats and reloads once
                config._last_reload_check -= config._reload_check_interval + 0.1
                self.assertEqual(config.limitSpeed, 1.5)
                self.assertEqual(config.limitMaxTime, 45.0)
                self.assertEqual(config.masteryTarget, 80.0)
                self.assertEqual(spy.call_count, 1)

    def test_bool_parsing_log_int_types_and_template_alignment(self):
        from modules.configs import CONFIG_TEMPLATE
        from modules.course_fetcher import classify_course_url
        from modules.llm import infer_provider, SUPPORTED_API_FORMATS

        with tempfile.TemporaryDirectory() as directory:
            config_path = os.path.join(directory, "config.ini")
            mirrors_path = os.path.join(directory, "mirrors.json")
            with open(mirrors_path, "w", encoding="utf-8") as file:
                file.write('{"primary":"https://mirror.example/simple"}')
            with open(config_path, "w", encoding="utf-8") as file:
                file.write(
                    "[user-account]\nusername=\npassword=\nqrLogin=1\nqrTerminal=yes\n"
                    "[browser-option]\ndriver=chrome\nEXE_PATH=\n"
                    "[script-option]\nenableAutoCaptcha=yes\nenableHideWindow=0\n"
                    "enableDebugLog=1\nlog_max_size_mb=12\nlog_retention_days=0\n"
                    "log_max_files=150\nlog_compress_after_days=0\n"
                    "[course-option]\nsoundOff=no\nreviewMode=1\n"
                    "homeworkThreshold=120\nhomeworkMaxRedo=-5\n"
                    "[course-url]\nURL1=\n"
                )
            cfg = Config(config_path, mirrors_path)
            self.assertTrue(cfg.qr_login)
            self.assertTrue(cfg.qr_terminal)
            self.assertTrue(cfg.enableAutoCaptcha)
            self.assertFalse(cfg.enableHideWindow)
            self.assertTrue(cfg.enableDebugLog)
            self.assertFalse(cfg.soundOff)
            self.assertTrue(cfg.reviewMode)
            self.assertIs(type(cfg.log_max_size_mb), int)
            self.assertIs(type(cfg.log_retention_days), int)
            self.assertIs(type(cfg.log_max_files), int)
            self.assertIs(type(cfg.log_compress_after_days), int)
            self.assertEqual(cfg.log_max_size_mb, 12)
            self.assertEqual(cfg.log_retention_days, 0)
            self.assertEqual(cfg.log_max_files, 150)
            self.assertEqual(cfg.log_compress_after_days, 0)
            self.assertEqual(cfg.homeworkThreshold, 100.0)
            self.assertEqual(cfg.homeworkMaxRedo, 3)

        self.assertIn("attachExistingChrome = False", CONFIG_TEMPLATE)
        self.assertIn("cdpUrl = http://127.0.0.1:9222", CONFIG_TEMPLATE)
        self.assertIn("enableDebugLog = False", CONFIG_TEMPLATE)
        self.assertIn("skip_ai_free_exam = True", CONFIG_TEMPLATE)
        self.assertEqual(
            classify_course_url("https://zhihuishu.com/#/dohomework/1/2/3/4/5"),
            "知到作业",
        )
        self.assertEqual(
            classify_course_url("https://zhihuishu.com/#/doexam/1/2/3/4/5"),
            "知到考试",
        )
        self.assertEqual(
            classify_course_url("https://ai-smart-course-student-pro.zhihuishu.com/testDetail/1/2/3/4"),
            "AI 测试详情",
        )
        self.assertIn("openai-responses", SUPPORTED_API_FORMATS)
        self.assertEqual(infer_provider("https://api.deepseek.com", "openai"), "deepseek")
        self.assertEqual(infer_provider("https://custom.relay.example", "anthropic"), "anthropic")



    def test_skip_ai_free_exam_defaults_true_and_supports_both_ini_names(self):
        with tempfile.TemporaryDirectory() as directory:
            config_path = os.path.join(directory, "config.ini")
            mirrors_path = os.path.join(directory, "mirrors.json")
            with open(mirrors_path, "w", encoding="utf-8") as file:
                file.write('{"primary":"https://mirror.example/simple"}')
            template = (
                "[user-account]\nusername=\npassword=\n"
                "[browser-option]\ndriver=chrome\nEXE_PATH=\n"
                "[script-option]\n"
                "[course-option]\nsoundOff=true\n{option}\n"
                "[course-url]\nURL1=\n"
            )
            for option, expected in (
                ("", True),
                ("skip_ai_free_exam=False", False),
                ("skip_ai_free_exam=True", True),
                ("skipAiFreeExam=False", False),
            ):
                with self.subTest(option=option):
                    with open(config_path, "w", encoding="utf-8") as file:
                        file.write(template.format(option=option))
                    config = Config(config_path, mirrors_path)
                    self.assertIs(config.skip_ai_free_exam, expected)


class EnsureConfigFilesTests(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmpdir.cleanup)
        patcher = patch("modules.configs._runtime_root", return_value=self._tmpdir.name)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _config_path(self):
        return os.path.join(self._tmpdir.name, "config.ini")

    def test_generates_missing_files_and_returns_created_list(self):
        created = ensure_config_files(self._config_path())
        names = sorted(os.path.basename(path) for path in created)
        self.assertEqual(names, ["config.ini", "llm.json", "mirrors.json"])
        self.assertTrue(os.path.isfile(self._config_path()))
        self.assertTrue(os.path.isfile(os.path.join(self._tmpdir.name, "data", "llm.json")))
        self.assertTrue(os.path.isfile(os.path.join(self._tmpdir.name, "data", "mirrors.json")))

    def test_never_overwrites_existing_files(self):
        config_path = self._config_path()
        custom = "[user-account]\nusername = kept\n"
        with open(config_path, "w", encoding="utf-8") as file:
            file.write(custom)
        llm_path = os.path.join(self._tmpdir.name, "data", "llm.json")
        os.mkdir(os.path.join(self._tmpdir.name, "data"))
        with open(llm_path, "w", encoding="utf-8") as file:
            file.write('{"api_key": "mine"}')
        created = ensure_config_files(config_path)
        self.assertEqual([os.path.basename(path) for path in created], ["mirrors.json"])
        with open(config_path, encoding="utf-8") as file:
            self.assertEqual(file.read(), custom)
        with open(llm_path, encoding="utf-8") as file:
            self.assertEqual(json.load(file), {"api_key": "mine"})

    def test_generated_config_is_loadable_by_config(self):
        config_path = self._config_path()
        ensure_config_files(config_path)
        config = Config(config_path, os.path.join(self._tmpdir.name, "data", "mirrors.json"))
        self.assertEqual(config.course_urls, [])
        self.assertEqual(config.driver, "edge")
        self.assertTrue(config.enableHideWindow)
        self.assertEqual(config.notification_provider, "Windows")
        self.assertEqual(config.limitMaxTime, 0.0)

    def test_generated_llm_json_has_expected_keys(self):
        ensure_config_files(self._config_path())
        with open(os.path.join(self._tmpdir.name, "data", "llm.json"), encoding="utf-8") as file:
            data = json.load(file)
        self.assertEqual(
            sorted(data),
            [
                "api_base",
                "api_format",
                "api_key",
                "api_version",
                "auto_submit",
                "model",
                "provider",
                "question_bank_mode",
                "question_bank_scopes",
                "question_bank_token",
                "question_bank_url",
                "stream_idle_timeout",
                "stream_timeout",
                "vision_model",
            ],
        )
        self.assertEqual(data["api_key"], "")
        self.assertEqual(data["api_format"], "openai")
        self.assertEqual(data["provider"], "deepseek")
        self.assertEqual(data["question_bank_mode"], "assist")
        self.assertEqual(data["question_bank_scopes"], ["zhidao_exam", "ai_exam"])
        self.assertEqual(data["question_bank_token"], "")
        self.assertEqual(data["question_bank_url"], "https://tk.enncy.cn/query")


if __name__ == "__main__":
    unittest.main()
