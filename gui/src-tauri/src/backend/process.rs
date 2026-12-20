use super::types::lock_unpoisoned;
use crate::process_tree::{configure_hidden_command, prepare_process_tree_command, Job};
use crate::runtime::{AppPaths, BackendLaunchSpec};
use std::collections::hash_map::RandomState;
use std::fs::OpenOptions;
use std::hash::{BuildHasher, Hasher};
use std::io::{BufRead, BufReader, Read, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStderr, ChildStdin, ChildStdout, Command, Stdio};
use std::sync::mpsc;
use std::sync::{Arc, Condvar, Mutex};
use std::thread;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

pub(super) const MAX_STDERR_BYTES: u64 = 2 * 1024 * 1024;
const STDERR_CAPTURE_MAX_BYTES: usize = 4096;
pub(super) const STDERR_EXCERPT_WAIT: Duration = Duration::from_millis(250);
const STDERR_EXCERPT_MAX_LINES: usize = 4;
const STDERR_EXCERPT_MAX_CHARS: usize = 320;

pub(super) fn build_backend_command(launch: &BackendLaunchSpec, paths: &AppPaths) -> Command {
    let mut cmd = match launch {
        BackendLaunchSpec::FrozenExe(exe) => {
            #[cfg(unix)]
            {
                use std::os::unix::fs::PermissionsExt;
                if let Ok(meta) = std::fs::metadata(exe) {
                    let mode = meta.permissions().mode();
                    if mode & 0o111 == 0 {
                        let mut perms = meta.permissions();
                        perms.set_mode(mode | 0o755);
                        let _ = std::fs::set_permissions(exe, perms);
                    }
                }
            }
            let mut c = Command::new(exe);
            c.current_dir(&paths.data_dir);
            c
        }
        BackendLaunchSpec::PythonScript { python, script } => {
            let mut c = Command::new(python);
            c.arg(script).current_dir(&paths.data_dir);
            c
        }
    };

    cmd.arg("--data-dir")
        .arg(&paths.data_dir)
        .arg("--resources-dir")
        .arg(&paths.resources_dir)
        .arg("--host")
        .arg("127.0.0.1")
        .arg("--port")
        .arg("0")
        .arg("--auth-stdin")
        .env("PYTHONUNBUFFERED", "1")
        .env("PYTHONIOENCODING", "utf-8")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    configure_hidden_command(&mut cmd);
    prepare_process_tree_command(&mut cmd);
    cmd
}

pub(super) fn send_auth_handshake(
    stdin_stream: &mut ChildStdin,
    token: &str,
) -> Result<(), String> {
    let handshake_payload = serde_json::json!({ "authToken": token }).to_string();
    writeln!(stdin_stream, "{handshake_payload}")
        .and_then(|_| stdin_stream.flush())
        .map_err(|e| format!("向内置学习引擎传递认证令牌失败: {e}"))
}

pub(super) fn spawn_stderr_drain(
    stderr: Option<ChildStderr>,
    data_dir: &Path,
) -> Arc<StderrCapture> {
    // 后台持续排空 stderr 并追加/轮转落盘到 logs/backend-stderr.log，避免管道满阻塞；
    // 同时在内存中保留末尾片段，便于启动失败时直接附带真实报错。
    let stderr_capture = Arc::new(StderrCapture::new());
    if let Some(err_stream) = stderr {
        let log_path = data_dir.join("logs").join("backend-stderr.log");
        let capture_ref = Arc::clone(&stderr_capture);
        thread::spawn(move || {
            drain_stderr_with_limit_and_capture(
                err_stream,
                log_path,
                MAX_STDERR_BYTES,
                Some(capture_ref),
            );
        });
    } else {
        stderr_capture.mark_eof();
    }
    stderr_capture
}

