use super::process::reap_backend_process;
use super::types::{
    emit_to_app, lock_unpoisoned, now_secs, ArcRunState, BackendInner, BackendStatusSnapshot,
    LogDeltaPayload, OutgoingLogDelta, OutgoingSseEvent, OutgoingStateDelta, RunState,
    RunStateDelta,
};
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
    let cur_last_seq = current.logs.back().map(|e| e.seq).unwrap_or(0);
    let inc_last_seq = incoming.logs.back().map(|e| e.seq).unwrap_or(0);
    cur_last_seq > inc_last_seq
}

pub(super) enum ParsedSseEvent {
    Snapshot(Box<RunState>),
    LogDelta(LogDeltaPayload),
    StateDelta(Box<RunStateDelta>),
}

pub(super) fn parse_sse_event(event_name: &str, payload: &str) -> Option<ParsedSseEvent> {
    match event_name {
        "snapshot" => serde_json::from_str::<RunState>(payload)
            .ok()
            .map(|s| ParsedSseEvent::Snapshot(Box::new(s))),
        "log" => serde_json::from_str::<LogDeltaPayload>(payload)
            .ok()
            .map(ParsedSseEvent::LogDelta),
        _ => serde_json::from_str::<RunStateDelta>(payload)
            .ok()
            .map(|d| ParsedSseEvent::StateDelta(Box::new(d))),
    }
}

fn apply_parsed_snapshot(
    state: &mut Arc<RunState>,
    full: RunState,
) -> Option<OutgoingSseEvent> {
    if is_stale_state_snapshot(state, &full) {
        return None;
    }
    *state = Arc::new(full);
    Some(OutgoingSseEvent::Full(ArcRunState(Arc::clone(state))))
}

fn apply_parsed_log_delta(
    state: &mut Arc<RunState>,
    delta: LogDeltaPayload,
) -> Option<OutgoingSseEvent> {
    if delta.run_id > 0 && state.run_id > 0 && delta.run_id < state.run_id {
        return None;
    }
    let state_mut = Arc::make_mut(state);
    let run_advanced = delta.run_id > 0 && state_mut.run_id > 0 && delta.run_id > state_mut.run_id;
    if run_advanced {
        state_mut.run_id = delta.run_id;
        state_mut.revision = delta.revision;
        state_mut.logs.clear();
        state_mut.logs_truncated = false;
    } else {
        if delta.run_id > state_mut.run_id {
            state_mut.run_id = delta.run_id;
        }
        if delta.revision > state_mut.revision {
            state_mut.revision = delta.revision;
        }
    }
    let prev_truncated = state_mut.logs_truncated;
    let mut last_seq = state_mut.logs.back().map(|e| e.seq).unwrap_or(0);
    let mut appended = Vec::with_capacity(delta.entries.len());
    for entry in delta.entries {
        if entry.seq > last_seq {
            last_seq = entry.seq;
            state_mut.logs.push_back(entry.clone());
            appended.push(entry);
        }
    }
    while state_mut.logs.len() > LOG_LIMIT {
        state_mut.logs.pop_front();
        state_mut.logs_truncated = true;
    }
    if let Some(trunc) = delta.logs_truncated {
        state_mut.logs_truncated = state_mut.logs_truncated || trunc;
    }
    let became_truncated = state_mut.logs_truncated && !prev_truncated;
    if !run_advanced && appended.is_empty() && !became_truncated {
        return None;
    }
    Some(OutgoingSseEvent::LogDelta(OutgoingLogDelta {
        delta: "log",
        run_id: state_mut.run_id,
        revision: state_mut.revision,
        entries: appended,
        logs_truncated: state_mut.logs_truncated,
    }))
}

