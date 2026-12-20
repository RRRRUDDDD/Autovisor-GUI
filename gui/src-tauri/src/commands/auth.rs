use crate::config::{load_config_from_dir, load_proxy_from_dir, save_config_to_dir};
use crate::credentials::{self, PHONE_PASSWORD_KEY, STUDENT_PASSWORD_KEY};
use crate::error::AppError;
use crate::runtime::{self, update_prefs, RuntimeInfo};
use crate::zhs::{
    execute_zhs_login, search_schools_async, LoginRequest, SchoolItem, SessionResult,
};
use crate::{data_dir, AppState};
use std::fs;
use std::sync::Arc;
use tauri::{AppHandle, State};

#[tauri::command]
pub async fn search_schools(
    query: String,
    proxy: Option<String>,
) -> Result<Vec<SchoolItem>, AppError> {
    let effective_proxy = match proxy.map(|p| p.trim().to_string()).filter(|p| !p.is_empty()) {
        Some(p) => p,
        None => {
            let base_dir = data_dir();
            tauri::async_runtime::spawn_blocking(move || load_proxy_from_dir(&base_dir))
                .await
                .unwrap_or_default()
        }
    };
    search_schools_async(&query, &effective_proxy).await
}

#[tauri::command]
pub async fn zhs_login(
    app: AppHandle,
    state: State<'_, AppState>,
    request: LoginRequest,
) -> Result<SessionResult, AppError> {
    let base_dir = data_dir();
    let manager = Arc::clone(&state.zhs_session);
    let backend = Arc::clone(&state.backend);
    tauri::async_runtime::spawn_blocking(move || {
        execute_zhs_login(&app, &manager, &backend, &base_dir, request)
    })
    .await
    .map_err(|e| AppError::Auth(format!("登录任务执行异常: {e}")))?
    .map_err(AppError::Auth)
}

#[tauri::command]
pub async fn cancel_zhs_login(state: State<'_, AppState>) -> Result<(), AppError> {
    let manager = Arc::clone(&state.zhs_session);
    tauri::async_runtime::spawn_blocking(move || manager.cancel())
        .await
        .map_err(|e| AppError::internal(format!("取消登录任务异常: {e}")))?;
    Ok(())
}

#[tauri::command]
pub async fn refresh_courses(
    app: AppHandle,
    state: State<'_, AppState>,
) -> Result<SessionResult, AppError> {
    let base_dir = data_dir();
    let manager = Arc::clone(&state.zhs_session);
    let backend = Arc::clone(&state.backend);
    let req = LoginRequest {
        mode: "cookie".to_string(),
        username: String::new(),
        school_id: String::new(),
        school_name: String::new(),
        student_id: String::new(),
        password: String::new(),
        browser_exe: String::new(),
        proxy: String::new(),
        remember_credentials: false,
        use_saved_password: false,
    };
    tauri::async_runtime::spawn_blocking(move || {
        execute_zhs_login(&app, &manager, &backend, &base_dir, req)
    })
    .await
    .map_err(|e| AppError::Auth(format!("刷新课程任务异常: {e}")))?
    .map_err(AppError::Auth)
}

#[tauri::command]
pub async fn logout_zhs(state: State<'_, AppState>) -> Result<RuntimeInfo, AppError> {
    let manager = Arc::clone(&state.zhs_session);
    let backend_status = state.backend.status();
    let base_dir = data_dir();
    tauri::async_runtime::spawn_blocking(move || -> Result<RuntimeInfo, AppError> {
        manager.cancel();
        let cookie_file = base_dir.join("data").join("cookies.json");
        if cookie_file.is_file() {
            let _ = fs::remove_file(&cookie_file);
        }
        update_prefs(|prefs| {
            prefs.session = None;
        })
        .map_err(AppError::Config)?;
        Ok(runtime::get_runtime_info(&backend_status))
    })
    .await
    .map_err(|e| AppError::internal(format!("退出登录异常: {e}")))?
}