pub(super) fn spawn_stdout_handshake_reader(
    out_stream: ChildStdout,
) -> mpsc::Receiver<Result<String, String>> {
    // 在独立线程读取单行握手 JSON，主线程带超时等待
    let (tx, rx) = mpsc::channel::<Result<String, String>>();
    thread::spawn(move || {
        let mut reader = BufReader::new(out_stream);
        let mut line = String::new();
        match reader.read_line(&mut line) {
            Ok(0) => {
                let _ = tx.send(Err("内置学习引擎在就绪前意外退出".to_string()));
            }
            Ok(_) => {
                let _ = tx.send(Ok(line));
                // 继续排空后续可能的 stdout 字节，避免阻塞子进程
                let mut sink = [0u8; 1024];
                while matches!(reader.read(&mut sink), Ok(n) if n > 0) {}
            }
            Err(e) => {
                let _ = tx.send(Err(format!("读取内置学习引擎握手失败: {e}")));
            }
        }
    });
    rx
}

pub(super) fn reap_backend_process(
    mut child: Option<Child>,
    stdin: Option<ChildStdin>,
    job: Option<Arc<Job>>,
    grace_wait: Duration,
) {
    // 关闭 stdin 触发优雅退出
    drop(stdin);

    if let Some(ref mut c) = child {
        let deadline = Instant::now() + grace_wait;
        loop {
            match c.try_wait() {
                Ok(Some(_)) => break,
                Ok(None) if Instant::now() < deadline => {
                    thread::sleep(Duration::from_millis(50));
                }
                _ => break,
            }
        }
    }

    // 兜底：彻底销毁 Job Object / 进程组下的整棵进程树（含 Playwright 浏览器）
    if let Some(j) = job {
        j.terminate_with_child(child.as_mut());
    }
    if let Some(mut c) = child {
        let _ = c.kill();
        let _ = c.wait();
    }
}

fn rotate_stderr_log(log_path: &Path) -> bool {
    let mut rotated = log_path.as_os_str().to_os_string();
    rotated.push(".1");
    let rotated_path = PathBuf::from(rotated);
    let _ = std::fs::remove_file(&rotated_path);
    std::fs::rename(log_path, &rotated_path).is_ok()
}

fn open_stderr_append(log_path: &Path) -> Option<(std::fs::File, u64)> {
    let file = OpenOptions::new()
        .create(true)
        .append(true)
        .open(log_path)
        .ok()?;
    let size = file.metadata().map(|m| m.len()).unwrap_or(0);
    Some((file, size))
}

struct StderrCaptureState {
    buf: Vec<u8>,
    eof: bool,
}

pub(super) struct StderrCapture {
    state: Mutex<StderrCaptureState>,
    cvar: Condvar,
}

impl StderrCapture {
    pub(super) fn new() -> Self {
        Self {
            state: Mutex::new(StderrCaptureState {
                buf: Vec::new(),
                eof: false,
            }),
            cvar: Condvar::new(),
        }
    }

    pub(super) fn push(&self, chunk: &[u8]) {
        if chunk.is_empty() {
            return;
        }
        let mut guard = lock_unpoisoned(&self.state);
        if chunk.len() >= STDERR_CAPTURE_MAX_BYTES {
            guard.buf.clear();
            guard
                .buf
                .extend_from_slice(&chunk[chunk.len() - STDERR_CAPTURE_MAX_BYTES..]);
            return;
        }
        guard.buf.extend_from_slice(chunk);
        if guard.buf.len() > STDERR_CAPTURE_MAX_BYTES {
            let overflow = guard.buf.len() - STDERR_CAPTURE_MAX_BYTES;
            guard.buf.drain(0..overflow);
        }
    }

    pub(super) fn mark_eof(&self) {
        let mut guard = lock_unpoisoned(&self.state);
        guard.eof = true;
        self.cvar.notify_all();
    }

    pub(super) fn wait_excerpt(&self, timeout: Duration) -> Option<String> {
        let deadline = Instant::now() + timeout;
        let mut guard = lock_unpoisoned(&self.state);
        while !guard.eof {
            let remaining = deadline.saturating_duration_since(Instant::now());
            if remaining.is_zero() {
                break;
            }
            let (next_guard, _) = self
                .cvar
                .wait_timeout(guard, remaining)
                .unwrap_or_else(|e| e.into_inner());
            guard = next_guard;
        }
        format_stderr_excerpt(&guard.buf)
    }
}

