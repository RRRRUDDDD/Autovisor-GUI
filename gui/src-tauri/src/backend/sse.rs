use super::process::reap_backend_process;
use super::types::{
    emit_to_app, lock_unpoisoned, now_secs, BackendInner, BackendStatusSnapshot, LogDeltaPayload,
    RunState, RunStateDelta,
};
use std::io::{BufRead, BufReader};
use std::sync::{Arc, Condvar, Mutex};
use std::time::Duration;
use tauri::AppHandle;

const LOG_LIMIT: usize = 800;

fn is_terminal_run_status(status: &str) -> bool {
    matches!(status, "completed" | "time_limit" | "error" | "cancelled")
}

pub(super) fn is_stale_state_snapshot(current: &RunState, incoming: &RunState) -> bool {
    if incoming.run_id > 0 && current.run_id > incoming.run_id {
        return true;
    }
    let same_run = if incoming.run_id > 0 && current.run_id > 0 {
        current.run_id == incoming.run_id
    } else {
        incoming.started_at.is_some() && current.started_at == incoming.started_at
    };
    if !same_run {
        return false;
    }
    if incoming.revision > 0 && current.revision > incoming.revision {
        return true;
    }
    if is_terminal_run_status(&current.status)
        && matches!(incoming.status.as_str(), "running" | "stopping")
    {
        return true;
    }
    let cur_last_seq = current.logs.last().map(|e| e.seq).unwrap_or(0);
    let inc_last_seq = incoming.logs.last().map(|e| e.seq).unwrap_or(0);
    cur_last_seq > inc_last_seq
}

fn apply_snapshot_event(state: &mut RunState, payload: &str) -> Option<serde_json::Value> {
    let full = serde_json::from_str::<RunState>(payload).ok()?;
    if is_stale_state_snapshot(state, &full) {
        return None;
    }
    *state = full.clone();
    serde_json::to_value(&full).ok()
}

fn apply_log_delta_event(state: &mut RunState, payload: &str) -> Option<serde_json::Value> {
    let delta = serde_json::from_str::<LogDeltaPayload>(payload).ok()?;
    if delta.run_id > 0 && state.run_id > 0 && delta.run_id < state.run_id {
        return None;
    }
    let run_advanced = delta.run_id > 0 && state.run_id > 0 && delta.run_id > state.run_id;
    if run_advanced {
        state.run_id = delta.run_id;
        state.revision = delta.revision;
        state.logs.clear();
        state.logs_truncated = false;
    } else {
        if delta.run_id > state.run_id {
            state.run_id = delta.run_id;
        }
        if delta.revision > state.revision {
            state.revision = delta.revision;
        }
    }
    let prev_truncated = state.logs_truncated;
    let mut last_seq = state.logs.last().map(|e| e.seq).unwrap_or(0);
    let mut appended = Vec::with_capacity(delta.entries.len());
    for entry in delta.entries {
        if entry.seq > last_seq {
            last_seq = entry.seq;
            state.logs.push(entry.clone());
            appended.push(entry);
        }
    }
    if state.logs.len() > LOG_LIMIT {
        let overflow = state.logs.len() - LOG_LIMIT;
        state.logs.drain(0..overflow);
        state.logs_truncated = true;
    }
    if let Some(trunc) = delta.logs_truncated {
        state.logs_truncated = state.logs_truncated || trunc;
    }
    let became_truncated = state.logs_truncated && !prev_truncated;
    if !run_advanced && appended.is_empty() && !became_truncated {
        return None;
    }
    Some(serde_json::json!({
        "__delta": "log",
        "runId": state.run_id,
        "revision": state.revision,
        "entries": appended,
        "logsTruncated": state.logs_truncated,
    }))
}

fn apply_state_delta_event(state: &mut RunState, payload: &str) -> Option<serde_json::Value> {
    let delta = serde_json::from_str::<RunStateDelta>(payload).ok()?;
    if delta.run_id > 0 && state.run_id > 0 {
        if delta.run_id < state.run_id {
            return None;
        }
        if delta.run_id == state.run_id && delta.revision > 0 && state.revision > delta.revision {
            return None;
        }
    }
    let run_advanced = delta.run_id > 0 && state.run_id > 0 && delta.run_id > state.run_id;
    if run_advanced {
        state.run_id = delta.run_id;
        state.revision = delta.revision;
        if delta.logs.is_none() {
            state.logs.clear();
            state.logs_truncated = false;
        }
    } else {
        if delta.run_id > 0 {
            state.run_id = delta.run_id;
        }
        if delta.revision > state.revision {
            state.revision = delta.revision;
        }
    }
    state.status = delta.status;
    state.mode = delta.mode;
    state.review_mode = delta.review_mode;
    state.quiz_only_mode = delta.quiz_only_mode;
    state.shutdown_on_complete = delta.shutdown_on_complete;
    state.shutdown = delta.shutdown;
    state.started_at = delta.started_at;
    state.finished_at = delta.finished_at;
    state.exit_code = delta.exit_code;
    state.stage = delta.stage;
    state.course_index = delta.course_index;
    state.course_total = delta.course_total;
    state.current_course = delta.current_course;
    state.catalog_type = delta.catalog_type;
    state.current_lesson = delta.current_lesson;
    state.lesson_progress = delta.lesson_progress;
    state.mastery_total = delta.mastery_total;
    state.mastery_done = delta.mastery_done;
    state.mastery_percent = delta.mastery_percent;
    state.mastery_average = delta.mastery_average;
    state.progress_desc = delta.progress_desc;
    state.remaining_minutes = delta.remaining_minutes;
    state.course_elapsed_min = delta.course_elapsed_min;
    state.completed_lessons = delta.completed_lessons;
    state.needs_attention = delta.needs_attention;
    state.critical_failure = delta.critical_failure;
    state.critical_failure_reason = delta.critical_failure_reason;
    state.error_message = delta.error_message;
    state.log_file_path = delta.log_file_path;
    if let Some(full_logs) = delta.logs {
        state.logs = full_logs;
        state.logs_truncated = delta.logs_truncated;
        serde_json::to_value(&*state).ok()
    } else {
        state.logs_truncated = state.logs_truncated || delta.logs_truncated;
        let mut val = serde_json::from_str::<serde_json::Value>(payload).ok()?;
        if let Some(obj) = val.as_object_mut() {
            obj.insert("__delta".to_string(), serde_json::json!("state"));
        }
        Some(val)
    }
}

