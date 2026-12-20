use super::ini::{parse_ini_str, render_ini_str, sanitize_ini_value};
use super::llm::LlmConfig;
use super::model::{
    infer_title, is_https_url, normalize_driver, normalize_login_mode,
    normalize_notification_provider, AutovisorConfig, CourseItem,
};
use crate::browser_detect::{detect_installed_browsers, resolve_browser_choice};
use std::collections::{BTreeMap, HashSet};
use std::fs;
use std::io::Write;
use std::path::Path;
use std::sync::{Mutex, OnceLock};

fn atomic_io_lock() -> &'static Mutex<()> {
    static LOCK: OnceLock<Mutex<()>> = OnceLock::new();
    LOCK.get_or_init(|| Mutex::new(()))
}

pub fn write_file_atomic(target: &Path, content: &[u8], label: &str) -> Result<(), String> {
    let _guard = atomic_io_lock().lock().unwrap_or_else(|e| e.into_inner());
    let parent = target
        .parent()
        .filter(|p| !p.as_os_str().is_empty())
        .unwrap_or_else(|| Path::new("."));
    fs::create_dir_all(parent).map_err(|e| format!("创建 {label} 目录失败: {e}"))?;

    let mut tmp = tempfile::Builder::new()
        .prefix(".tmp-autovisor-")
        .tempfile_in(parent)
        .map_err(|e| format!("创建 {label} 临时文件失败: {e}"))?;

    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let _ = tmp
            .as_file()
            .set_permissions(fs::Permissions::from_mode(0o600));
    }

    tmp.write_all(content)
        .and_then(|_| tmp.as_file().sync_all())
        .map_err(|e| format!("写入 {label} 失败: {e}"))?;

    tmp.persist(target)
        .map_err(|e| format!("保存 {label} 失败: {}", e.error))?;
    Ok(())
}

pub fn load_config_from_dir(base_dir: &Path) -> Result<AutovisorConfig, String> {
    let config_path = base_dir.join("config.ini");
    let (mut cfg, ini_urls) = match fs::read(&config_path) {
        Ok(bytes) => {
            if bytes.contains(&0) {
                return Err("config.ini 文件已损坏（包含非法空字节）".to_string());
            }
            let text = String::from_utf8_lossy(&bytes).to_string();
            parse_ini_str(&text)
        }
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => {
            (AutovisorConfig::default(), Vec::new())
        }
        Err(e) => return Err(format!("读取 config.ini 失败: {e}")),
    };

    // Merge companion metadata (gui_courses.json) to preserve custom titles and unchecked courses
    let meta_path = base_dir.join("data").join("gui_courses.json");
    let saved_courses: Vec<CourseItem> = match fs::read_to_string(&meta_path) {
        Ok(raw) => serde_json::from_str::<Vec<CourseItem>>(raw.trim_start_matches('\u{feff}'))
            .map_err(|e| format!("解析 gui_courses.json 失败: {e}"))?,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Vec::new(),
        Err(e) => return Err(format!("读取 gui_courses.json 失败: {e}")),
    };

    let ini_set: HashSet<String> = ini_urls.iter().cloned().collect();
    let mut merged: Vec<CourseItem> = Vec::new();
    let mut seen: HashSet<String> = HashSet::new();

    for mut item in saved_courses {
        let trimmed = item.url.trim().to_string();
        if !is_https_url(&trimmed) || seen.contains(&trimmed) {
            continue;
        }
        seen.insert(trimmed.clone());
        item.url = trimmed.clone();
        if !ini_urls.is_empty() {
            item.enabled = ini_set.contains(&trimmed);
        }
        merged.push(item);
    }

    for url in ini_urls {
        if seen.insert(url.clone()) {
            let idx = merged.len() + 1;
            merged.push(CourseItem {
                id: format!("course-{idx}"),
                title: infer_title(&url, idx),
                url,
                enabled: true,
                teacher: String::new(),
                school: String::new(),
                progress: String::new(),
                course_type: String::new(),
                auto_detected: false,
            });
        }
    }
    cfg.courses = merged;

    // Auto-select an installed browser on this device when exe_path is empty or invalid
    let detected = detect_installed_browsers();
    if let Some((driver, exe_path)) =
        resolve_browser_choice(&cfg.driver, &cfg.exe_path, &detected)
    {
        cfg.driver = driver;
        cfg.exe_path = exe_path;
    }

    // Load mirrors.json
    let mirrors_path = base_dir.join("data").join("mirrors.json");
    match fs::read_to_string(&mirrors_path) {
        Ok(raw) => {
            let parsed = serde_json::from_str::<BTreeMap<String, String>>(
                raw.trim_start_matches('\u{feff}'),
            )
            .map_err(|e| format!("解析 mirrors.json 失败: {e}"))?;
            if !parsed.is_empty() {
                cfg.mirrors = parsed;
            }
        }
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
        Err(e) => return Err(format!("读取 mirrors.json 失败: {e}")),
    }

    // Load data/llm.json (universal LLM quiz solver)
    let llm_path = base_dir.join("data").join("llm.json");
    match fs::read_to_string(&llm_path) {
        Ok(raw) => {
            let parsed =
                serde_json::from_str::<LlmConfig>(raw.trim_start_matches('\u{feff}'))
                    .map_err(|e| format!("解析 llm.json 失败: {e}"))?;
            cfg.llm = parsed.normalized();
        }
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
        Err(e) => return Err(format!("读取 llm.json 失败: {e}")),
    }

    Ok(cfg)
}

