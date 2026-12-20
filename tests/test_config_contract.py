# encoding=utf-8
"""跨层配置与版本契约测试（Python <-> Rust Tauri <-> React JS）。

确保以下文件之间的配置字段名、INI 键名、默认值、题库范围/模式与版本号保持严格同步，
任何单边改动导致契约漂移时立即在 CI 拦截：
- modules/configs.py
- modules/version.py
- modules/question_bank.py
- modules/backend/state_reducer.py
- gui/src-tauri/src/config/model.rs
- gui/src-tauri/src/config/ini.rs
- gui/src-tauri/src/config/llm.rs
- gui/src-tauri/src/backend.rs (或重构后的 gui/src-tauri/src/backend/**/*.rs)
- gui/src/lib/configModel.js
- gui/src/lib/tauriApi.js
- gui/package.json
- gui/src-tauri/Cargo.toml
- gui/src-tauri/tauri.conf.json
"""
from __future__ import annotations

import configparser
import json
from pathlib import Path
import re
import tempfile
import unittest

from modules import question_bank, version
from modules.backend.state_reducer import default_run_state
from modules.configs import CONFIG_TEMPLATE, DEFAULT_MIRRORS, LLM_TEMPLATE, Config

ROOT = Path(__file__).resolve().parent.parent
GUI_DIR = ROOT / "gui"
TAURI_DIR = GUI_DIR / "src-tauri"


def _snake_to_camel(name: str) -> str:
    parts = name.split("_")
    return parts[0] + "".join(part.capitalize() for part in parts[1:])


def _strip_js_comments(source: str) -> str:
    """移除 JS 块注释与行注释（保留单/双引号字符串内容），兼容 JSDoc 注释演进。"""
    out: list[str] = []
    idx = 0
    length = len(source)
    in_quote: str | None = None
    while idx < length:
        ch = source[idx]
        nxt = source[idx + 1] if idx + 1 < length else ""
        if in_quote:
            out.append(ch)
            if ch == "\\" and idx + 1 < length:
                out.append(nxt)
                idx += 2
                continue
            if ch == in_quote:
                in_quote = None
            idx += 1
            continue
        if ch in ("'", '"', "`"):
            in_quote = ch
            out.append(ch)
            idx += 1
            continue
        if ch == "/" and nxt == "/":
            idx += 2
            while idx < length and source[idx] != "\n":
                idx += 1
            continue
        if ch == "/" and nxt == "*":
            idx += 2
            while idx + 1 < length and not (source[idx] == "*" and source[idx + 1] == "/"):
                idx += 1
            idx += 2
            continue
        out.append(ch)
        idx += 1
    return "".join(out)


def _extract_balanced_block(text: str, start_brace_idx: int) -> str:
    """从指定 `{` 位置提取配对的花括号块（含首尾花括号）。"""
    assert text[start_brace_idx] == "{"
    depth = 0
    in_quote: str | None = None
    idx = start_brace_idx
    length = len(text)
    while idx < length:
        ch = text[idx]
        if in_quote:
            if ch == "\\" and idx + 1 < length:
                idx += 2
                continue
            if ch == in_quote:
                in_quote = None
            idx += 1
            continue
        if ch in ("'", '"', "`"):
            in_quote = ch
            idx += 1
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start_brace_idx : idx + 1]
        idx += 1
    raise AssertionError("Unclosed brace block")


def _extract_js_object_literal(source: str, anchor_pattern: str) -> str:
    cleaned = _strip_js_comments(source)
    match = re.search(anchor_pattern, cleaned, flags=re.S)
    if not match:
        raise AssertionError(f"Anchor not found in JS source: {anchor_pattern}")
    brace_idx = cleaned.find("{", match.end() - 1)
    if brace_idx == -1:
        raise AssertionError(f"Opening brace not found after anchor: {anchor_pattern}")
    return _extract_balanced_block(cleaned, brace_idx)