#[tauri::command]
pub async fn clear_saved_login(
    state: State<'_, AppState>,
    mode: Option<String>,
) -> Result<RuntimeInfo, AppError> {
    let base_dir = data_dir();
    let backend_status = state.backend.status();
    tauri::async_runtime::spawn_blocking(move || -> Result<RuntimeInfo, AppError> {
        let trimmed_mode = mode.as_deref().map(str::trim);
        match trimmed_mode {
            Some("phone") => {
                credentials::delete_secret(&base_dir, PHONE_PASSWORD_KEY)
                    .map_err(AppError::Config)?;
            }
            Some("student") => {
                credentials::delete_secret(&base_dir, STUDENT_PASSWORD_KEY)
                    .map_err(AppError::Config)?;
            }
            _ => {
                credentials::delete_secret(&base_dir, PHONE_PASSWORD_KEY)
                    .map_err(AppError::Config)?;
                credentials::delete_secret(&base_dir, STUDENT_PASSWORD_KEY)
                    .map_err(AppError::Config)?;
            }
        }
        update_prefs(|prefs| match trimmed_mode {
            Some("phone") => {
                if let Some(ref mut saved) = prefs.saved_login {
                    saved.remember_phone = false;
                    saved.phone_username.clear();
                    saved.phone_password.clear();
                    saved.has_saved_phone_password = false;
                }
            }
            Some("student") => {
                if let Some(ref mut saved) = prefs.saved_login {
                    saved.remember_student = false;
                    saved.school_id.clear();
                    saved.school_name.clear();
                    saved.student_id.clear();
                    saved.student_password.clear();
                    saved.has_saved_student_password = false;
                }
            }
            _ => {
                prefs.saved_login = None;
            }
        })
        .map_err(AppError::Config)?;
        if base_dir.join("config.ini").is_file() {
            if let Ok(mut cfg) = load_config_from_dir(&base_dir) {
                let mut changed = false;
                match trimmed_mode {
                    Some("phone") => {
                        if !cfg.username.is_empty() {
                            cfg.username.clear();
                            changed = true;
                        }
                        if cfg.login_mode != "student" && !cfg.password.is_empty() {
                            cfg.password.clear();
                            changed = true;
                        }
                    }
                    Some("student") => {
                        if !cfg.school_id.is_empty()
                            || !cfg.school_name.is_empty()
                            || !cfg.student_id.is_empty()
                        {
                            cfg.school_id.clear();
                            cfg.school_name.clear();
                            cfg.student_id.clear();
                            changed = true;
                        }
                        if cfg.login_mode == "student" && !cfg.password.is_empty() {
                            cfg.password.clear();
                            changed = true;
                        }
                    }
                    _ => {
                        if !cfg.username.is_empty()
                            || !cfg.school_id.is_empty()
                            || !cfg.school_name.is_empty()
                            || !cfg.student_id.is_empty()
                            || !cfg.password.is_empty()
                        {
                            cfg.username.clear();
                            cfg.school_id.clear();
                            cfg.school_name.clear();
                            cfg.student_id.clear();
                            cfg.password.clear();
                            changed = true;
                        }
                    }
                }
                if changed {
                    let _ = save_config_to_dir(&base_dir, &cfg);
                }
            }
        }
        Ok(runtime::get_runtime_info(&backend_status))
    })
    .await
    .map_err(|e| AppError::internal(format!("清除记住的凭据异常: {e}")))?
}

#[tauri::command]
pub async fn clear_cookies(state: State<'_, AppState>) -> Result<RuntimeInfo, AppError> {
    let base_dir = data_dir();
    let backend_status = state.backend.status();
    tauri::async_runtime::spawn_blocking(move || -> Result<RuntimeInfo, AppError> {
        let cookie_file = base_dir.join("data").join("cookies.json");
        if cookie_file.is_file() {
            fs::remove_file(&cookie_file)
                .map_err(|e| AppError::io(format!("清除 Cookie 失败: {e}")))?;
        }
        let _ = update_prefs(|prefs| {
            prefs.session = None;
        });
        Ok(runtime::get_runtime_info(&backend_status))
    })
    .await
    .map_err(|e| AppError::internal(format!("清除 Cookie 异常: {e}")))?
}

#[tauri::command]
pub async fn start_qr_login(
    app: AppHandle,
    state: State<'_, AppState>,
    proxy: String,
    save_dir: Option<String>,
) -> Result<serde_json::Value, AppError> {
    let payload = serde_json::json!({
        "proxy": proxy,
        "saveDir": save_dir.unwrap_or_default(),
    });
    state
        .backend
        .post_json_async(Some(&app), "/api/qr-login/start", &payload, 20)
        .await
}

#[tauri::command]
pub async fn poll_qr_login(
    app: AppHandle,
    state: State<'_, AppState>,
    session_id: String,
) -> Result<serde_json::Value, AppError> {
    let payload = serde_json::json!({ "sessionId": session_id });
    state
        .backend
        .post_json_async(Some(&app), "/api/qr-login/poll", &payload, 20)
        .await
}

#[tauri::command]
pub async fn save_qr_image(
    app: AppHandle,
    state: State<'_, AppState>,
    session_id: String,
    save_dir: String,
) -> Result<serde_json::Value, AppError> {
    let payload = serde_json::json!({
        "sessionId": session_id,
        "saveDir": save_dir,
    });
    state
        .backend
        .post_json_async(Some(&app), "/api/qr-login/save", &payload, 15)
        .await
}

#[tauri::command]
pub async fn cancel_qr_login(
    app: AppHandle,
    state: State<'_, AppState>,
    session_id: String,
) -> Result<(), AppError> {
    let payload = serde_json::json!({ "sessionId": session_id });
    let _ = state
        .backend
        .post_json_async(Some(&app), "/api/qr-login/cancel", &payload, 10)
        .await;
    Ok(())
}