/// 仅从 `config.ini` 轻量读取 `[browser-option] proxy`，避免加载课程/LLM/浏览器探测。
pub fn load_proxy_from_dir(base_dir: &Path) -> String {
    let config_path = base_dir.join("config.ini");
    let Ok(bytes) = fs::read(&config_path) else {
        return String::new();
    };
    if bytes.contains(&0) {
        return String::new();
    }
    let text = String::from_utf8_lossy(&bytes);
    let mut in_browser = false;
    for raw_line in text.trim_start_matches('\u{feff}').lines() {
        let line = raw_line.trim_end_matches('\r').trim();
        if line.is_empty() || line.starts_with(';') || line.starts_with('#') {
            continue;
        }
        if line.starts_with('[') && line.ends_with(']') {
            in_browser = line[1..line.len() - 1]
                .trim()
                .eq_ignore_ascii_case("browser-option");
            continue;
        }
        if !in_browser {
            continue;
        }
        if let Some((k, v)) = raw_line.trim_end_matches('\r').split_once('=') {
            if k.trim().eq_ignore_ascii_case("proxy") {
                return v.trim().to_string();
            }
        }
    }
    String::new()
}

/// 轻量校验是否至少勾选了一门有效课程，无需加载 `llm.json`/`mirrors.json` 或扫描浏览器。
pub fn has_enabled_course_in_dir(base_dir: &Path) -> Result<bool, String> {
    let config_path = base_dir.join("config.ini");
    let mut ini_urls = Vec::new();
    match fs::read(&config_path) {
        Ok(bytes) => {
            if bytes.contains(&0) {
                return Err("config.ini 文件已损坏（包含非法空字节）".to_string());
            }
            let text = String::from_utf8_lossy(&bytes);
            let mut in_course = false;
            for raw_line in text.trim_start_matches('\u{feff}').lines() {
                let raw_no_cr = raw_line.trim_end_matches('\r');
                let line = raw_no_cr.trim();
                if line.is_empty() || line.starts_with(';') || line.starts_with('#') {
                    continue;
                }
                if line.starts_with('[') && line.ends_with(']') {
                    in_course = line[1..line.len() - 1]
                        .trim()
                        .eq_ignore_ascii_case("course-url");
                    continue;
                }
                if !in_course {
                    continue;
                }
                if let Some((_, v)) = raw_no_cr.split_once('=') {
                    let val = v.trim();
                    if is_https_url(val) {
                        ini_urls.push(val.to_string());
                    }
                }
            }
        }
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
        Err(e) => return Err(format!("读取 config.ini 失败: {e}")),
    }

    if !ini_urls.is_empty() {
        return Ok(true);
    }

    let meta_path = base_dir.join("data").join("gui_courses.json");
    match fs::read_to_string(&meta_path) {
        Ok(raw) => {
            let saved_courses =
                serde_json::from_str::<Vec<CourseItem>>(raw.trim_start_matches('\u{feff}'))
                    .map_err(|e| format!("解析 gui_courses.json 失败: {e}"))?;
            Ok(saved_courses
                .iter()
                .any(|item| item.enabled && is_https_url(item.url.trim())))
        }
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(false),
        Err(e) => Err(format!("读取 gui_courses.json 失败: {e}")),
    }
}

fn clean_courses(courses: &[CourseItem]) -> Vec<CourseItem> {
    let mut cleaned_courses = Vec::with_capacity(courses.len());
    let mut seen_urls = HashSet::new();
    for item in courses {
        let trimmed = sanitize_ini_value(&item.url, true);
        if !is_https_url(&trimmed) || !seen_urls.insert(trimmed.clone()) {
            continue;
        }
        let mut copy = item.clone();
        copy.url = trimmed;
        cleaned_courses.push(copy);
    }
    cleaned_courses
}

