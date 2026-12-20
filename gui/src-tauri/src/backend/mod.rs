mod http;
mod lifecycle;
mod process;
mod sse;
mod types;

pub(crate) use types::lock_unpoisoned;
#[allow(unused_imports)]
pub use types::{BackendStatusSnapshot, CompletedLesson, LogEntry, RunState, ShutdownInfo};

use std::sync::{Arc, Condvar, Mutex};
use std::time::Duration;
use types::BackendInner;

pub struct BackendManager {
    inner: Arc<Mutex<BackendInner>>,
    ready_cvar: Arc<Condvar>,
    lifecycle_lock: Mutex<()>,
    api_client: reqwest::blocking::Client,
    async_api_client: reqwest::Client,
    sse_client: reqwest::blocking::Client,
}

impl Default for BackendManager {
    fn default() -> Self {
        Self::new()
    }
}

impl BackendManager {
    pub fn new() -> Self {
        let api_client = reqwest::blocking::Client::builder()
            .no_proxy()
            .connect_timeout(Duration::from_secs(3))
            .timeout(Duration::from_secs(15))
            .build()
            .expect("failed to build loopback api client");

        let async_api_client = reqwest::Client::builder()
            .no_proxy()
            .connect_timeout(Duration::from_secs(3))
            .timeout(Duration::from_secs(15))
            .build()
            .expect("failed to build async loopback api client");

        let sse_client = reqwest::blocking::Client::builder()
            .no_proxy()
            .connect_timeout(Duration::from_secs(3))
            .build()
            .expect("failed to build loopback sse client");

        Self {
            inner: Arc::new(Mutex::new(BackendInner {
                generation: 0,
                phase: "starting".to_string(),
                version: env!("CARGO_PKG_VERSION").to_string(),
                backend_version: "3.22.3(Autovisor GUI Edition)".to_string(),
                error: String::new(),
                port: None,
                token: String::new(),
                child: None,
                child_stdin: None,
                job: None,
                last_state: RunState::default(),
                shutting_down: false,
            })),
            ready_cvar: Arc::new(Condvar::new()),
            lifecycle_lock: Mutex::new(()),
            api_client,
            async_api_client,
            sse_client,
        }
    }

    pub fn status(&self) -> BackendStatusSnapshot {
        let guard = lock_unpoisoned(&self.inner);
        BackendStatusSnapshot {
            phase: guard.phase.clone(),
            version: guard.version.clone(),
            backend_version: guard.backend_version.clone(),
            error: guard.error.clone(),
        }
    }

    pub fn snapshot(&self) -> RunState {
        let guard = lock_unpoisoned(&self.inner);
        guard.last_state.clone()
    }
}

#[cfg(test)]
mod tests {
    use super::process::{
        append_stderr_detail, drain_stderr_with_limit, drain_stderr_with_limit_and_capture,
        format_stderr_excerpt, generate_token, StderrCapture,
    };
    use super::sse::{apply_sse_event, is_stale_state_snapshot};
    use super::{lock_unpoisoned, BackendManager, LogEntry, RunState};
    use std::io::Cursor;
    use std::sync::{Arc, Mutex};
    use std::thread;
    use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

    #[test]
    fn generate_token_is_64_hex_chars_and_unique() {
        let t1 = generate_token();
        let t2 = generate_token();
        assert_eq!(t1.len(), 64);
        assert_eq!(t2.len(), 64);
        assert!(t1.chars().all(|c| c.is_ascii_hexdigit()));
        assert_ne!(t1, t2);
    }

    #[test]
    fn lock_unpoisoned_recovers_after_panic() {
        let m = Arc::new(Mutex::new(42u32));
        let m_clone = Arc::clone(&m);
        let _ = thread::spawn(move || {
            let mut g = m_clone.lock().unwrap();
            *g = 99;
            panic!("intentional poison");
        })
        .join();
        assert!(m.is_poisoned());
        let g = lock_unpoisoned(&m);
        assert_eq!(*g, 99);
    }

    #[test]
    fn ensure_ready_wakes_immediately_via_condvar() {
        let mgr = Arc::new(BackendManager::new());
        let mgr_notify = Arc::clone(&mgr);
        let start = Instant::now();
        let t = thread::spawn(move || {
            thread::sleep(Duration::from_millis(20));
            let mut guard = lock_unpoisoned(&mgr_notify.inner);
            guard.phase = "ready".to_string();
            guard.port = Some(18888);
            guard.token = "tok".to_string();
            mgr_notify.ready_cvar.notify_all();
        });
        let (port, tok) = mgr
            .wait_for_ready_or_needs_spawn(Duration::from_secs(5))
            .expect("should become ready")
            .expect("should be Ready");
        t.join().unwrap();
        assert_eq!(port, 18888);
        assert_eq!(tok, "tok");
        assert!(start.elapsed() < Duration::from_millis(500));
    }