pub(super) fn format_stderr_excerpt(bytes: &[u8]) -> Option<String> {
    if bytes.is_empty() {
        return None;
    }
    let text = String::from_utf8_lossy(bytes);
    let non_empty: Vec<&str> = text
        .lines()
        .map(str::trim)
        .filter(|line| !line.is_empty())
        .collect();
    if non_empty.is_empty() {
        return None;
    }
    let start = non_empty.len().saturating_sub(STDERR_EXCERPT_MAX_LINES);
    let joined = non_empty[start..].join(" | ");
    let char_count = joined.chars().count();
    if char_count <= STDERR_EXCERPT_MAX_CHARS {
        return Some(joined);
    }
    let skip = char_count - STDERR_EXCERPT_MAX_CHARS;
    let tail: String = joined.chars().skip(skip).collect();
    Some(format!("...{tail}"))
}

pub(super) fn append_stderr_detail(base: &str, excerpt: Option<&str>) -> String {
    match excerpt.map(str::trim).filter(|s| !s.is_empty()) {
        Some(detail) => format!("{base}（{detail}；详见 logs/backend-stderr.log）"),
        None => base.to_string(),
    }
}

#[cfg(test)]
pub(super) fn drain_stderr_with_limit<R: Read>(reader: R, log_path: PathBuf, max_bytes: u64) {
    drain_stderr_with_limit_and_capture(reader, log_path, max_bytes, None);
}

pub(super) fn drain_stderr_with_limit_and_capture<R: Read>(
    mut reader: R,
    log_path: PathBuf,
    max_bytes: u64,
    capture: Option<Arc<StderrCapture>>,
) {
    if let Some(parent) = log_path.parent() {
        let _ = std::fs::create_dir_all(parent);
    }
    let (mut file, mut written) = match open_stderr_append(&log_path) {
        Some((f, len)) => (Some(f), len),
        None => (None, 0),
    };
    let mut next_rotate_at = max_bytes;
    let mut buf = [0u8; 4096];
    loop {
        match reader.read(&mut buf) {
            Ok(0) | Err(_) => break,
            Ok(n) => {
                if let Some(ref cap) = capture {
                    cap.push(&buf[..n]);
                }
                if max_bytes > 0 && written + n as u64 > next_rotate_at {
                    // 释放当前句柄后轮转到 .1 并重新打开
                    drop(file.take());
                    let rotated = rotate_stderr_log(&log_path);
                    match open_stderr_append(&log_path) {
                        Some((f, len)) => {
                            file = Some(f);
                            written = len;
                            // 若 Windows 下因文件被其他进程短暂占用导致 rename 失败，退避下一次轮转阈值避免每 chunk 死循环重开
                            next_rotate_at = if rotated {
                                max_bytes
                            } else {
                                len.saturating_add((max_bytes / 4).max(4096))
                            };
                        }
                        None => {
                            file = None;
                            written = 0;
                            next_rotate_at = max_bytes;
                        }
                    }
                }
                if let Some(ref mut f) = file {
                    if f.write_all(&buf[..n]).is_ok() {
                        let _ = f.flush();
                        written += n as u64;
                    }
                }
            }
        }
    }
    if let Some(ref cap) = capture {
        cap.mark_eof();
    }
}

pub(super) fn generate_token() -> String {
    let mut bytes = [0u8; 32];
    if getrandom::fill(&mut bytes).is_ok() {
        let mut out = String::with_capacity(64);
        for b in bytes {
            out.push_str(&format!("{b:02x}"));
        }
        return out;
    }
    // 极端情况下 OS CSPRNG 不可用时的保底回退
    let mut out = String::with_capacity(64);
    for salt in 0u64..4 {
        let mut h = RandomState::new().build_hasher();
        h.write_u64(salt);
        h.write_u32(std::process::id());
        if let Ok(d) = SystemTime::now().duration_since(UNIX_EPOCH) {
            h.write_u128(d.as_nanos());
        }
        out.push_str(&format!("{:016x}", h.finish()));
    }
    out
}