fn build_normalized_config(
    cfg: &AutovisorConfig,
    cleaned_courses: Vec<CourseItem>,
    llm_norm: LlmConfig,
) -> AutovisorConfig {
    let cdp_clean = sanitize_ini_value(&cfg.cdp_url, true);
    let defaults = AutovisorConfig::default();
    let limit_max_time = if cfg.limit_max_time.is_finite() {
        cfg.limit_max_time.max(0.0)
    } else {
        defaults.limit_max_time
    };
    let limit_speed = if cfg.limit_speed.is_finite() {
        (cfg.limit_speed.clamp(0.5, 1.8) * 10.0).round() / 10.0
    } else {
        defaults.limit_speed
    };
    let mastery_target = if cfg.mastery_target.is_finite() {
        cfg.mastery_target.clamp(1.0, 100.0)
    } else {
        defaults.mastery_target
    };
    let homework_threshold = if cfg.homework_threshold.is_finite() {
        cfg.homework_threshold.clamp(0.0, 100.0)
    } else {
        defaults.homework_threshold
    };

    AutovisorConfig {
        login_mode: normalize_login_mode(&cfg.login_mode),
        username: sanitize_ini_value(&cfg.username, true),
        school_id: sanitize_ini_value(&cfg.school_id, true),
        school_name: sanitize_ini_value(&cfg.school_name, true),
        student_id: sanitize_ini_value(&cfg.student_id, true),
        password: sanitize_ini_value(&cfg.password, false),
        qr_login: cfg.qr_login,
        qr_terminal: cfg.qr_terminal,
        qr_unicode: cfg.qr_unicode,
        qr_save_dir: sanitize_ini_value(&cfg.qr_save_dir, true),
        driver: normalize_driver(&cfg.driver),
        exe_path: sanitize_ini_value(&cfg.exe_path, true),
        proxy: sanitize_ini_value(&cfg.proxy, true),
        attach_existing_chrome: cfg.attach_existing_chrome,
        cdp_url: if cdp_clean.is_empty() {
            "http://127.0.0.1:9222".to_string()
        } else {
            cdp_clean
        },
        enable_auto_captcha: cfg.enable_auto_captcha,
        enable_hide_window: cfg.enable_hide_window,
        auto_hide_on_blur_seconds: cfg.auto_hide_on_blur_seconds.min(3600),
        full_resource_recheck: cfg.full_resource_recheck,
        shutdown_on_complete: cfg.shutdown_on_complete,
        enable_debug_log: cfg.enable_debug_log,
        notification_provider: normalize_notification_provider(&cfg.notification_provider),
        notification_url: sanitize_ini_value(&cfg.notification_url, true),
        notification_tg_chat_id: sanitize_ini_value(&cfg.notification_tg_chat_id, true),
        notify_on_verify: cfg.notify_on_verify,
        notify_on_finish: cfg.notify_on_finish,
        notify_on_error: cfg.notify_on_error,
        limit_max_time,
        limit_speed,
        sound_off: cfg.sound_off,
        review_mode: cfg.review_mode,
        quiz_only_mode: cfg.quiz_only_mode,
        enable_exam_api: cfg.enable_exam_api,
        enable_review_exam_api: cfg.enable_review_exam_api,
        enable_zhidao_quiz: cfg.enable_zhidao_quiz,
        enable_mastery: cfg.enable_mastery,
        skip_ai_free_exam: cfg.skip_ai_free_exam,
        mastery_target,
        enable_ppt_reference: cfg.enable_ppt_reference,
        enable_popup_intercept: cfg.enable_popup_intercept,
        enable_homework_api: cfg.enable_homework_api,
        homework_threshold,
        homework_max_redo: cfg.homework_max_redo.max(0),
        enable_formal_exam_api: cfg.enable_formal_exam_api,
        force_redo_answered: cfg.force_redo_answered,
        log_max_size_mb: cfg.log_max_size_mb.max(1),
        log_retention_days: cfg.log_retention_days.max(0),
        log_max_files: cfg.log_max_files.max(1),
        log_compress_after_days: cfg.log_compress_after_days.max(0),
        llm: llm_norm,
        courses: cleaned_courses,
        mirrors: if cfg.mirrors.is_empty() {
            defaults.mirrors
        } else {
            cfg.mirrors.clone()
        },
    }
}

pub fn save_config_to_dir(base_dir: &Path, cfg: &AutovisorConfig) -> Result<AutovisorConfig, String> {
    let cleaned_courses = clean_courses(&cfg.courses);
    let llm_norm = cfg.llm.normalized();
    let normalized = build_normalized_config(cfg, cleaned_courses, llm_norm);

    let config_path = base_dir.join("config.ini");
    let ini_text = render_ini_str(&normalized);
    write_file_atomic(&config_path, ini_text.as_bytes(), "config.ini")?;

    let data_dir = base_dir.join("data");
    let _ = fs::create_dir_all(&data_dir);

    let meta_path = data_dir.join("gui_courses.json");
    let meta_json = serde_json::to_string_pretty(&normalized.courses)
        .map_err(|e| format!("序列化课程列表失败: {e}"))?;
    write_file_atomic(&meta_path, meta_json.as_bytes(), "gui_courses.json")?;

    if !cfg.mirrors.is_empty() {
        let mirrors_path = data_dir.join("mirrors.json");
        let mirrors_json = serde_json::to_string_pretty(&normalized.mirrors)
            .map_err(|e| format!("序列化镜像源失败: {e}"))?;
        write_file_atomic(&mirrors_path, mirrors_json.as_bytes(), "mirrors.json")?;
    }

    let llm_path = data_dir.join("llm.json");
    let llm_disk = normalized.llm.to_disk_value();
    let llm_json = serde_json::to_string_pretty(&llm_disk)
        .map_err(|e| format!("序列化大模型配置失败: {e}"))?;
    let llm_text = format!("{llm_json}\n");
    write_file_atomic(&llm_path, llm_text.as_bytes(), "llm.json")?;

    Ok(normalized)
}
