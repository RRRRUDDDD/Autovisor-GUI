pub mod logs;
pub mod paths;
pub mod prefs;

pub use logs::{list_log_files, read_log_tail_scoped, LogFileItem};
pub use paths::{current_platform, inspect_cookies, resolve_app_paths, AppPaths, BackendLaunchSpec};
pub use prefs::{
    load_close_action, load_prefs, resolve_close_action, save_close_action, update_prefs,
    SavedLoginInfo, SessionProfile,
};

use crate::backend::BackendStatusSnapshot;
use crate::browser_detect::{
    detect_installed_browsers, refresh_installed_browsers, DetectedBrowser,
};
use crate::credentials;
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct RuntimeInfo {
    pub backend_phase: String, // starting | ready | stopping | stopped | failed
    pub backend_error: String,
    pub platform: String,      // windows | macos | linux
    pub base_dir: String,
    pub config_path: String,
    pub logs_dir: String,
    pub cookie_exists: bool,
    pub cookie_count: usize,
    pub cookie_modified_at: Option<u64>,
    pub version: String,
    pub backend_version: String,
    pub close_behavior: String,
    pub detected_browsers: Vec<DetectedBrowser>,
    pub session: Option<SessionProfile>,
    pub saved_login: Option<SavedLoginInfo>,
}

pub fn get_runtime_info(backend_status: &BackendStatusSnapshot) -> RuntimeInfo {
    get_runtime_info_with_refresh(backend_status, false)
}

pub fn get_runtime_info_with_refresh(
    backend_status: &BackendStatusSnapshot,
    refresh_browsers: bool,
) -> RuntimeInfo {
    let prefs = load_prefs();
    let detected_browsers = if refresh_browsers {
        refresh_installed_browsers()
    } else {
        detect_installed_browsers()
    };
    let close_behavior = resolve_close_action(&prefs).as_str().to_string();

    let base_dir = resolve_app_paths().data_dir.as_path();
    let config_path = base_dir.join("config.ini");
    let logs_dir = base_dir.join("logs");
    let (cookie_exists, cookie_count, cookie_modified_at) = inspect_cookies(base_dir);
    let session = prefs.session.clone().map(|mut s| {
        if !cookie_exists {
            s.logged_in = false;
        }
        s
    });

    let saved_login = prefs.saved_login.map(|mut saved| {
        saved.phone_password.clear();
        saved.student_password.clear();
        let (has_phone, has_student) =
            credentials::has_saved_secrets(base_dir, saved.remember_phone, saved.remember_student);
        saved.has_saved_phone_password = has_phone;
        saved.has_saved_student_password = has_student;
        saved
    });

    RuntimeInfo {
        backend_phase: backend_status.phase.clone(),
        backend_error: backend_status.error.clone(),
        platform: current_platform().to_string(),
        base_dir: base_dir.to_string_lossy().to_string(),
        config_path: config_path.to_string_lossy().to_string(),
        logs_dir: logs_dir.to_string_lossy().to_string(),
        cookie_exists,
        cookie_count,
        cookie_modified_at,
        version: backend_status.version.clone(),
        backend_version: backend_status.backend_version.clone(),
        close_behavior,
        detected_browsers,
        session,
        saved_login,
    }
}

#[cfg(test)]
mod tests {
    use super::logs::read_log_tail;
    use super::paths::{
        appdata_dir, backend_binary_name, ensure_data_dir_initialized, find_frozen_backend,
        resolve_frozen_data_dir,
    };
    use super::prefs::{
        legacy_prefs_path_for, load_prefs_from_path, load_prefs_from_path_strict,
        load_prefs_with_legacy, migrate_legacy_saved_passwords, prefs_path_in_data_dir,
        save_prefs_to_path, update_prefs_at, GuiPrefs,
    };
    use super::*;
    use crate::credentials::{PHONE_PASSWORD_KEY, STUDENT_PASSWORD_KEY};
    use crate::window_close::CloseAction;
    use std::fs;
    use std::path::PathBuf;
    use std::time::{SystemTime, UNIX_EPOCH};

