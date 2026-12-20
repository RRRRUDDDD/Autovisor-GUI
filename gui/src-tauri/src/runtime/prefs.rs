use super::paths::{appdata_dir, resolve_app_paths, AppPaths};
use crate::config::write_file_atomic;
use crate::credentials::{self, PHONE_PASSWORD_KEY, STUDENT_PASSWORD_KEY};
use crate::error::AppError;
use crate::window_close::CloseAction;
use serde::{Deserialize, Serialize};
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::{Mutex, OnceLock};
use std::time::{SystemTime, UNIX_EPOCH};

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct SessionProfile {
    pub logged_in: bool,
    pub display_name: String,
    pub account: String,
    pub login_mode: String, // "phone" | "student" | "qrcode" | "cookie"
    pub school_name: String,
    pub school_id: String,
    pub last_synced_at: Option<u64>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct SavedLoginInfo {
    #[serde(default)]
    pub login_mode: String, // "phone" | "student" | "qrcode"
    #[serde(default)]
    pub remember_phone: bool,
    #[serde(default)]
    pub phone_username: String,
    /// 旧版明文字段：仅用于一次性读取迁移，绝不再序列化回磁盘或下发给 WebView。
    #[serde(default, skip_serializing)]
    pub phone_password: String,
    #[serde(default)]
    pub has_saved_phone_password: bool,
    #[serde(default)]
    pub remember_student: bool,
    #[serde(default)]
    pub school_id: String,
    #[serde(default)]
    pub school_name: String,
    #[serde(default)]
    pub student_id: String,
    /// 旧版明文字段：仅用于一次性读取迁移，绝不再序列化回磁盘或下发给 WebView。
    #[serde(default, skip_serializing)]
    pub student_password: String,
    #[serde(default)]
    pub has_saved_student_password: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct GuiPrefs {
    pub close_behavior: Option<String>,
    #[serde(default)]
    pub session: Option<SessionProfile>,
    #[serde(default)]
    pub saved_login: Option<SavedLoginInfo>,
}

fn prefs_lock() -> &'static Mutex<()> {
    static LOCK: OnceLock<Mutex<()>> = OnceLock::new();
    LOCK.get_or_init(|| Mutex::new(()))
}

pub fn prefs_path_in_data_dir(data_dir: &Path) -> PathBuf {
    data_dir.join("data").join("gui_prefs.json")
}

pub fn prefs_path() -> PathBuf {
    prefs_path_in_data_dir(&resolve_app_paths().data_dir)
}

pub(crate) fn legacy_prefs_path_for(paths: &AppPaths, appdata: &Path) -> Option<PathBuf> {
    if paths.is_portable || paths.data_dir != appdata.join("userdata") {
        return None;
    }
    Some(appdata.join("gui_prefs.json"))
}

fn backup_corrupt_prefs(path: &Path) -> Option<PathBuf> {
    let ts = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);
    let file_name = path
        .file_name()
        .and_then(|n| n.to_str())
        .unwrap_or("gui_prefs.json");
    let backup_path = path.with_file_name(format!("{file_name}.corrupt.{ts}"));
    if fs::copy(path, &backup_path).is_ok() {
        Some(backup_path)
    } else {
        None
    }
}

pub fn load_prefs_from_path_strict(path: &Path) -> Result<GuiPrefs, String> {
    match fs::read_to_string(path) {
        Ok(raw) => serde_json::from_str::<GuiPrefs>(raw.trim_start_matches('\u{feff}')).map_err(
            |e| {
                let backup_note = backup_corrupt_prefs(path)
                    .map(|p| format!("（已备份至 {}）", p.display()))
                    .unwrap_or_default();
                format!("偏好配置文件已损坏{backup_note}: {e}")
            },
        ),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(GuiPrefs::default()),
        Err(e) => Err(format!("读取偏好配置失败: {e}")),
    }
}

#[allow(dead_code)]
pub fn load_prefs_from_path(path: &Path) -> GuiPrefs {
    load_prefs_from_path_strict(path).unwrap_or_default()
}

pub fn save_prefs_to_path(path: &Path, prefs: &GuiPrefs) -> Result<(), String> {
    let text = serde_json::to_string_pretty(prefs).map_err(|e| format!("序列化偏好失败: {e}"))?;
    write_file_atomic(path, text.as_bytes(), "gui_prefs.json")
}