def _parse_top_level_js_object(block: str) -> dict[str, str]:
    """解析 JS 对象字面量的顶层 `key: raw_expr` 映射。"""
    assert block.startswith("{") and block.endswith("}")
    inner = block[1:-1]
    entries: dict[str, str] = {}
    idx = 0
    length = len(inner)
    depth_brace = 0
    depth_bracket = 0
    depth_paren = 0
    in_quote: str | None = None
    token_start = 0

    def _flush(segment: str) -> None:
        seg = segment.strip()
        if not seg or seg.startswith("..."):
            return
        colon = seg.find(":")
        if colon == -1:
            return
        raw_key = seg[:colon].strip().strip("'\"")
        raw_val = seg[colon + 1 :].strip()
        if raw_key:
            entries[raw_key] = raw_val

    while idx < length:
        ch = inner[idx]
        if in_quote:
            if ch == "\\" and idx + 1 < length:
                idx += 2
                continue
            if ch == in_quote:
                in_quote = None
            idx += 1
            continue
        if ch in ("'", '"', "`"):
            in_quote = ch
        elif ch == "{":
            depth_brace += 1
        elif ch == "}":
            depth_brace -= 1
        elif ch == "[":
            depth_bracket += 1
        elif ch == "]":
            depth_bracket -= 1
        elif ch == "(":
            depth_paren += 1
        elif ch == ")":
            depth_paren -= 1
        elif ch == "," and depth_brace == 0 and depth_bracket == 0 and depth_paren == 0:
            _flush(inner[token_start:idx])
            token_start = idx + 1
        idx += 1
    _flush(inner[token_start:])
    return entries


def _parse_js_scalar(raw_expr: str):
    expr = raw_expr.strip()
    if expr == "true":
        return True
    if expr == "false":
        return False
    if expr == "null":
        return None
    if (expr.startswith("'") and expr.endswith("'")) or (
        expr.startswith('"') and expr.endswith('"')
    ):
        return expr[1:-1]
    if re.fullmatch(r"-?\d+", expr):
        return int(expr)
    if re.fullmatch(r"-?\d+\.\d+", expr):
        return float(expr)
    return None


def _parse_rust_struct_fields(source: str, struct_name: str) -> list[str]:
    match = re.search(rf"pub\s+struct\s+{re.escape(struct_name)}\s*\{{", source)
    if not match:
        raise AssertionError(f"Rust struct not found: {struct_name}")
    block = _extract_balanced_block(source, match.end() - 1)
    return re.findall(r"^\s*pub\s+([a-zA-Z_][a-zA-Z0-9_]*)\s*:", block, flags=re.M)


def _parse_rust_default_body(source: str, struct_name: str) -> str:
    match = re.search(
        rf"impl\s+Default\s+for\s+{re.escape(struct_name)}\s*\{{",
        source,
    )
    if not match:
        raise AssertionError(f"Rust Default impl not found for {struct_name}")
    impl_block = _extract_balanced_block(source, match.end() - 1)
    self_match = re.search(r"Self\s*\{", impl_block)
    if not self_match:
        raise AssertionError(f"Self literal not found in Default impl for {struct_name}")
    return _extract_balanced_block(impl_block, self_match.end() - 1)


def _parse_rust_default_scalars(source: str, struct_name: str) -> dict[str, object]:
    """解析 Rust `impl Default` 中的标量默认值（支持调用文件内零参 default_* 辅助函数）。"""
    helper_values: dict[str, object] = {}
    for fn_match in re.finditer(
        r"fn\s+(default_[a-zA-Z0-9_]+)\s*\(\s*\)\s*->\s*[^{]+\{([^}]+)\}",
        source,
    ):
        fn_name = fn_match.group(1)
        body = fn_match.group(2).strip()
        parsed = _parse_rust_scalar_expr(body, {})
        if parsed is not _UNRESOLVED:
            helper_values[fn_name] = parsed

    body = _parse_rust_default_body(source, struct_name)
    result: dict[str, object] = {}
    for line in body[1:-1].splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("//"):
            continue
        m = re.match(r"^([a-zA-Z_][a-zA-Z0-9_]*)\s*:\s*(.+?),?$", stripped)
        if not m:
            continue
        field_name, raw_expr = m.group(1), m.group(2).strip().rstrip(",")
        val = _parse_rust_scalar_expr(raw_expr, helper_values)
        if val is not _UNRESOLVED:
            result[field_name] = val
    return result


_UNRESOLVED = object()