    #[test]
    fn stale_generation_failure_does_not_clobber_newer_generation() {
        let mgr = BackendManager::new();
        {
            let mut guard = lock_unpoisoned(&mgr.inner);
            guard.generation = 2;
            guard.phase = "ready".to_string();
            guard.port = Some(19000);
        }
        assert!(!mgr.mark_failed_for_generation(Some(1), "old failure"));
        let st = mgr.status();
        assert_eq!(st.phase, "ready");
        assert!(st.error.is_empty());
    }

    #[test]
    fn drain_stderr_appends_and_rotates_without_truncating_on_restart() {
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let dir = std::env::temp_dir().join(format!("autovisor_stderr_test_{nanos}"));
        std::fs::create_dir_all(&dir).unwrap();
        let log_path = dir.join("backend-stderr.log");
        let rotated_path = dir.join("backend-stderr.log.1");

        // Run 1 + Run 2 append instead of truncating
        drain_stderr_with_limit(Cursor::new(b"first-run\n"), log_path.clone(), 64);
        drain_stderr_with_limit(Cursor::new(b"second-run\n"), log_path.clone(), 64);
        let combined = std::fs::read_to_string(&log_path).unwrap();
        assert!(combined.contains("first-run"));
        assert!(combined.contains("second-run"));

        // Exceed limit -> rotates previous content to .1
        let big = vec![b'x'; 50];
        drain_stderr_with_limit(Cursor::new(big), log_path.clone(), 64);
        assert!(rotated_path.is_file());
        let old = std::fs::read_to_string(&rotated_path).unwrap();
        assert!(old.contains("first-run"));
        let current = std::fs::read_to_string(&log_path).unwrap();
        assert_eq!(current.len(), 50);

        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn stderr_capture_and_excerpt_format_startup_traceback() {
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let dir = std::env::temp_dir().join(format!("autovisor_stderr_capture_{nanos}"));
        std::fs::create_dir_all(&dir).unwrap();
        let log_path = dir.join("backend-stderr.log");
        let capture = Arc::new(StderrCapture::new());
        let sample = concat!(
            "Traceback (most recent call last):\n",
            "  File \"backend_server.py\", line 19, in <module>\n",
            "  File \"greenlet/__init__.py\", line 26, in <module>\n",
            "ImportError: /lib/x86_64-linux-gnu/libc.so.6: version `GLIBC_2.38' not found\n",
            "[PYI-1234:ERROR] Failed to execute script 'backend_server' due to unhandled exception!\n"
        );

        drain_stderr_with_limit_and_capture(
            Cursor::new(sample.as_bytes()),
            log_path.clone(),
            4096,
            Some(Arc::clone(&capture)),
        );

        let excerpt = capture
            .wait_excerpt(Duration::from_millis(50))
            .expect("should capture stderr excerpt");
        assert!(excerpt.contains("GLIBC_2.38"));
        assert!(excerpt.contains("Failed to execute script 'backend_server'"));

        let msg = append_stderr_detail("内置学习引擎在就绪前意外退出", Some(&excerpt));
        assert!(msg.starts_with("内置学习引擎在就绪前意外退出（"));
        assert!(msg.contains("GLIBC_2.38"));
        assert!(msg.contains("logs/backend-stderr.log"));

        assert_eq!(
            append_stderr_detail("内置学习引擎在就绪前意外退出", None),
            "内置学习引擎在就绪前意外退出"
        );
        assert!(format_stderr_excerpt(b"   \n\t\n").is_none());

        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn apply_sse_event_handles_snapshot_state_delta_log_delta_and_legacy_full_state() {
        let mut state = RunState::default();

        // 1. Initial snapshot replaces full state + logs
        let snap_json = serde_json::json!({
            "status": "running",
            "mode": "study",
            "reviewMode": false,
            "shutdownOnComplete": false,
            "shutdown": null,
            "startedAt": 100.0,
            "finishedAt": null,
            "exitCode": null,
            "stage": "初始化",
            "courseIndex": 1,
            "courseTotal": 2,
            "currentCourse": "高数",
            "catalogType": "",
            "currentLesson": "",
            "lessonProgress": 0.0,
            "progressDesc": "",
            "remainingMinutes": null,
            "courseElapsedMin": 0.0,
            "completedLessons": [],
            "needsAttention": "",
            "errorMessage": "",
            "logFilePath": "",
            "logs": [{ "seq": 1, "timestamp": 100.0, "level": "info", "message": "boot" }],
            "logsTruncated": false
        })
        .to_string();
        let out = apply_sse_event(&mut state, "snapshot", &snap_json).unwrap();
        assert!(out.get("__delta").is_none());
        assert_eq!(state.status, "running");
        assert_eq!(state.logs.len(), 1);

        // 2. Delta state without logs preserves existing logs and emits lightweight __delta="state"
        let state_delta_json = serde_json::json!({
            "status": "running",
            "mode": "study",
            "reviewMode": false,
            "shutdownOnComplete": false,
            "shutdown": null,
            "startedAt": 100.0,
            "finishedAt": null,
            "exitCode": null,
            "stage": "播放视频",
            "courseIndex": 1,
            "courseTotal": 2,
            "currentCourse": "高数",
            "catalogType": "共享课",
            "currentLesson": "1.1 极限",
            "lessonProgress": 55.0,
            "progressDesc": "当前进度",
            "remainingMinutes": 8.0,
            "courseElapsedMin": 2.0,
            "completedLessons": [],
            "needsAttention": "",
            "errorMessage": "",
            "logFilePath": "",
            "logsTruncated": false
        })
        .to_string();
        let delta_out = apply_sse_event(&mut state, "state", &state_delta_json).unwrap();
        assert_eq!(
            delta_out.get("__delta").and_then(|v| v.as_str()),
            Some("state")
        );
        assert!(delta_out.get("logs").is_none());
        assert_eq!(state.lesson_progress, 55.0);
        assert_eq!(state.logs.len(), 1);

        // 3. Log delta appends deduplicated entries and emits __delta="log"
        let log_delta_json = serde_json::json!({
            "entries": [
                { "seq": 1, "timestamp": 100.0, "level": "info", "message": "dup" },
                { "seq": 2, "timestamp": 101.0, "level": "info", "message": "playing" }
            ],
            "logsTruncated": false
        })
        .to_string();
        let log_out = apply_sse_event(&mut state, "log", &log_delta_json).unwrap();
        assert_eq!(log_out.get("__delta").and_then(|v| v.as_str()), Some("log"));
        assert_eq!(log_out["entries"].as_array().unwrap().len(), 1);
        assert_eq!(state.logs.len(), 2);
        assert_eq!(state.logs[1].message, "playing");

        // 4. Legacy full `event: state` with `logs` array still works seamlessly
        let legacy_full = serde_json::json!({
            "status": "completed",
            "mode": "study",
            "reviewMode": false,
            "shutdownOnComplete": false,
            "shutdown": null,
            "startedAt": 100.0,
            "finishedAt": 200.0,
            "exitCode": 0,
            "stage": "已结束",
            "courseIndex": 2,
            "courseTotal": 2,
            "currentCourse": "高数",
            "catalogType": "共享课",
            "currentLesson": "1.1 极限",
            "lessonProgress": 100.0,
            "progressDesc": "",
            "remainingMinutes": 0.0,
            "courseElapsedMin": 10.0,
            "completedLessons": [],
            "needsAttention": "",
            "errorMessage": "",
            "logFilePath": "",
            "logs": [{ "seq": 9, "timestamp": 200.0, "level": "info", "message": "done" }],
            "logsTruncated": false
        })
        .to_string();
        let legacy_out = apply_sse_event(&mut state, "state", &legacy_full).unwrap();
        assert!(legacy_out.get("__delta").is_none());
        assert_eq!(state.status, "completed");
        assert_eq!(state.logs.len(), 1);
        assert_eq!(state.logs[0].seq, 9);
    }

    #[test]
    fn stale_start_snapshot_does_not_overwrite_newer_sse_state_or_logs() {
        let mut current = RunState {
            run_id: 3,
            revision: 5,
            status: "running".to_string(),
            started_at: Some(100.0),
            logs: vec![
                LogEntry {
                    seq: 1,
                    timestamp: 100.0,
                    level: "info".to_string(),
                    message: "boot".to_string(),
                },
                LogEntry {
                    seq: 2,
                    timestamp: 101.0,
                    level: "info".to_string(),
                    message: "course".to_string(),
                },
            ],
            ..Default::default()
        };

        // Stale HTTP start_task response (same run_id, lower revision & seq=1) must be ignored
        let stale = RunState {
            run_id: 3,
            revision: 1,
            status: "running".to_string(),
            started_at: Some(100.0),
            logs: vec![LogEntry {
                seq: 1,
                timestamp: 100.0,
                level: "info".to_string(),
                message: "boot".to_string(),
            }],
            ..Default::default()
        };
        assert!(is_stale_state_snapshot(&current, &stale));

        // Duplicate log delta without new truncation must not emit an empty frame
        let dup_log = serde_json::json!({
            "runId": 3,
            "revision": 5,
            "entries": [{ "seq": 2, "timestamp": 101.0, "level": "info", "message": "dup" }],
            "logsTruncated": false
        })
        .to_string();
        assert!(apply_sse_event(&mut current, "log", &dup_log).is_none());

        // New run_id=4 snapshot must NOT be treated as stale
        let mut next_run = stale.clone();
        next_run.run_id = 4;
        next_run.revision = 6;
        assert!(!is_stale_state_snapshot(&current, &next_run));

        // If a newer run's log delta arrives before its snapshot, old logs and revision must reset
        let next_run_log = serde_json::json!({
            "runId": 4,
            "revision": 1,
            "entries": [{ "seq": 1, "timestamp": 200.0, "level": "info", "message": "new run boot" }],
            "logsTruncated": false
        })
        .to_string();
        let rolled = apply_sse_event(&mut current, "log", &next_run_log)
            .expect("new run log delta should reset logs and emit");
        assert_eq!(current.run_id, 4);
        assert_eq!(current.revision, 1);
        assert_eq!(current.logs.len(), 1);
        assert_eq!(current.logs[0].seq, 1);
        assert_eq!(current.logs[0].message, "new run boot");
        assert_eq!(rolled["entries"].as_array().unwrap().len(), 1);
    }

    #[test]
    fn apply_sse_event_preserves_critical_failure_fields() {
        let mut state = RunState::default();
        assert!(!state.critical_failure);
        assert!(state.critical_failure_reason.is_empty());

        let delta_json = serde_json::json!({
            "runId": 2,
            "revision": 3,
            "status": "completed",
            "mode": "study",
            "reviewMode": false,
            "shutdownOnComplete": false,
            "shutdown": null,
            "startedAt": 100.0,
            "finishedAt": 200.0,
            "exitCode": 0,
            "stage": "已结束",
            "courseIndex": 1,
            "courseTotal": 1,
            "currentCourse": "高等数学",
            "catalogType": "shared",
            "currentLesson": "期末考试",
            "lessonProgress": 100.0,
            "progressDesc": "",
            "remainingMinutes": 0.0,
            "courseElapsedMin": 5.0,
            "completedLessons": [],
            "needsAttention": "",
            "criticalFailure": true,
            "criticalFailureReason": "知到考试失败: 图片题未配置视觉模型",
            "errorMessage": "",
            "logFilePath": "",
            "logsTruncated": false
        })
        .to_string();

        let emitted = apply_sse_event(&mut state, "state", &delta_json)
            .expect("state delta with criticalFailure should emit");
        assert!(state.critical_failure);
        assert_eq!(
            state.critical_failure_reason,
            "知到考试失败: 图片题未配置视觉模型"
        );
        assert_eq!(
            emitted.get("criticalFailure").and_then(|v| v.as_bool()),
            Some(true)
        );
        assert_eq!(
            emitted
                .get("criticalFailureReason")
                .and_then(|v| v.as_str()),
            Some("知到考试失败: 图片题未配置视觉模型")
        );

        let snap_json = serde_json::to_string(&state).unwrap();
        let mut restored = RunState::default();
        let snap_out = apply_sse_event(&mut restored, "snapshot", &snap_json)
            .expect("snapshot with criticalFailure should deserialize and emit");
        assert!(restored.critical_failure);
        assert_eq!(
            restored.critical_failure_reason,
            "知到考试失败: 图片题未配置视觉模型"
        );
        assert_eq!(
            snap_out.get("criticalFailure").and_then(|v| v.as_bool()),
            Some(true)
        );
    }

    #[test]
    fn shutdown_sets_flag_and_wakes_immediately_when_not_started() {
        let mgr = BackendManager::new();
        let start = Instant::now();
        mgr.shutdown();
        assert!(start.elapsed() < Duration::from_secs(1));
        assert!(lock_unpoisoned(&mgr.inner).shutting_down);
    }
}