    fn make_temp_dir(tag: &str) -> PathBuf {
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_nanos())
            .unwrap_or(0);
        let dir = std::env::temp_dir().join(format!(
            "autovisor-runtime-test-{}-{}-{nanos}",
            tag,
            std::process::id()
        ));
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn finds_frozen_backend_in_runtime_and_resources_runtime() {
        let root = make_temp_dir("find");
        let bin = backend_binary_name();
        let res_runtime = root.join("resources").join("runtime");
        fs::create_dir_all(res_runtime.join("resources")).unwrap();
        let backend_exe = res_runtime.join(bin);
        fs::write(&backend_exe, b"stub").unwrap();

        let (found_exe, found_res) =
            find_frozen_backend(&root).expect("should find resources/runtime");
        assert_eq!(found_exe, backend_exe);
        assert_eq!(found_res, res_runtime.join("resources"));

        let direct_runtime = root.join("runtime");
        fs::create_dir_all(&direct_runtime).unwrap();
        let direct_exe = direct_runtime.join(bin);
        fs::write(&direct_exe, b"stub").unwrap();
        let (found_direct, _) = find_frozen_backend(&root).expect("should prefer runtime/");
        assert_eq!(found_direct, direct_exe);

        // Linux .deb layout: /usr/bin -> /usr/lib/Autovisor GUI/runtime/<bin>
        let usr_bin = root.join("usr").join("bin");
        let usr_lib_rt = root
            .join("usr")
            .join("lib")
            .join("Autovisor GUI")
            .join("runtime");
        fs::create_dir_all(&usr_bin).unwrap();
        fs::create_dir_all(usr_lib_rt.join("resources")).unwrap();
        let deb_exe = usr_lib_rt.join(bin);
        fs::write(&deb_exe, b"stub").unwrap();
        let (found_deb, found_deb_res) =
            find_frozen_backend(&usr_bin).expect("should find Linux .deb runtime");
        assert_eq!(found_deb, deb_exe);
        assert_eq!(found_deb_res, usr_lib_rt.join("resources"));

        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn uses_portable_userdata_only_when_marker_exists() {
        let root = make_temp_dir("portable");
        let (default_dir, default_portable) = resolve_frozen_data_dir(&root);
        assert_eq!(default_dir, appdata_dir().join("userdata"));
        assert!(!default_portable);

        fs::write(root.join(".portable"), b"").unwrap();
        let (portable_dir, is_portable) = resolve_frozen_data_dir(&root);
        assert_eq!(portable_dir, root.join("userdata"));
        assert!(is_portable);

        // Even if .portable is removed mid-run, cached AppPaths keeps portable isolation.
        let cached_paths = AppPaths {
            data_dir: portable_dir.clone(),
            resources_dir: root.clone(),
            backend_launch: None,
            is_portable,
        };
        let _ = fs::remove_file(root.join(".portable"));
        assert_eq!(legacy_prefs_path_for(&cached_paths, &appdata_dir()), None);

        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn legacy_prefs_path_only_applies_to_installed_appdata_userdata() {
        let root = make_temp_dir("legacy_scope");
        let appdata = root.join("appdata");

        let installed = AppPaths {
            data_dir: appdata.join("userdata"),
            resources_dir: root.join("res"),
            backend_launch: None,
            is_portable: false,
        };
        assert_eq!(
            legacy_prefs_path_for(&installed, &appdata),
            Some(appdata.join("gui_prefs.json"))
        );

        let portable = AppPaths {
            data_dir: root.join("portable_app").join("userdata"),
            resources_dir: root.join("portable_app"),
            backend_launch: None,
            is_portable: true,
        };
        assert_eq!(legacy_prefs_path_for(&portable, &appdata), None);

        // Dev mode (repo_root != appdata/userdata) must not pull installed AppData prefs either.
        let dev_repo = AppPaths {
            data_dir: root.join("repo"),
            resources_dir: root.join("repo").join("resources"),
            backend_launch: None,
            is_portable: false,
        };
        assert_eq!(legacy_prefs_path_for(&dev_repo, &appdata), None);

        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn initializes_mirrors_json_from_resources_or_default() {
        let root = make_temp_dir("mirrors");
        let res = root.join("res");
        let data1 = root.join("data1");
        fs::create_dir_all(&res).unwrap();
        fs::write(res.join("mirrors.json"), r#"{"Custom": "https://example.com"}"#).unwrap();

        ensure_data_dir_initialized(&data1, Some(&res));
        let copied = fs::read_to_string(data1.join("data").join("mirrors.json")).unwrap();
        assert!(copied.contains("https://example.com"));

        let data2 = root.join("data2");
        ensure_data_dir_initialized(&data2, None);
        let fallback = fs::read_to_string(data2.join("data").join("mirrors.json")).unwrap();
        assert!(fallback.contains("Huawei"));

        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn close_behavior_prefs_default_to_ask_and_round_trip() {
        let root = make_temp_dir("prefs");
        let path = prefs_path_in_data_dir(&root);

        assert_eq!(
            resolve_close_action(&load_prefs_from_path(&path)),
            CloseAction::Ask
        );

        for action in [
            CloseAction::Minimize,
            CloseAction::Tray,
            CloseAction::Exit,
            CloseAction::Ask,
        ] {
            let prefs = GuiPrefs {
                close_behavior: Some(action.as_str().to_string()),
                session: None,
                saved_login: None,
            };
            save_prefs_to_path(&path, &prefs).unwrap();
            let loaded = load_prefs_from_path(&path);
            assert_eq!(resolve_close_action(&loaded), action);
        }

        fs::write(&path, r#"{"closeBehavior":"invalid-mode"}"#).unwrap();
        assert_eq!(
            resolve_close_action(&load_prefs_from_path(&path)),
            CloseAction::Ask
        );

        // Legacy migration test: migrates from legacy appdata path when new path doesn't exist
        let _ = fs::remove_file(&path);
        let legacy_path = root.join("legacy_gui_prefs.json");
        let legacy_prefs = GuiPrefs {
            close_behavior: Some(CloseAction::Tray.as_str().to_string()),
            session: None,
            saved_login: Some(SavedLoginInfo {
                login_mode: "student".to_string(),
                remember_student: true,
                school_id: "1001".to_string(),
                school_name: "清华大学".to_string(),
                student_id: "20240001".to_string(),
                has_saved_student_password: true,
                ..Default::default()
            }),
        };
        save_prefs_to_path(&legacy_path, &legacy_prefs).unwrap();

        // Portable mode (legacy = None) does NOT migrate from legacy path
        let portable_loaded = load_prefs_with_legacy(&path, None);
        assert_eq!(resolve_close_action(&portable_loaded), CloseAction::Ask);
        assert!(!path.is_file());

        // Non-portable mode (legacy = Some) migrates and writes new path
        let migrated = load_prefs_with_legacy(&path, Some(&legacy_path));
        assert_eq!(resolve_close_action(&migrated), CloseAction::Tray);
        assert_eq!(migrated.saved_login, legacy_prefs.saved_login);
        assert!(path.is_file());

        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn read_log_tail_scoped_rejects_paths_outside_logs_dir() {
        let root = make_temp_dir("scoped_log");
        let logs_dir = root.join("logs");
        fs::create_dir_all(&logs_dir).unwrap();
        let valid_log = logs_dir.join("Log1.txt");
        fs::write(&valid_log, "hello log line").unwrap();
        let outside_file = root.join("config.ini");
        fs::write(&outside_file, "[user-account]\npassword = secret\n").unwrap();

        let content = read_log_tail_scoped(&root, &valid_log, 1024).unwrap();
        assert_eq!(content, "hello log line");

        let traversal = logs_dir.join("..").join("config.ini");
        assert!(read_log_tail_scoped(&root, &traversal, 1024).is_err());
        assert!(read_log_tail_scoped(&root, &outside_file, 1024).is_err());
        assert!(read_log_tail_scoped(&root, &logs_dir, 1024).is_err());

        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn update_prefs_backs_up_corrupt_json_and_refuses_silent_overwrite() {
        let root = make_temp_dir("corrupt_prefs");
        let path = root.join("gui_prefs.json");
        let corrupt = "{not valid json";
        fs::write(&path, corrupt).unwrap();

        let err = update_prefs_at(&path, None, |p| {
            p.close_behavior = Some("tray".to_string());
        });
        assert!(err.is_err());
        assert_eq!(fs::read_to_string(&path).unwrap(), corrupt);
        let backups: Vec<_> = fs::read_dir(&root)
            .unwrap()
            .filter_map(Result::ok)
            .filter(|e| e.file_name().to_string_lossy().contains(".corrupt."))
            .collect();
        assert_eq!(backups.len(), 1);

        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn read_log_tail_skips_split_utf8_continuation_bytes() {
        let root = make_temp_dir("utf8_tail");
        let log_path = root.join("utf8.log");
        // Each Chinese char is 3 bytes in UTF-8: "甲乙丙丁戊" = 15 bytes
        fs::write(&log_path, "甲乙丙丁戊").unwrap();
        // Read last 7 bytes: lands in the middle of "丙" (2 trailing bytes) + "丁戊" (6 bytes)
        let tail = read_log_tail(&log_path, 7).unwrap();
        assert!(!tail.contains('\u{FFFD}'));
        assert!(tail.ends_with("丁戊"));
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn saved_login_never_serializes_plaintext_passwords_and_migrates_legacy_prefs() {
        let root = make_temp_dir("legacy_pw_migration");
        let prefs_path = root.join("data").join("gui_prefs.json");
        fs::create_dir_all(prefs_path.parent().unwrap()).unwrap();

        // 模拟旧版 gui_prefs.json 中含明文手机号与学号密码
        let legacy_json = r#"{
            "closeBehavior": "ask",
            "savedLogin": {
                "loginMode": "phone",
                "rememberPhone": true,
                "phoneUsername": "13800138000",
                "phonePassword": "legacy-phone-secret",
                "rememberStudent": true,
                "schoolId": "1001",
                "schoolName": "清华大学",
                "studentId": "20240001",
                "studentPassword": "legacy-student-secret"
            }
        }"#;
        fs::write(&prefs_path, legacy_json).unwrap();

        let mut loaded = load_prefs_from_path_strict(&prefs_path).unwrap();
        migrate_legacy_saved_passwords(&root, &prefs_path, &mut loaded);

        // 1. 内存与序列化 JSON 中不再包含明文密码
        let serialized = serde_json::to_string(&loaded).unwrap();
        assert!(!serialized.contains("legacy-phone-secret"));
        assert!(!serialized.contains("legacy-student-secret"));
        assert!(!serialized.contains("phonePassword"));
        assert!(!serialized.contains("studentPassword"));
        assert!(serialized.contains("\"hasSavedPhonePassword\":true"));
        assert!(serialized.contains("\"hasSavedStudentPassword\":true"));

        // 2. 磁盘上的 gui_prefs.json 已被重写脱敏
        let disk_prefs = fs::read_to_string(&prefs_path).unwrap();
        assert!(!disk_prefs.contains("legacy-phone-secret"));
        assert!(!disk_prefs.contains("legacy-student-secret"));

        // 3. 密码已安全迁移到加密凭据存储并可解密还原
        assert_eq!(
            credentials::load_secret(&root, PHONE_PASSWORD_KEY)
                .unwrap()
                .as_deref(),
            Some("legacy-phone-secret")
        );
        assert_eq!(
            credentials::load_secret(&root, STUDENT_PASSWORD_KEY)
                .unwrap()
                .as_deref(),
            Some("legacy-student-secret")
        );

        let _ = credentials::delete_secret(&root, PHONE_PASSWORD_KEY);
        let _ = credentials::delete_secret(&root, STUDENT_PASSWORD_KEY);
        let _ = fs::remove_dir_all(&root);
    }
}