def _parse_rust_scalar_expr(expr: str, helpers: dict[str, object]):
    expr = expr.strip()
    if expr == "true":
        return True
    if expr == "false":
        return False
    if expr == "String::new()":
        return ""
    m_str = re.fullmatch(r'"([^"]*)"\.to_string\(\)', expr)
    if m_str:
        return m_str.group(1)
    if re.fullmatch(r"-?\d+", expr):
        return int(expr)
    if re.fullmatch(r"-?\d+\.\d+", expr):
        return float(expr)
    m_vec_str = re.fullmatch(r"vec!\[(.*)\]", expr)
    if m_vec_str:
        items = re.findall(r'"([^"]*)"\.to_string\(\)', m_vec_str.group(1))
        if items:
            return items
    m_call = re.fullmatch(r"(default_[a-zA-Z0-9_]+)\(\)", expr)
    if m_call and m_call.group(1) in helpers:
        return helpers[m_call.group(1)]
    return _UNRESOLVED


def _read_rust_backend_sources() -> str:
    """兼容单文件 `backend.rs` 与拆分后的目录模块 `backend/**/*.rs`。"""
    single = TAURI_DIR / "src" / "backend.rs"
    folder = TAURI_DIR / "src" / "backend"
    parts: list[str] = []
    if single.is_file():
        parts.append(single.read_text(encoding="utf-8"))
    if folder.is_dir():
        for rs_file in sorted(folder.rglob("*.rs")):
            parts.append(rs_file.read_text(encoding="utf-8"))
    if not parts:
        raise AssertionError("Neither gui/src-tauri/src/backend.rs nor backend/ exists")
    return "\n".join(parts)


def _parse_rust_ini_sections(ini_source: str) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """分别提取 `ini.rs` 中 `parse_ini_str` 接受的键与 `render_ini_str` 输出的键。"""
    parse_match = re.search(r"pub\s+fn\s+parse_ini_str\b[^{]+\{", ini_source)
    render_match = re.search(r"pub\s+fn\s+render_ini_str\b[^{]+\{", ini_source)
    assert parse_match and render_match
    parse_body = _extract_balanced_block(ini_source, parse_match.end() - 1)
    render_body = _extract_balanced_block(ini_source, render_match.end() - 1)

    parsed_keys: dict[str, set[str]] = {}
    for sec_match in re.finditer(
        r'"([a-z0-9-]+)"\s*=>\s*match\s+key\.as_str\(\)\s*\{',
        parse_body,
    ):
        section = sec_match.group(1)
        sec_block = _extract_balanced_block(parse_body, sec_match.end() - 1)
        keys = set()
        for arm in re.finditer(r'^\s*((?:"[a-z0-9_]+"(?:\s*\|\s*"[a-z0-9_]+")*))', sec_block, flags=re.M):
            for key_name in re.findall(r'"([a-z0-9_]+)"', arm.group(1)):
                keys.add(key_name)
        parsed_keys[section] = keys

    rendered_keys: dict[str, set[str]] = {}
    current_section: str | None = None
    for line in render_body.splitlines():
        sec_hit = re.search(r'"\[([a-z0-9-]+)\]"', line)
        if sec_hit:
            current_section = sec_hit.group(1)
            rendered_keys.setdefault(current_section, set())
            continue
        if current_section and current_section != "course-url":
            key_hit = re.search(r'"([A-Za-z_][A-Za-z0-9_]*)\s*=\s*\{[^}]*\}"', line)
            if key_hit:
                rendered_keys[current_section].add(key_hit.group(1).lower())
    return parsed_keys, rendered_keys


