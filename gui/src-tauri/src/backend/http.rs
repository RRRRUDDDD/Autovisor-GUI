use super::sse::is_stale_state_snapshot;
use super::types::{emit_to_app, lock_unpoisoned, now_secs, RunState};
use super::BackendManager;
use crate::error::AppError;
use std::sync::Arc;
use std::time::Duration;
use tauri::AppHandle;

fn extract_error_message(
    parsed: Option<&serde_json::Value>,
    fallback: impl FnOnce() -> String,
) -> String {
    parsed
        .and_then(|v| v.get("error").and_then(|e| e.as_str()).map(String::from))
        .unwrap_or_else(fallback)
}

impl BackendManager {
    pub fn post_json(
        &self,
        app: Option<&AppHandle>,
        path: &str,
        payload: &serde_json::Value,
        timeout_secs: u64,
    ) -> Result<serde_json::Value, String> {
        let (port, token) = self.ensure_ready(app)?;
        let url = format!("http://127.0.0.1:{port}{path}");
        let resp = self
            .api_client
            .post(&url)
            .header("X-Autovisor-Token", &token)
            .timeout(Duration::from_secs(timeout_secs))
            .json(payload)
            .send()
            .map_err(|e| format!("连接内置学习引擎失败: {e}"))?;

        let status_code = resp.status();
        let body_text = resp
            .text()
            .map_err(|e| format!("读取内置学习引擎响应失败: {e}"))?;
        let parsed = serde_json::from_str::<serde_json::Value>(&body_text).ok();

        if !status_code.is_success() {
            let msg = extract_error_message(parsed.as_ref(), || {
                format!("请求失败（HTTP {status_code}）")
            });
            return Err(msg);
        }

        parsed.ok_or_else(|| "内置学习引擎返回了非 JSON 响应".to_string())
    }

    pub async fn post_json_async(
        self: &Arc<Self>,
        app: Option<&AppHandle>,
        path: &str,
        payload: &serde_json::Value,
        timeout_secs: u64,
    ) -> Result<serde_json::Value, AppError> {
        let (port, token) = self.ensure_ready_async(app).await?;
        let url = format!("http://127.0.0.1:{port}{path}");
        let resp = self
            .async_api_client
            .post(&url)
            .header("X-Autovisor-Token", &token)
            .timeout(Duration::from_secs(timeout_secs))
            .json(payload)
            .send()
            .await
            .map_err(|e| AppError::backend(format!("连接内置学习引擎失败: {e}")))?;

        let status_code = resp.status();
        let body_text = resp
            .text()
            .await
            .map_err(|e| AppError::backend(format!("读取内置学习引擎响应失败: {e}")))?;
        let parsed = serde_json::from_str::<serde_json::Value>(&body_text).ok();

        if !status_code.is_success() {
            let msg = extract_error_message(parsed.as_ref(), || {
                format!("请求失败（HTTP {status_code}）")
            });
            return Err(AppError::backend(msg));
        }

        parsed.ok_or_else(|| AppError::backend("内置学习引擎返回了非 JSON 响应"))
    }

    pub async fn start_task_async(
        self: &Arc<Self>,
        app: AppHandle,
        mode: &str,
        target: &str,
    ) -> Result<RunState, AppError> {
        let (port, token) = self.ensure_ready_async(Some(&app)).await?;
        let url = format!("http://127.0.0.1:{port}/api/tasks/start");
        let resp = self
            .async_api_client
            .post(&url)
            .header("X-Autovisor-Token", &token)
            .json(&serde_json::json!({
                "mode": mode,
                "target": target,
            }))
            .send()
            .await
            .map_err(|e| AppError::backend(format!("连接内置学习引擎失败: {e}")))?;

        let status_code = resp.status();
        let body_text = resp
            .text()
            .await
            .map_err(|e| AppError::backend(format!("读取内置学习引擎响应失败: {e}")))?;

        if !status_code.is_success() {
            let parsed = serde_json::from_str::<serde_json::Value>(&body_text).ok();
            let msg = extract_error_message(parsed.as_ref(), || {
                format!("启动任务失败（HTTP {status_code}）")
            });
            return Err(AppError::backend(msg));
        }

        let state: RunState = serde_json::from_str(&body_text)
            .map_err(|e| AppError::backend(format!("解析任务状态失败: {e}")))?;
        let (final_state, should_emit) = {
            let mut guard = lock_unpoisoned(&self.inner);
            if is_stale_state_snapshot(&guard.last_state, &state) {
                (guard.last_state.clone(), false)
            } else {
                guard.last_state = state.clone();
                (state, true)
            }
        };
        if should_emit {
            emit_to_app(Some(&app), "autovisor-state", &final_state);
        }
        Ok(final_state)
    }