fn apply_parsed_state_delta(
    state: &mut Arc<RunState>,
    mut delta: RunStateDelta,
) -> Option<OutgoingSseEvent> {
    if delta.run_id > 0 && state.run_id > 0 {
        if delta.run_id < state.run_id {
            return None;
        }
        if delta.run_id == state.run_id && delta.revision > 0 && state.revision > delta.revision {
            return None;
        }
    }
    let state_mut = Arc::make_mut(state);
    let run_advanced = delta.run_id > 0 && state_mut.run_id > 0 && delta.run_id > state_mut.run_id;
    if run_advanced {
        state_mut.run_id = delta.run_id;
        state_mut.revision = delta.revision;
        if delta.logs.is_none() {
            state_mut.logs.clear();
            state_mut.logs_truncated = false;
        }
    } else {
        if delta.run_id > 0 {
            state_mut.run_id = delta.run_id;
        }
        if delta.revision > state_mut.revision {
            state_mut.revision = delta.revision;
        }
    }
    if let Some(full_logs) = delta.logs.take() {
        state_mut.status = delta.status;
        state_mut.mode = delta.mode;
        state_mut.review_mode = delta.review_mode;
        state_mut.quiz_only_mode = delta.quiz_only_mode;
        state_mut.shutdown_on_complete = delta.shutdown_on_complete;
        state_mut.shutdown = delta.shutdown;
        state_mut.started_at = delta.started_at;
        state_mut.finished_at = delta.finished_at;
        state_mut.exit_code = delta.exit_code;
        state_mut.stage = delta.stage;
        state_mut.course_index = delta.course_index;
        state_mut.course_total = delta.course_total;
        state_mut.current_course = delta.current_course;
        state_mut.catalog_type = delta.catalog_type;
        state_mut.current_lesson = delta.current_lesson;
        state_mut.lesson_progress = delta.lesson_progress;
        state_mut.mastery_total = delta.mastery_total;
        state_mut.mastery_done = delta.mastery_done;
        state_mut.mastery_percent = delta.mastery_percent;
        state_mut.mastery_average = delta.mastery_average;
        state_mut.progress_desc = delta.progress_desc;
        state_mut.remaining_minutes = delta.remaining_minutes;
        state_mut.course_elapsed_min = delta.course_elapsed_min;
        state_mut.completed_lessons = delta.completed_lessons;
        state_mut.needs_attention = delta.needs_attention;
        state_mut.critical_failure = delta.critical_failure;
        state_mut.critical_failure_reason = delta.critical_failure_reason;
        state_mut.error_message = delta.error_message;
        state_mut.log_file_path = delta.log_file_path;
        state_mut.logs = full_logs;
        state_mut.logs_truncated = delta.logs_truncated;
        Some(OutgoingSseEvent::Full(ArcRunState(Arc::clone(state))))
    } else {
        state_mut.status.clone_from(&delta.status);
        state_mut.mode.clone_from(&delta.mode);
        state_mut.review_mode = delta.review_mode;
        state_mut.quiz_only_mode = delta.quiz_only_mode;
        state_mut.shutdown_on_complete = delta.shutdown_on_complete;
        state_mut.shutdown.clone_from(&delta.shutdown);
        state_mut.started_at = delta.started_at;
        state_mut.finished_at = delta.finished_at;
        state_mut.exit_code = delta.exit_code;
        state_mut.stage.clone_from(&delta.stage);
        state_mut.course_index = delta.course_index;
        state_mut.course_total = delta.course_total;
        state_mut.current_course.clone_from(&delta.current_course);
        state_mut.catalog_type.clone_from(&delta.catalog_type);
        state_mut.current_lesson.clone_from(&delta.current_lesson);
        state_mut.lesson_progress = delta.lesson_progress;
        state_mut.mastery_total = delta.mastery_total;
        state_mut.mastery_done = delta.mastery_done;
        state_mut.mastery_percent = delta.mastery_percent;
        state_mut.mastery_average = delta.mastery_average;
        state_mut.progress_desc.clone_from(&delta.progress_desc);
        state_mut.remaining_minutes = delta.remaining_minutes;
        state_mut.course_elapsed_min = delta.course_elapsed_min;
        state_mut
            .completed_lessons
            .clone_from(&delta.completed_lessons);
        state_mut.needs_attention.clone_from(&delta.needs_attention);
        state_mut.critical_failure = delta.critical_failure;
        state_mut
            .critical_failure_reason
            .clone_from(&delta.critical_failure_reason);
        state_mut.error_message.clone_from(&delta.error_message);
        state_mut.log_file_path.clone_from(&delta.log_file_path);
        state_mut.logs_truncated = state_mut.logs_truncated || delta.logs_truncated;
        delta.logs_truncated = state_mut.logs_truncated;
        Some(OutgoingSseEvent::StateDelta(Box::new(OutgoingStateDelta {
            delta: "state",
            state: delta,
        })))
    }
}

pub(super) fn apply_parsed_sse_event(
    state: &mut Arc<RunState>,
    parsed: ParsedSseEvent,
) -> Option<OutgoingSseEvent> {
    match parsed {
        ParsedSseEvent::Snapshot(full) => apply_parsed_snapshot(state, *full),
        ParsedSseEvent::LogDelta(delta) => apply_parsed_log_delta(state, delta),
        ParsedSseEvent::StateDelta(delta) => apply_parsed_state_delta(state, *delta),
    }
}