class VersionContractTests(unittest.TestCase):
    def test_gui_and_engine_versions_match_across_python_rust_and_js(self):
        py_gui_ver = version.__gui_version__
        py_engine_ver = version.__engine_version__
        py_full_ver = version.__version__

        self.assertTrue(
            py_full_ver.startswith(py_engine_ver),
            f"__version__ ({py_full_ver}) must start with __engine_version__ ({py_engine_ver})",
        )

        pkg_json = json.loads((GUI_DIR / "package.json").read_text(encoding="utf-8"))
        self.assertEqual(pkg_json["version"], py_gui_ver, "gui/package.json version drifted")

        tauri_conf = json.loads((TAURI_DIR / "tauri.conf.json").read_text(encoding="utf-8"))
        self.assertEqual(tauri_conf["version"], py_gui_ver, "tauri.conf.json version drifted")

        cargo_toml = (TAURI_DIR / "Cargo.toml").read_text(encoding="utf-8")
        pkg_section = cargo_toml.split("[package]", 1)[1].split("\n[", 1)[0]
        cargo_ver_match = re.search(r'^\s*version\s*=\s*"([^"]+)"', pkg_section, flags=re.M)
        self.assertIsNotNone(cargo_ver_match, "Could not parse Cargo.toml [package].version")
        self.assertEqual(cargo_ver_match.group(1), py_gui_ver, "Cargo.toml version drifted")

        backend_rs = _read_rust_backend_sources()
        rust_backend_ver = re.search(
            r'backend_version\s*:\s*"([^"]+)"\.to_string\(\)',
            backend_rs,
        )
        self.assertIsNotNone(rust_backend_ver, "Could not locate default backend_version in Rust")
        self.assertEqual(
            rust_backend_ver.group(1),
            py_full_ver,
            "Rust backend_version fallback drifted from modules/version.py:__version__",
        )

        tauri_mock_js = (GUI_DIR / "src" / "lib" / "tauriMock.js").read_text(encoding="utf-8")
        mock_runtime_block = _extract_js_object_literal(tauri_mock_js, r"runtime\s*:\s*\{")
        mock_runtime = _parse_top_level_js_object(mock_runtime_block)
        self.assertEqual(
            _parse_js_scalar(mock_runtime["version"]),
            py_gui_ver,
            "gui/src/lib/tauriMock.js mock runtime.version drifted",
        )
        self.assertEqual(
            _parse_js_scalar(mock_runtime["backendVersion"]),
            py_full_ver,
            "gui/src/lib/tauriMock.js mock runtime.backendVersion drifted",
        )


