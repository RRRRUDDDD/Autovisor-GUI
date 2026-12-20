use crate::error::AppError;
use crate::runtime::{self, read_log_tail_scoped, LogFileItem, RuntimeInfo};
use crate::{data_dir, AppState};
use std::path::PathBuf;
use std::sync::Arc;
use tauri::{AppHandle, State};

#[tauri::command]
pub async fn get_runtime_info(
    state: State<'_, AppState>,
    refresh_browsers: Option<bool>,
) -> Result<RuntimeInfo, AppError> {
    let status = state.backend.status();
    let refresh = refresh_browsers.unwrap_or(false);
    tauri::async_runtime::spawn_blocking(move || {
        runtime::get_runtime_info_with_refresh(&status, refresh)
    })
    .await
    .map_err(|e| AppError::internal(format!("获取运行信息异常: {e}")))
}

#[tauri::command]
pub async fn restart_backend(
    app: AppHandle,
    state: State<'_, AppState>,
) -> Result<RuntimeInfo, AppError> {
    let backend = Arc::clone(&state.backend);
    let app_clone = app.clone();
    tauri::async_runtime::spawn_blocking(move || -> Result<RuntimeInfo, AppError> {
        backend.restart(app_clone).map_err(AppError::backend)?;
        Ok(runtime::get_runtime_info(&backend.status()))
    })
    .await
    .map_err(|e| AppError::backend(format!("重启内置引擎异常: {e}")))?
}

#[tauri::command]
pub async fn check_for_update(
    app: AppHandle,
    state: State<'_, AppState>,
    proxy: String,
) -> Result<serde_json::Value, AppError> {
    let payload = serde_json::json!({
        "proxy": proxy,
        "currentVersion": env!("CARGO_PKG_VERSION"),
    });
    state
        .backend
        .post_json_async(Some(&app), "/api/update/check", &payload, 15)
        .await
}

#[tauri::command]
pub async fn list_log_files() -> Vec<LogFileItem> {
    let base_dir = data_dir();
    tauri::async_runtime::spawn_blocking(move || runtime::list_log_files(base_dir.as_path()))
        .await
        .unwrap_or_default()
}

#[tauri::command]
pub async fn read_log_file(path: String) -> Result<String, AppError> {
    let base_dir = data_dir();
    tauri::async_runtime::spawn_blocking(move || {
        read_log_tail_scoped(
            base_dir.as_path(),
            PathBuf::from(path.trim()).as_path(),
            128 * 1024,
        )
    })
    .await
    .map_err(|e| AppError::internal(format!("读取日志文件异常: {e}")))?
}
