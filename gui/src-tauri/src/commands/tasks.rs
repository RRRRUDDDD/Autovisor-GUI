use crate::backend::RunState;
use crate::config::has_enabled_course_in_dir;
use crate::error::AppError;
use crate::{data_dir, AppState};
use std::path::PathBuf;
use tauri::{AppHandle, State};

#[tauri::command]
pub fn get_run_state(state: State<'_, AppState>) -> RunState {
    state.backend.snapshot()
}

#[tauri::command]
pub async fn start_autovisor(
    app: AppHandle,
    state: State<'_, AppState>,
) -> Result<RunState, AppError> {
    let base_dir = data_dir();
    let has_enabled = tauri::async_runtime::spawn_blocking(move || {
        has_enabled_course_in_dir(&base_dir).map_err(AppError::Config)
    })
    .await
    .map_err(|e| AppError::internal(format!("校验课程配置异常: {e}")))??;
    if !has_enabled {
        return Err(AppError::validation("请至少勾选一门课程后再开始刷课"));
    }
    state.backend.start_task_async(app, "study", "").await
}

#[tauri::command]
pub async fn stop_autovisor(
    app: AppHandle,
    state: State<'_, AppState>,
) -> Result<RunState, AppError> {
    Ok(state.backend.stop_task_async(Some(&app)).await)
}

#[tauri::command]
pub async fn cancel_shutdown(
    app: AppHandle,
    state: State<'_, AppState>,
) -> Result<RunState, AppError> {
    state.backend.cancel_shutdown_async(Some(&app)).await
}

#[tauri::command]
pub async fn run_diagnostic(
    app: AppHandle,
    state: State<'_, AppState>,
    kind: String,
    target: String,
) -> Result<RunState, AppError> {
    let cleaned_target = match kind.as_str() {
        "check_browser" => String::new(),
        "check_course" => {
            let trimmed = target.trim();
            if !trimmed.starts_with("https://") {
                return Err(AppError::validation("请提供有效的 https:// 课程播放页链接"));
            }
            trimmed.to_string()
        }
        "import_cookies" => {
            let trimmed = target.trim().to_string();
            if trimmed.is_empty() {
                return Err(AppError::validation("所选 Cookie JSON 文件不存在"));
            }
            let check_path = trimmed.clone();
            let exists = tauri::async_runtime::spawn_blocking(move || {
                PathBuf::from(check_path).is_file()
            })
            .await
            .unwrap_or(false);
            if !exists {
                return Err(AppError::validation("所选 Cookie JSON 文件不存在"));
            }
            trimmed
        }
        _ => return Err(AppError::validation(format!("未知诊断类型: {kind}"))),
    };
    state
        .backend
        .start_task_async(app, &kind, &cleaned_target)
        .await
}

#[tauri::command]
pub async fn set_debug_log(
    app: AppHandle,
    state: State<'_, AppState>,
    enabled: bool,
) -> Result<bool, AppError> {
    let payload = serde_json::json!({ "enabled": enabled });
    let resp = state
        .backend
        .post_json_async(Some(&app), "/api/tasks/debug", &payload, 10)
        .await?;
    Ok(resp
        .get("enabled")
        .and_then(|v| v.as_bool())
        .unwrap_or(enabled))
}

fn default_course_mastery_payload() -> serde_json::Value {
    serde_json::json!({ "version": 1, "courses": {} })
}

pub(crate) fn read_course_mastery_file(path: &std::path::Path) -> serde_json::Value {
    if !path.is_file() {
        return default_course_mastery_payload();
    }
    let Ok(text) = std::fs::read_to_string(path) else {
        return default_course_mastery_payload();
    };
    // 兼容被外部编辑器写成 UTF-8 BOM 的文件(例如用 PowerShell 改过)
    let cleaned = text.trim_start_matches('\u{feff}').trim();
    if cleaned.is_empty() {
        return default_course_mastery_payload();
    }
    match serde_json::from_str::<serde_json::Value>(cleaned) {
        Ok(serde_json::Value::Object(mut map)) => {
            if !matches!(map.get("courses"), Some(serde_json::Value::Object(_))) {
                map.insert("courses".to_string(), serde_json::json!({}));
            }
            if !map.contains_key("version") {
                map.insert("version".to_string(), serde_json::json!(1));
            }
            serde_json::Value::Object(map)
        }
        _ => default_course_mastery_payload(),
    }
}

/// 读取本地记录的每门课掌握度结果(GUI 课程卡片用于区分"资源完成"和"真正完成")
#[tauri::command]
pub async fn get_course_mastery() -> Result<serde_json::Value, AppError> {
    let path = data_dir().join("data").join("course_mastery.json");
    tauri::async_runtime::spawn_blocking(move || read_course_mastery_file(&path))
        .await
        .map_err(|e| AppError::internal(format!("读取课程掌握度失败: {e}")))
}

#[cfg(test)]
mod tests {
    use super::read_course_mastery_file;
    use std::fs;
    use std::time::{SystemTime, UNIX_EPOCH};

    fn make_temp_dir(name: &str) -> std::path::PathBuf {
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let dir = std::env::temp_dir().join(format!("autovisor_mastery_{name}_{nanos}"));
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn get_course_mastery_returns_default_when_missing_or_invalid() {
        let dir = make_temp_dir("missing_invalid");
        let missing = dir.join("does_not_exist.json");
        assert_eq!(
            read_course_mastery_file(&missing),
            serde_json::json!({ "version": 1, "courses": {} })
        );

        let corrupt = dir.join("corrupt.json");
        fs::write(&corrupt, "{not valid json").unwrap();
        assert_eq!(
            read_course_mastery_file(&corrupt),
            serde_json::json!({ "version": 1, "courses": {} })
        );

        let non_object = dir.join("array.json");
        fs::write(&non_object, "[1, 2, 3]").unwrap();
        assert_eq!(
            read_course_mastery_file(&non_object),
            serde_json::json!({ "version": 1, "courses": {} })
        );

        let bad_courses = dir.join("bad_courses.json");
        fs::write(&bad_courses, r#"{"version": 1, "courses": null}"#).unwrap();
        assert_eq!(
            read_course_mastery_file(&bad_courses),
            serde_json::json!({ "version": 1, "courses": {} })
        );

        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn get_course_mastery_strips_utf8_bom_and_parses_records() {
        let dir = make_temp_dir("utf8_bom");
        let file = dir.join("course_mastery.json");
        let body = "\u{feff}{\"version\":1,\"courses\":{\"https://ai-smart-course-student-pro.zhihuishu.com/learn/1\":{\"done\":8,\"total\":10,\"percent\":80.0,\"target\":80}}}";
        fs::write(&file, body.as_bytes()).unwrap();

        let parsed = read_course_mastery_file(&file);
        assert_eq!(parsed["version"], 1);
        assert_eq!(
            parsed["courses"]["https://ai-smart-course-student-pro.zhihuishu.com/learn/1"]["done"],
            8
        );
        assert_eq!(
            parsed["courses"]["https://ai-smart-course-student-pro.zhihuishu.com/learn/1"]["total"],
            10
        );
        assert_eq!(
            parsed["courses"]["https://ai-smart-course-student-pro.zhihuishu.com/learn/1"]["target"],
            80
        );

        let _ = fs::remove_dir_all(&dir);
    }
}