class ConfigSchemaContractTests(unittest.TestCase):
    def setUp(self):
        self.model_rs = (TAURI_DIR / "src" / "config" / "model.rs").read_text(encoding="utf-8")
        self.ini_rs = (TAURI_DIR / "src" / "config" / "ini.rs").read_text(encoding="utf-8")
        self.config_model_js = (GUI_DIR / "src" / "lib" / "configModel.js").read_text(
            encoding="utf-8"
        )

    def test_rust_and_js_autovisor_config_keys_and_defaults_match(self):
        rust_fields = _parse_rust_struct_fields(self.model_rs, "AutovisorConfig")
        rust_camel_keys = {_snake_to_camel(field) for field in rust_fields}

        js_default_block = _extract_js_object_literal(
            self.config_model_js,
            r"export\s+function\s+defaultConfig\s*\(\s*\)\s*\{\s*return\s*\{",
        )
        js_entries = _parse_top_level_js_object(js_default_block)
        js_keys = set(js_entries.keys())

        self.assertEqual(
            rust_camel_keys,
            js_keys,
            f"AutovisorConfig keys drifted! Only in Rust: {rust_camel_keys - js_keys}, "
            f"Only in JS: {js_keys - rust_camel_keys}",
        )

        rust_defaults = _parse_rust_default_scalars(self.model_rs, "AutovisorConfig")
        self.assertGreater(len(rust_defaults), 30, "Expected to parse >30 Rust default fields")
        for snake_key, rust_val in rust_defaults.items():
            camel_key = _snake_to_camel(snake_key)
            js_val = _parse_js_scalar(js_entries[camel_key])
            self.assertIsNotNone(
                js_val,
                f"Expected scalar default in JS defaultConfig() for {camel_key}",
            )
            self.assertEqual(
                rust_val,
                js_val,
                f"Default value mismatch for {camel_key}: Rust={rust_val!r} vs JS={js_val!r}",
            )

    def test_default_mirrors_match_across_python_rust_and_js(self):
        match = re.search(r"impl\s+Default\s+for\s+AutovisorConfig\s*\{", self.model_rs)
        self.assertIsNotNone(match)
        impl_block = _extract_balanced_block(self.model_rs, match.end() - 1)
        rust_mirrors = dict(
            re.findall(
                r'mirrors\.insert\(\s*"([^"]+)"\.to_string\(\)\s*,\s*"([^"]+)"\.to_string\(\)\s*,?\s*\)',
                impl_block,
                flags=re.S,
            )
        )
        self.assertEqual(rust_mirrors, DEFAULT_MIRRORS, "Rust default mirrors drifted")

        js_default_block = _extract_js_object_literal(
            self.config_model_js,
            r"export\s+function\s+defaultConfig\s*\(\s*\)\s*\{\s*return\s*\{",
        )
        js_entries = _parse_top_level_js_object(js_default_block)
        js_mirrors_raw = _parse_top_level_js_object(js_entries["mirrors"])
        js_mirrors = {k: _parse_js_scalar(v) for k, v in js_mirrors_raw.items()}
        self.assertEqual(js_mirrors, DEFAULT_MIRRORS, "JS default mirrors drifted")

    def test_python_config_template_and_rust_ini_keys_stay_in_sync(self):
        parser = configparser.ConfigParser()
        parser.read_string(CONFIG_TEMPLATE)
        py_ini_keys: dict[str, set[str]] = {}
        for section in parser.sections():
            if section == "course-url":
                continue
            py_ini_keys[section.lower()] = {opt.lower() for opt in parser.options(section)}

        rust_parsed, rust_rendered = _parse_rust_ini_sections(self.ini_rs)

        self.assertEqual(
            set(py_ini_keys.keys()),
            set(rust_rendered.keys()) - {"course-url"},
            "INI sections mismatch between Python CONFIG_TEMPLATE and Rust render_ini_str",
        )
        for section, expected_keys in py_ini_keys.items():
            self.assertEqual(
                expected_keys,
                rust_rendered.get(section, set()),
                f"Section [{section}] keys drifted between CONFIG_TEMPLATE and render_ini_str",
            )
            missing_in_parser = expected_keys - rust_parsed.get(section, set())
            self.assertFalse(
                missing_in_parser,
                f"Section [{section}] keys missing in Rust parse_ini_str: {missing_in_parser}",
            )

    def test_python_config_parsed_defaults_match_rust_and_js(self):
        js_default_block = _extract_js_object_literal(
            self.config_model_js,
            r"export\s+function\s+defaultConfig\s*\(\s*\)\s*\{\s*return\s*\{",
        )
        js_entries = _parse_top_level_js_object(js_default_block)
        js_defaults = {k: _parse_js_scalar(v) for k, v in js_entries.items()}

        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.ini"
            mirrors_path = Path(tmp) / "mirrors.json"
            cfg_path.write_text(CONFIG_TEMPLATE, encoding="utf-8")
            mirrors_path.write_text(json.dumps(DEFAULT_MIRRORS), encoding="utf-8")
            cfg = Config(str(cfg_path), str(mirrors_path))

            # 校验 Python Config 实例解析默认值与 JS/Rust 一一对齐
            py_to_js_map = {
                "loginMode": cfg.login_mode,
                "username": cfg.username,
                "schoolId": cfg.school_id,
                "schoolName": cfg.school_name,
                "studentId": cfg.student_id,
                "password": cfg.password,
                "qrLogin": cfg.qr_login,
                "qrTerminal": cfg.qr_terminal,
                "qrUnicode": cfg.qr_unicode,
                "qrSaveDir": cfg.qr_save_dir,
                "exePath": cfg.exe_path,
                "proxy": cfg.proxy,
                "attachExistingChrome": cfg.attach_existing_chrome,
                "cdpUrl": cfg.cdp_url,
                "enableAutoCaptcha": cfg.enableAutoCaptcha,
                "enableHideWindow": cfg.enableHideWindow,
                "autoHideOnBlurSeconds": cfg.autoHideOnBlurSeconds,
                "fullResourceRecheck": cfg.fullResourceRecheck,
                "shutdownOnComplete": cfg.shutdownOnComplete,
                "enableDebugLog": cfg.enableDebugLog,
                "logMaxSizeMb": cfg.log_max_size_mb,
                "logRetentionDays": cfg.log_retention_days,
                "logMaxFiles": cfg.log_max_files,
                "logCompressAfterDays": cfg.log_compress_after_days,
                "notificationProvider": cfg.notification_provider,
                "notificationUrl": cfg.notification_url,
                "notificationTgChatId": cfg.notification_tg_chat_id,
                "notifyOnVerify": cfg.notify_on_verify,
                "notifyOnFinish": cfg.notify_on_finish,
                "notifyOnError": cfg.notify_on_error,
                "limitMaxTime": cfg.limitMaxTime,
                "limitSpeed": cfg.limitSpeed,
                "soundOff": cfg.soundOff,
                "reviewMode": cfg.reviewMode,
                "quizOnlyMode": cfg.quizOnlyMode,
                "enableMastery": cfg.enableMastery,
                "skipAiFreeExam": cfg.skip_ai_free_exam,
                "enableExamApi": cfg.enableExamApi,
                "enableReviewExamApi": cfg.enableReviewExamApi,
                "enableZhidaoQuiz": cfg.enableZhidaoQuiz,
                "enableHomeworkApi": cfg.enableHomeworkApi,
                "enableFormalExamApi": cfg.enableFormalExamApi,
                "enablePptReference": cfg.enablePptReference,
                "enablePopupIntercept": cfg.enablePopupIntercept,
                "forceRedoAnswered": cfg.forceRedoAnswered,
                "homeworkThreshold": cfg.homeworkThreshold,
                "homeworkMaxRedo": cfg.homeworkMaxRedo,
                "masteryTarget": cfg.masteryTarget,
            }
            self.assertEqual(cfg.driver.lower(), str(js_defaults["driver"]).lower())
            for js_key, py_val in py_to_js_map.items():
                self.assertEqual(
                    py_val,
                    js_defaults[js_key],
                    f"Python Config default drifted for {js_key}: "
                    f"Python={py_val!r} vs JS={js_defaults[js_key]!r}",
                )