    pub async fn stop_task_async(self: &Arc<Self>, app: Option<&AppHandle>) -> RunState {
        let target = {
            let guard = lock_unpoisoned(&self.inner);
            if guard.phase == "ready" {
                guard.port.map(|p| (p, guard.token.clone()))
            } else {
                None
            }
        };

        if let Some((port, token)) = target {
            let url = format!("http://127.0.0.1:{port}/api/tasks/stop");
            if let Ok(resp) = self
                .async_api_client
                .post(&url)
                .header("X-Autovisor-Token", &token)
                .json(&serde_json::json!({}))
                .send()
                .await
            {
                if resp.status().is_success() {
                    if let Ok(state) = resp.json::<RunState>().await {
                        {
                            let mut guard = lock_unpoisoned(&self.inner);
                            guard.last_state = state.clone();
                        }
                        emit_to_app(app, "autovisor-state", &state);
                        return state;
                    }
                }
            }
        }

        // 兜底：若 HTTP 停止失败，则在阻塞池中强制终止当前后端进程树，下一次任务会自动拉起新实例
        let this = Arc::clone(self);
        let _ = tauri::async_runtime::spawn_blocking(move || {
            this.terminate_current_process(false);
        })
        .await;
        let snapshot = {
            let mut guard = lock_unpoisoned(&self.inner);
            if guard.last_state.status == "running" || guard.last_state.status == "stopping" {
                guard.last_state.status = "cancelled".to_string();
                guard.last_state.stage = "已停止".to_string();
                guard.last_state.finished_at = Some(now_secs());
                guard.last_state.needs_attention.clear();
            }
            guard.last_state.clone()
        };
        emit_to_app(app, "autovisor-state", &snapshot);
        snapshot
    }

    pub async fn cancel_shutdown_async(
        self: &Arc<Self>,
        app: Option<&AppHandle>,
    ) -> Result<RunState, AppError> {
        let (port, token) = self.ensure_ready_async(app).await?;
        let url = format!("http://127.0.0.1:{port}/api/tasks/cancel-shutdown");
        let resp = self
            .async_api_client
            .post(&url)
            .header("X-Autovisor-Token", &token)
            .json(&serde_json::json!({}))
            .send()
            .await
            .map_err(|e| AppError::backend(format!("连接内置学习引擎失败: {e}")))?;

        let status_code = resp.status();
        let body_text = resp
            .text()
            .await
            .map_err(|e| AppError::backend(format!("读取内置学习引擎响应失败: {e}")))?;

        if !status_code.is_success() {
            let parsed = serde_json::from_str::<serde_json::Value>(&body_text).ok();
            let msg = extract_error_message(parsed.as_ref(), || {
                format!("取消关机失败（HTTP {status_code}）")
            });
            return Err(AppError::backend(msg));
        }

        let state: RunState = serde_json::from_str(&body_text)
            .map_err(|e| AppError::backend(format!("解析任务状态失败: {e}")))?;
        {
            let mut guard = lock_unpoisoned(&self.inner);
            guard.last_state = state.clone();
        }
        emit_to_app(app, "autovisor-state", &state);
        Ok(state)
    }
}

#[cfg(test)]
mod tests {
    use super::extract_error_message;

    #[test]
    fn extract_error_message_prefers_json_error_field_and_falls_back() {
        let with_err = serde_json::json!({ "error": "任务正在运行中" });
        assert_eq!(
            extract_error_message(Some(&with_err), || "fallback".to_string()),
            "任务正在运行中"
        );
        let without_err = serde_json::json!({ "ok": false });
        assert_eq!(
            extract_error_message(Some(&without_err), || "HTTP 500".to_string()),
            "HTTP 500"
        );
        assert_eq!(
            extract_error_message(None, || "HTTP 502".to_string()),
            "HTTP 502"
        );
    }
}