pub fn load_prefs_with_legacy_strict(
    path: &Path,
    legacy_path: Option<&Path>,
) -> Result<GuiPrefs, String> {
    match fs::metadata(path) {
        Ok(_) => return load_prefs_from_path_strict(path),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
        Err(e) => return Err(format!("访问偏好配置失败: {e}")),
    }
    if let Some(legacy) = legacy_path {
        if legacy != path && legacy.is_file() {
            let migrated = load_prefs_from_path_strict(legacy)?;
            let _ = save_prefs_to_path(path, &migrated);
            return Ok(migrated);
        }
    }
    Ok(GuiPrefs::default())
}

pub fn load_prefs_with_legacy(path: &Path, legacy_path: Option<&Path>) -> GuiPrefs {
    load_prefs_with_legacy_strict(path, legacy_path).unwrap_or_default()
}

pub fn update_prefs_at<F>(
    path: &Path,
    legacy_path: Option<&Path>,
    mutator: F,
) -> Result<GuiPrefs, String>
where
    F: FnOnce(&mut GuiPrefs),
{
    let _guard = prefs_lock().lock().unwrap_or_else(|e| e.into_inner());
    let mut prefs = load_prefs_with_legacy_strict(path, legacy_path)?;
    mutator(&mut prefs);
    save_prefs_to_path(path, &prefs)?;
    Ok(prefs)
}

pub fn update_prefs<F>(mutator: F) -> Result<GuiPrefs, String>
where
    F: FnOnce(&mut GuiPrefs),
{
    let paths = resolve_app_paths();
    let path = prefs_path_in_data_dir(&paths.data_dir);
    let legacy = legacy_prefs_path_for(paths, &appdata_dir());
    update_prefs_at(&path, legacy.as_deref(), mutator)
}

/// 将旧版 `gui_prefs.json` 中的明文密码一次性迁移到加密凭据存储，并回写脱敏后的 `gui_prefs.json`。
pub fn migrate_legacy_saved_passwords(base_dir: &Path, prefs_path: &Path, prefs: &mut GuiPrefs) {
    let Some(saved) = prefs.saved_login.as_mut() else {
        return;
    };
    let mut migrated = false;
    if !saved.phone_password.is_empty() {
        let plain = std::mem::take(&mut saved.phone_password);
        if credentials::store_secret(base_dir, PHONE_PASSWORD_KEY, &plain).is_ok() {
            saved.has_saved_phone_password = true;
            migrated = true;
        }
    }
    if !saved.student_password.is_empty() {
        let plain = std::mem::take(&mut saved.student_password);
        if credentials::store_secret(base_dir, STUDENT_PASSWORD_KEY, &plain).is_ok() {
            saved.has_saved_student_password = true;
            migrated = true;
        }
    }
    if migrated {
        let _ = save_prefs_to_path(prefs_path, prefs);
    }
}

pub fn load_prefs() -> GuiPrefs {
    let _guard = prefs_lock().lock().unwrap_or_else(|e| e.into_inner());
    let paths = resolve_app_paths();
    let path = prefs_path_in_data_dir(&paths.data_dir);
    let legacy = legacy_prefs_path_for(paths, &appdata_dir());
    let mut prefs = load_prefs_with_legacy(&path, legacy.as_deref());
    migrate_legacy_saved_passwords(&paths.data_dir, &path, &mut prefs);
    prefs
}

#[allow(dead_code)]
pub fn save_prefs(prefs: &GuiPrefs) -> Result<(), String> {
    let _guard = prefs_lock().lock().unwrap_or_else(|e| e.into_inner());
    save_prefs_to_path(&prefs_path(), prefs)
}

pub fn resolve_close_action(prefs: &GuiPrefs) -> CloseAction {
    prefs
        .close_behavior
        .as_deref()
        .and_then(CloseAction::parse)
        .unwrap_or(CloseAction::Ask)
}

pub fn load_close_action() -> CloseAction {
    resolve_close_action(&load_prefs())
}

pub fn save_close_action(action: CloseAction) -> Result<(), AppError> {
    update_prefs(|prefs| {
        prefs.close_behavior = Some(action.as_str().to_string());
    })
    .map_err(AppError::Config)?;
    Ok(())
}