class LlmConfigContractTests(unittest.TestCase):
    def setUp(self):
        self.llm_rs = (TAURI_DIR / "src" / "config" / "llm.rs").read_text(encoding="utf-8")
        self.config_model_js = (GUI_DIR / "src" / "lib" / "configModel.js").read_text(
            encoding="utf-8"
        )

    def test_llm_config_keys_and_defaults_match_across_python_rust_and_js(self):
        py_camel_keys = {_snake_to_camel(k) for k in LLM_TEMPLATE}
        rust_fields = _parse_rust_struct_fields(self.llm_rs, "LlmConfig")
        rust_camel_keys = {_snake_to_camel(f) for f in rust_fields}

        js_llm_block = _extract_js_object_literal(
            self.config_model_js,
            r"export\s+function\s+defaultLlmConfig\s*\(\s*\)\s*\{\s*return\s*\{",
        )
        js_entries = _parse_top_level_js_object(js_llm_block)
        js_keys = set(js_entries.keys())

        self.assertEqual(py_camel_keys, rust_camel_keys, "Python LLM_TEMPLATE vs Rust LlmConfig keys")
        self.assertEqual(rust_camel_keys, js_keys, "Rust LlmConfig vs JS defaultLlmConfig keys")

        rust_defaults = _parse_rust_default_scalars(self.llm_rs, "LlmConfig")
        for snake_key, py_val in LLM_TEMPLATE.items():
            camel_key = _snake_to_camel(snake_key)
            self.assertIn(snake_key, rust_defaults, f"Missing Rust default for LlmConfig.{snake_key}")
            self.assertEqual(
                rust_defaults[snake_key],
                py_val,
                f"LLM default mismatch for {snake_key}: Rust={rust_defaults[snake_key]!r} vs Python={py_val!r}",
            )
            if camel_key == "questionBankScopes":
                self.assertIn("DEFAULT_QUESTION_BANK_SCOPES", js_entries[camel_key])
            elif camel_key == "questionBankMode":
                self.assertEqual(js_entries[camel_key], "DEFAULT_QUESTION_BANK_MODE")
            else:
                self.assertEqual(
                    _parse_js_scalar(js_entries[camel_key]),
                    py_val,
                    f"LLM default mismatch for {camel_key}: JS={js_entries[camel_key]!r} vs Python={py_val!r}",
                )

    def test_question_bank_scopes_and_modes_match_across_all_layers(self):
        rust_scopes_match = re.search(
            r"pub\s+const\s+QUESTION_BANK_SCOPES\s*:\s*&\[&str\]\s*=\s*&\[([^\]]+)\]",
            self.llm_rs,
        )
        self.assertIsNotNone(rust_scopes_match)
        rust_scopes = tuple(re.findall(r'"([^"]+)"', rust_scopes_match.group(1)))
        self.assertEqual(rust_scopes, question_bank.QUESTION_BANK_SCOPES)

        rust_modes_match = re.search(
            r"pub\s+const\s+QUESTION_BANK_MODES\s*:\s*&\[&str\]\s*=\s*&\[([^\]]+)\]",
            self.llm_rs,
        )
        self.assertIsNotNone(rust_modes_match)
        rust_modes = tuple(re.findall(r'"([^"]+)"', rust_modes_match.group(1)))
        self.assertEqual(rust_modes, question_bank.QUESTION_BANK_MODES)

        cleaned_js = _strip_js_comments(self.config_model_js)
        js_scopes_match = re.search(
            r"export\s+const\s+QUESTION_BANK_SCOPES\s*=\s*\[([^\]]+)\]",
            cleaned_js,
            flags=re.S,
        )
        self.assertIsNotNone(js_scopes_match)
        js_scopes = tuple(re.findall(r"value\s*:\s*'([^']+)'", js_scopes_match.group(1)))
        self.assertEqual(js_scopes, question_bank.QUESTION_BANK_SCOPES)

        js_default_scopes_match = re.search(
            r"export\s+const\s+DEFAULT_QUESTION_BANK_SCOPES\s*=\s*\[([^\]]+)\]",
            cleaned_js,
        )
        self.assertIsNotNone(js_default_scopes_match)
        js_default_scopes = tuple(re.findall(r"'([^']+)'", js_default_scopes_match.group(1)))
        self.assertEqual(js_default_scopes, question_bank.DEFAULT_QUESTION_BANK_SCOPES)

        js_modes_match = re.search(
            r"export\s+const\s+QUESTION_BANK_MODES\s*=\s*\[([^\]]+)\]",
            cleaned_js,
            flags=re.S,
        )
        self.assertIsNotNone(js_modes_match)
        js_modes = tuple(re.findall(r"value\s*:\s*'([^']+)'", js_modes_match.group(1)))
        self.assertEqual(js_modes, question_bank.QUESTION_BANK_MODES)

        js_default_mode_match = re.search(
            r"export\s+const\s+DEFAULT_QUESTION_BANK_MODE\s*=\s*'([^']+)'",
            cleaned_js,
        )
        self.assertIsNotNone(js_default_mode_match)
        self.assertEqual(js_default_mode_match.group(1), question_bank.DEFAULT_QUESTION_BANK_MODE)


