use crate::process_tree::Job;
use serde::{Deserialize, Serialize};
use std::collections::VecDeque;
use std::process::{Child, ChildStdin};
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::{SystemTime, UNIX_EPOCH};
use tauri::{AppHandle, Emitter};

pub(crate) fn lock_unpoisoned<T>(m: &Mutex<T>) -> MutexGuard<'_, T> {
    m.lock().unwrap_or_else(|e| e.into_inner())
}

pub(super) fn emit_to_app<S: Serialize + Clone>(app: Option<&AppHandle>, event: &str, payload: &S) {
    if let Some(handle) = app {
        let _ = handle.emit(event, payload);
    }
}

pub(super) fn now_secs() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0)
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct LogEntry {
    pub seq: u64,
    pub timestamp: f64,
    pub level: String,
    pub message: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct CompletedLesson {
    pub title: String,
    pub time: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ShutdownInfo {
    pub state: String, // scheduled | cancelled | failed
    #[serde(default)]
    pub delay_seconds: Option<u64>,
    #[serde(default)]
    pub scheduled_at: Option<f64>,
    #[serde(default)]
    pub shutdown_at: Option<f64>,
    #[serde(default)]
    pub error: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct RunState {
    #[serde(default)]
    pub run_id: u64,
    #[serde(default)]
    pub revision: u64,
    pub status: String, // idle | running | stopping | completed | time_limit | error | cancelled
    pub mode: String,   // study | check_browser | check_course | import_cookies
    #[serde(default)]
    pub review_mode: bool,
    #[serde(default)]
    pub quiz_only_mode: bool,
    #[serde(default)]
    pub shutdown_on_complete: bool,
    #[serde(default)]
    pub shutdown: Option<ShutdownInfo>,
    pub started_at: Option<f64>,
    pub finished_at: Option<f64>,
    pub exit_code: Option<i32>,
    pub stage: String,
    pub course_index: u32,
    pub course_total: u32,
    pub current_course: String,
    pub catalog_type: String,
    pub current_lesson: String,
    pub lesson_progress: f64,
    #[serde(default)]
    pub mastery_total: u32,
    #[serde(default)]
    pub mastery_done: u32,
    #[serde(default)]
    pub mastery_percent: f64,
    #[serde(default)]
    pub mastery_average: Option<f64>,
    pub progress_desc: String,
    pub remaining_minutes: Option<f64>,
    pub course_elapsed_min: f64,
    pub completed_lessons: Vec<CompletedLesson>,
    pub needs_attention: String,
    #[serde(default)]
    pub critical_failure: bool,
    #[serde(default)]
    pub critical_failure_reason: String,
    pub error_message: String,
    pub log_file_path: String,
    pub logs: VecDeque<LogEntry>,
    pub logs_truncated: bool,
}

impl Default for RunState {
    fn default() -> Self {
        Self {
            run_id: 0,
            revision: 0,
            status: "idle".to_string(),
            mode: "study".to_string(),
            review_mode: false,
            quiz_only_mode: false,
            shutdown_on_complete: false,
            shutdown: None,
            started_at: None,
            finished_at: None,
            exit_code: None,
            stage: "就绪".to_string(),
            course_index: 0,
            course_total: 0,
            current_course: String::new(),
            catalog_type: String::new(),
            current_lesson: String::new(),
            lesson_progress: 0.0,
            mastery_total: 0,
            mastery_done: 0,
            mastery_percent: 0.0,
            mastery_average: None,
            progress_desc: String::new(),
            remaining_minutes: None,
            course_elapsed_min: 0.0,
            completed_lessons: Vec::new(),
            needs_attention: String::new(),
            critical_failure: false,
            critical_failure_reason: String::new(),
            error_message: String::new(),
            log_file_path: String::new(),
            logs: VecDeque::new(),
            logs_truncated: false,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct BackendStatusSnapshot {
    pub phase: String, // starting | ready | stopping | stopped | failed
    pub version: String,
    pub backend_version: String,
    pub error: String,
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
pub(super) struct HandshakePayload {
    pub event: String,
    pub version: u32,
    pub port: u16,
    #[serde(default)]
    pub app_version: String,
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
pub(super) struct LogDeltaPayload {
    #[serde(default)]
    pub run_id: u64,
    #[serde(default)]
    pub revision: u64,
    #[serde(default)]
    pub entries: Vec<LogEntry>,
    #[serde(default)]
    pub logs_truncated: Option<bool>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub(super) struct RunStateDelta {
    #[serde(default)]
    pub run_id: u64,
    #[serde(default)]
    pub revision: u64,
    pub status: String,
    pub mode: String,
    #[serde(default)]
    pub review_mode: bool,
    #[serde(default)]
    pub quiz_only_mode: bool,
    #[serde(default)]
    pub shutdown_on_complete: bool,
    #[serde(default)]
    pub shutdown: Option<ShutdownInfo>,
    pub started_at: Option<f64>,
    pub finished_at: Option<f64>,
    pub exit_code: Option<i32>,
    pub stage: String,
    pub course_index: u32,
    pub course_total: u32,
    pub current_course: String,
    pub catalog_type: String,
    pub current_lesson: String,
    pub lesson_progress: f64,
    #[serde(default)]
    pub mastery_total: u32,
    #[serde(default)]
    pub mastery_done: u32,
    #[serde(default)]
    pub mastery_percent: f64,
    #[serde(default)]
    pub mastery_average: Option<f64>,
    pub progress_desc: String,
    pub remaining_minutes: Option<f64>,
    pub course_elapsed_min: f64,
    pub completed_lessons: Vec<CompletedLesson>,
    pub needs_attention: String,
    #[serde(default)]
    pub critical_failure: bool,
    #[serde(default)]
    pub critical_failure_reason: String,
    pub error_message: String,
    pub log_file_path: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub logs: Option<VecDeque<LogEntry>>,
    #[serde(default)]
    pub logs_truncated: bool,
}

#[derive(Debug, Clone)]
pub(super) struct ArcRunState(pub Arc<RunState>);

impl Serialize for ArcRunState {
    fn serialize<S>(&self, serializer: S) -> Result<S::Ok, S::Error>
    where
        S: serde::Serializer,
    {
        self.0.serialize(serializer)
    }
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub(super) struct OutgoingLogDelta {
    #[serde(rename = "__delta")]
    pub delta: &'static str,
    pub run_id: u64,
    pub revision: u64,
    pub entries: Vec<LogEntry>,
    pub logs_truncated: bool,
}

#[derive(Debug, Clone, Serialize)]
pub(super) struct OutgoingStateDelta {
    #[serde(rename = "__delta")]
    pub delta: &'static str,
    #[serde(flatten)]
    pub state: RunStateDelta,
}

#[derive(Debug, Clone, Serialize)]
#[serde(untagged)]
pub(super) enum OutgoingSseEvent {
    Full(ArcRunState),
    StateDelta(Box<OutgoingStateDelta>),
    LogDelta(OutgoingLogDelta),
}

pub(super) struct BackendInner {
    pub generation: u64,
    pub phase: String,
    pub version: String,
    pub backend_version: String,
    pub error: String,
    pub port: Option<u16>,
    pub token: String,
    pub child: Option<Child>,
    pub child_stdin: Option<ChildStdin>,
    pub job: Option<Arc<Job>>,
    pub last_state: Arc<RunState>,
    pub shutting_down: bool,
}