#[cfg(test)]
pub(super) fn apply_sse_event(
    state: &mut RunState,
    event_name: &str,
    payload: &str,
) -> Option<serde_json::Value> {
    let parsed = parse_sse_event(event_name, payload)?;
    let mut arc_state = Arc::new(std::mem::take(state));
    let out = apply_parsed_sse_event(&mut arc_state, parsed);
    *state = Arc::try_unwrap(arc_state).unwrap_or_else(|a| (*a).clone());
    out.and_then(|ev| serde_json::to_value(&ev).ok())
}

fn process_sse_line(
    line: &str,
    current_event: &mut String,
    inner: &Arc<Mutex<BackendInner>>,
    generation: u64,
    app: Option<&AppHandle>,
) -> bool {
    let trimmed = line.trim();
    if trimmed.is_empty() {
        current_event.clear();
        return true;
    }
    if trimmed.starts_with(':') {
        return true;
    }
    if let Some(ev_name) = trimmed.strip_prefix("event:") {
        current_event.clear();
        current_event.push_str(ev_name.trim());
        return true;
    }
    if let Some(json_str) = trimmed.strip_prefix("data:") {
        let payload = json_str.trim();
        let event_kind = if current_event.is_empty() {
            "state"
        } else {
            current_event.as_str()
        };
        // 在锁外完成 JSON 反序列化，避免持有 self.inner 互斥锁阻塞前台状态读取
        let Some(parsed) = parse_sse_event(event_kind, payload) else {
            return true;
        };
        let outgoing = {
            let mut guard = lock_unpoisoned(inner);
            if guard.generation != generation {
                return false;
            }
            apply_parsed_sse_event(&mut guard.last_state, parsed)
        };
        if let Some(ev) = outgoing {
            emit_to_app(app, "autovisor-state", &ev);
        }
    }
    true
}

pub(super) async fn run_sse_loop_async(
    inner: Arc<Mutex<BackendInner>>,
    ready_cvar: Arc<Condvar>,
    client: reqwest::Client,
    generation: u64,
    port: u16,
    token: String,
    app: Option<AppHandle>,
) {
    let url = format!("http://127.0.0.1:{port}/api/events");
    let mut resp = match client
        .get(&url)
        .header("X-Autovisor-Token", &token)
        .send()
        .await
    {
        Ok(r) if r.status().is_success() => r,
        _ => {
            handle_sse_disconnect_async(&inner, &ready_cvar, generation, app.as_ref()).await;
            return;
        }
    };

    let mut pending = Vec::<u8>::with_capacity(4096);
    let mut current_event = String::with_capacity(16);

    loop {
        match resp.chunk().await {
            Ok(Some(chunk)) => {
                pending.extend_from_slice(&chunk);
                let mut start = 0;
                while let Some(rel_pos) = pending[start..].iter().position(|&b| b == b'\n') {
                    let end = start + rel_pos;
                    let line = String::from_utf8_lossy(&pending[start..end]);
                    if !process_sse_line(&line, &mut current_event, &inner, generation, app.as_ref())
                    {
                        return;
                    }
                    start = end + 1;
                }
                if start > 0 {
                    pending.drain(..start);
                }
            }
            Ok(None) => {
                if !pending.is_empty() {
                    let line = String::from_utf8_lossy(&pending);
                    if !process_sse_line(&line, &mut current_event, &inner, generation, app.as_ref())
                    {
                        return;
                    }
                }
                break;
            }
            Err(_) => break,
        }
    }

    handle_sse_disconnect_async(&inner, &ready_cvar, generation, app.as_ref()).await;
}

async fn handle_sse_disconnect_async(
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
            let err_msg = guard.error.clone();
            let last = Arc::make_mut(&mut guard.last_state);
            last.status = "error".to_string();
            last.stage = "连接中断".to_string();
            last.finished_at = Some(now_secs());
            last.error_message = err_msg;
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
                ArcRunState(Arc::clone(&guard.last_state)),
            ),
            child,
            stdin,
            job,
        )
    };
    // 在阻塞池安全终止并回收旧子进程，避免阻塞异步运行时工作线程
    let _ = tauri::async_runtime::spawn_blocking(move || {
        reap_backend_process(child, stdin, job, Duration::from_secs(1));
    })
    .await;
    ready_cvar.notify_all();
    emit_to_app(app, "autovisor-backend-status", &status_to_emit.0);
    emit_to_app(app, "autovisor-state", &status_to_emit.1);
}