class BackendWireContractTests(unittest.TestCase):
    def test_backend_handshake_auth_header_and_events_stay_in_sync(self):
        backend_py = (ROOT / "backend_server.py").read_text(encoding="utf-8")
        backend_rs = _read_rust_backend_sources()
        tauri_api_js = (GUI_DIR / "src" / "lib" / "tauriApi.js").read_text(encoding="utf-8")

        for token in ("autovisor-backend-ready",):
            self.assertIn(token, backend_py)
            self.assertIn(token, backend_rs)
        self.assertIn("X-Autovisor-Token", backend_rs)

        for event_name in ("autovisor-state", "autovisor-backend-status"):
            self.assertIn(f'"{event_name}"', backend_rs)
            self.assertIn(f"'{event_name}'", tauri_api_js)

    def test_run_state_keys_stay_consistent_between_python_and_js_mock(self):
        py_state = default_run_state()
        tauri_mock_js = (GUI_DIR / "src" / "lib" / "tauriMock.js").read_text(encoding="utf-8")
        mock_run_state_block = _extract_js_object_literal(tauri_mock_js, r"runState\s*:\s*\{")
        js_run_state_keys = set(_parse_top_level_js_object(mock_run_state_block).keys())
        # JS mockState.runState 覆盖的所有键必须是 Python RunState 的合法字段
        unknown_in_py = js_run_state_keys - set(py_state.keys())
        self.assertFalse(
            unknown_in_py,
            f"JS mockState.runState contains keys absent from Python default_run_state(): {unknown_in_py}",
        )


if __name__ == "__main__":
    unittest.main()