pub(super) fn apply_sse_event(
    state: &mut RunState,
    event_name: &str,
    payload: &str,
) -> Option<serde_json::Value> {
    match event_name {
        "snapshot" => apply_snapshot_event(state, payload),
        "log" => apply_log_delta_event(state, payload),
        _ => apply_state_delta_event(state, payload),
    }
}

pub(super) fn run_sse_loop(
    inner: Arc<Mutex<BackendInner>>,
    ready_cvar: Arc<Condvar>,
    client: reqwest::blocking::Client,
    generation: u64,
    port: u16,
    token: String,
    app: Option<AppHandle>,
) {
    let url = format!("http://127.0.0.1:{port}/api/events");
    let resp = match client.get(&url).header("X-Autovisor-Token", &token).send() {
        Ok(r) if r.status().is_success() => r,
        _ => {
            handle_sse_disconnect(&inner, &ready_cvar, generation, app.as_ref());
            return;
        }
    };

    let mut reader = BufReader::new(resp);
    let mut line = String::new();
    let mut current_event = String::new();
    loop {
        line.clear();
        match reader.read_line(&mut line) {
            Ok(0) => break,
            Ok(_) => {
                let trimmed = line.trim();
                if trimmed.is_empty() {
                    current_event.clear();
                    continue;
                }
                if trimmed.starts_with(':') {
                    continue;
                }
                if let Some(ev_name) = trimmed.strip_prefix("event:") {
                    current_event = ev_name.trim().to_string();
                    continue;
                }
                if let Some(json_str) = trimmed.strip_prefix("data:") {
                    let payload = json_str.trim();
                    let event_kind = if current_event.is_empty() {
                        "state"
                    } else {
                        current_event.as_str()
                    };
                    let outgoing = {
                        let mut guard = lock_unpoisoned(&inner);
                        if guard.generation != generation {
                            return;
                        }
                        apply_sse_event(&mut guard.last_state, event_kind, payload)
                    };
                    if let Some(val) = outgoing {
                        emit_to_app(app.as_ref(), "autovisor-state", &val);
                    }
                }
            }
            Err(_) => break,
        }
    }

    handle_sse_disconnect(&inner, &ready_cvar, generation, app.as_ref());
}

fn handle_sse_disconnect(
    inner: &Arc<Mutex<BackendInner>>,
    ready_cvar: &Arc<Condvar>,
    generation: u64,
    app: Option<&AppHandle>,
) {
    let (status_to_emit, child, stdin, job) = {
        let mut guard = lock_unpoisoned(inner);
        if guard.generation != generation || guard.shutting_down || guard.phase != "ready" {
            return;
        }
        guard.phase = "failed".to_string();
        guard.port = None;
        guard.error = "内置学习引擎连接中断，下次启动任务时将自动重新拉起".to_string();
        if guard.last_state.status == "running" || guard.last_state.status == "stopping" {
            guard.last_state.status = "error".to_string();
            guard.last_state.stage = "连接中断".to_string();
            guard.last_state.finished_at = Some(now_secs());
            guard.last_state.error_message = guard.error.clone();
        }
        let child = guard.child.take();
        let stdin = guard.child_stdin.take();
        let job = guard.job.take();
        (
            (
                BackendStatusSnapshot {
                    phase: guard.phase.clone(),
                    version: guard.version.clone(),
                    backend_version: guard.backend_version.clone(),
                    error: guard.error.clone(),
                },
                guard.last_state.clone(),
            ),
            child,
            stdin,
            job,
        )
    };
    // 先安全终止并回收旧子进程，再唤醒等待中的重启/就绪方，避免新旧进程并发占用 stderr 日志
    reap_backend_process(child, stdin, job, Duration::from_secs(1));
    ready_cvar.notify_all();
    emit_to_app(app, "autovisor-backend-status", &status_to_emit.0);
    emit_to_app(app, "autovisor-state", &status_to_emit.1);
}
