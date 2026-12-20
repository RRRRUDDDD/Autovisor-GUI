use super::process::{
    append_stderr_detail, build_backend_command, generate_token, reap_backend_process,
    send_auth_handshake, spawn_stderr_drain, spawn_stdout_handshake_reader, StderrCapture,
    STDERR_EXCERPT_WAIT,
};
use super::sse::run_sse_loop_async;
use super::types::{emit_to_app, lock_unpoisoned, BackendStatusSnapshot, HandshakePayload};
use super::BackendManager;
use crate::error::AppError;
use crate::process_tree::Job;
use crate::runtime::{resolve_app_paths, AppPaths, BackendLaunchSpec};
use std::sync::mpsc;
use std::sync::Arc;
use std::thread;
use std::time::{Duration, Instant};
use tauri::AppHandle;

const HANDSHAKE_TIMEOUT: Duration = Duration::from_secs(25);
const READY_WAIT_TIMEOUT: Duration = Duration::from_secs(20);

enum SpawnClaim {
    AlreadyReady(u16, String),
    Started(u64),
}

struct SpawnedHandshakeChannels {
    stderr_capture: Arc<StderrCapture>,
    stdout_rx: mpsc::Receiver<Result<String, String>>,
}

impl BackendManager {
    /// 在后台线程中无感拉起内置后端并建立 SSE 状态订阅。
    pub fn start_async(self: &Arc<Self>, app: AppHandle) {
        let this = Arc::clone(self);
        thread::spawn(move || {
            let _ = this.spawn_and_connect(Some(app));
        });
    }

    /// 重启内置后端（用于异常自愈或用户手动刷新服务）。
    pub fn restart(self: &Arc<Self>, app: AppHandle) -> Result<BackendStatusSnapshot, String> {
        let (startup_stdin, startup_job) = {
            let mut guard = lock_unpoisoned(&self.inner);
            if guard.shutting_down {
                return Err("程序正在退出".to_string());
            }
            // 先递增代际并中断可能卡在握手期的旧进程，避免获取 lifecycle_lock 阻塞 25s
            guard.generation += 1;
            guard.phase = "starting".to_string();
            guard.port = None;
            self.ready_cvar.notify_all();
            (guard.child_stdin.take(), guard.job.clone())
        };
        drop(startup_stdin);
        if let Some(job) = startup_job {
            job.terminate();
        }

        let _lifecycle = lock_unpoisoned(&self.lifecycle_lock);
        self.terminate_current_process_locked(false);
        self.spawn_and_connect_locked(Some(app))?;
        Ok(self.status())
    }

    fn spawn_and_connect(&self, app: Option<AppHandle>) -> Result<(u16, String), String> {
        let _lifecycle = lock_unpoisoned(&self.lifecycle_lock);
        self.spawn_and_connect_locked(app)
    }

    fn claim_spawn_generation(
        &self,
        token: &str,
        app: Option<&AppHandle>,
    ) -> Result<SpawnClaim, String> {
        let generation = {
            let mut guard = lock_unpoisoned(&self.inner);
            if guard.shutting_down {
                return Err("程序正在退出".to_string());
            }
            if guard.phase == "ready" {
                if let Some(p) = guard.port {
                    return Ok(SpawnClaim::AlreadyReady(p, guard.token.clone()));
                }
            }
            guard.generation += 1;
            guard.phase = "starting".to_string();
            guard.error.clear();
            guard.port = None;
            guard.token = token.to_string();
            guard.generation
        };
        self.emit_status(app);
        Ok(SpawnClaim::Started(generation))
    }

    fn spawn_process_and_handshake(
        &self,
        generation: u64,
        launch: &BackendLaunchSpec,
        paths: &AppPaths,
        token: &str,
        job: &Arc<Job>,
        app: Option<&AppHandle>,
    ) -> Result<SpawnedHandshakeChannels, String> {
        let mut cmd = build_backend_command(launch, paths);
        let mut child = match cmd.spawn() {
            Ok(c) => c,
            Err(e) => {
                let msg = format!("启动内置学习引擎失败: {e}");
                self.set_failed_for_generation(Some(generation), &msg, app);
                return Err(msg);
            }
        };

        if let Err(e) = job.assign(child.id()) {
            let _ = child.kill();
            let _ = child.wait();
            let msg = format!("绑定内置学习引擎进程树失败: {e}");
            self.set_failed_for_generation(Some(generation), &msg, app);
            return Err(msg);
        }

        let mut stdin = child.stdin.take();
        if let Some(ref mut stdin_stream) = stdin {
            if let Err(msg) = send_auth_handshake(stdin_stream, token) {
                drop(stdin);
                job.terminate_with_child(Some(&mut child));
                let _ = child.kill();
                let _ = child.wait();
                self.set_failed_for_generation(Some(generation), &msg, app);
                return Err(msg);
            }
        } else {
            let msg = "无法获取内置学习引擎输入管道".to_string();
            job.terminate_with_child(Some(&mut child));
            let _ = child.kill();
            let _ = child.wait();
            self.set_failed_for_generation(Some(generation), &msg, app);
            return Err(msg);
        }

        let stdout = child.stdout.take();
        let stderr = child.stderr.take();
        let stderr_capture = spawn_stderr_drain(stderr, &paths.data_dir);

        let Some(out_stream) = stdout else {
            let msg = "无法获取内置学习引擎输出管道".to_string();
            job.terminate_with_child(Some(&mut child));
            let _ = child.kill();
            let _ = child.wait();
            self.set_failed_for_generation(Some(generation), &msg, app);
            return Err(msg);
        };
        let stdout_rx = spawn_stdout_handshake_reader(out_stream);

        {
            let mut guard = lock_unpoisoned(&self.inner);
            if guard.generation != generation || guard.shutting_down {
                drop(guard);
                drop(stdin);
                job.terminate_with_child(Some(&mut child));
                let _ = child.kill();
                let _ = child.wait();
                return Err("内置学习引擎状态已变更".to_string());
            }
            guard.child = Some(child);
            guard.child_stdin = stdin;
            guard.job = Some(Arc::clone(job));
        }

        Ok(SpawnedHandshakeChannels {
            stderr_capture,
            stdout_rx,
        })
    }

    fn wait_and_parse_handshake(
        &self,
        generation: u64,
        rx: mpsc::Receiver<Result<String, String>>,
        stderr_capture: &StderrCapture,
        app: Option<&AppHandle>,
    ) -> Result<HandshakePayload, String> {
        let handshake_deadline = Instant::now() + HANDSHAKE_TIMEOUT;
        let line = loop {
            {
                let guard = lock_unpoisoned(&self.inner);
                if guard.shutting_down {
                    drop(guard);
                    self.terminate_for_generation_locked(generation, true);
                    return Err("程序正在退出".to_string());
                }
                if guard.generation != generation {
                    return Err("内置学习引擎正在重启".to_string());
                }
            }
            let remaining = handshake_deadline.saturating_duration_since(Instant::now());
            if remaining.is_zero() {
                self.terminate_for_generation_locked(generation, false);
                let msg = append_stderr_detail(
                    "内置学习引擎启动超时，请检查杀毒软件是否拦截。",
                    stderr_capture.wait_excerpt(STDERR_EXCERPT_WAIT).as_deref(),
                );
                self.set_failed_for_generation(Some(generation), &msg, app);
                return Err(msg);
            }
            let slice = remaining.min(Duration::from_millis(100));
            match rx.recv_timeout(slice) {
                Ok(Ok(l)) => break l,
                Ok(Err(e)) => {
                    {
                        let guard = lock_unpoisoned(&self.inner);
                        if guard.shutting_down {
                            drop(guard);
                            self.terminate_for_generation_locked(generation, true);
                            return Err("程序正在退出".to_string());
                        }
                        if guard.generation != generation {
                            return Err("内置学习引擎正在重启".to_string());
                        }
                    }
                    self.terminate_for_generation_locked(generation, false);
                    let msg = append_stderr_detail(
                        &e,
                        stderr_capture.wait_excerpt(STDERR_EXCERPT_WAIT).as_deref(),
                    );
                    self.set_failed_for_generation(Some(generation), &msg, app);
                    return Err(msg);
                }
                Err(mpsc::RecvTimeoutError::Timeout) => continue,
                Err(mpsc::RecvTimeoutError::Disconnected) => {
                    {
                        let guard = lock_unpoisoned(&self.inner);
                        if guard.shutting_down {
                            drop(guard);
                            self.terminate_for_generation_locked(generation, true);
                            return Err("程序正在退出".to_string());
                        }
                        if guard.generation != generation {
                            return Err("内置学习引擎正在重启".to_string());
                        }
                    }
                    self.terminate_for_generation_locked(generation, false);
                    let msg = append_stderr_detail(
                        "内置学习引擎在完成握手前已退出",
                        stderr_capture.wait_excerpt(STDERR_EXCERPT_WAIT).as_deref(),
                    );
                    self.set_failed_for_generation(Some(generation), &msg, app);
                    return Err(msg);
                }
            }
        };

        match serde_json::from_str::<HandshakePayload>(line.trim()) {
            Ok(h) if h.event == "autovisor-backend-ready" && h.version == 1 && h.port > 0 => Ok(h),
            Ok(_) => {
                self.terminate_for_generation_locked(generation, false);
                let msg = append_stderr_detail(
                    "内置学习引擎握手协议不匹配",
                    stderr_capture.wait_excerpt(STDERR_EXCERPT_WAIT).as_deref(),
                );
                self.set_failed_for_generation(Some(generation), &msg, app);
                Err(msg)
            }
            Err(e) => {
                self.terminate_for_generation_locked(generation, false);
                let base = format!("解析内置学习引擎握手失败: {e}");
                let msg = append_stderr_detail(
                    &base,
                    stderr_capture.wait_excerpt(STDERR_EXCERPT_WAIT).as_deref(),
                );
                self.set_failed_for_generation(Some(generation), &msg, app);
                Err(msg)
            }
        }
    }

    fn verify_backend_health(
        &self,
        generation: u64,
        port: u16,
        token: &str,
        stderr_capture: &StderrCapture,
        app: Option<&AppHandle>,
    ) -> Result<(), String> {
        let health_url = format!("http://127.0.0.1:{port}/api/health");
        let health_ok = self
            .api_client
            .get(&health_url)
            .header("X-Autovisor-Token", token)
            .send()
            .map(|r| r.status().is_success())
            .unwrap_or(false);

        if !health_ok {
            self.terminate_for_generation_locked(generation, false);
            let msg = append_stderr_detail(
                "内置学习引擎健康检查失败",
                stderr_capture.wait_excerpt(STDERR_EXCERPT_WAIT).as_deref(),
            );
            self.set_failed_for_generation(Some(generation), &msg, app);
            return Err(msg);
        }
        Ok(())
    }

    fn activate_ready_and_start_sse(
        &self,
        generation: u64,
        handshake: HandshakePayload,
        token: String,
        app: Option<AppHandle>,
    ) -> Result<(u16, String), String> {
        {
            let mut guard = lock_unpoisoned(&self.inner);
            if guard.generation != generation || guard.shutting_down {
                drop(guard);
                self.terminate_for_generation_locked(generation, false);
                return Err("内置学习引擎状态已变更".to_string());
            }
            guard.phase = "ready".to_string();
            guard.error.clear();
            guard.port = Some(handshake.port);
            if !handshake.app_version.is_empty() {
                guard.backend_version = handshake.app_version;
            }
            self.ready_cvar.notify_all();
        }
        self.emit_status(app.as_ref());

        // 建立异步 SSE 实时状态长连接（复用 async_api_client，无需额外阻塞客户端/OS 线程）
        let inner_ref = Arc::clone(&self.inner);
        let cvar_ref = Arc::clone(&self.ready_cvar);
        let sse_client = self.async_api_client.clone();
        let port = handshake.port;
        let sse_token = token.clone();
        tauri::async_runtime::spawn(async move {
            run_sse_loop_async(
                inner_ref, cvar_ref, sse_client, generation, port, sse_token, app,
            )
            .await;
        });

        Ok((handshake.port, token))
    }

    fn spawn_and_connect_locked(&self, app: Option<AppHandle>) -> Result<(u16, String), String> {
        let paths = resolve_app_paths();
        let launch = match paths.backend_launch {
            Some(ref spec) => spec,
            None => {
                let msg = "未找到内置学习引擎组件（runtime/autovisor-backend.exe），请重新解压完整程序包。".to_string();
                self.set_failed_for_generation(None, &msg, app.as_ref());
                return Err(msg);
            }
        };

        let token = generate_token();
        let job = match Job::create() {
            Ok(j) => Arc::new(j),
            Err(e) => {
                self.set_failed_for_generation(None, &e, app.as_ref());
                return Err(e);
            }
        };

        let generation = match self.claim_spawn_generation(&token, app.as_ref())? {
            SpawnClaim::AlreadyReady(port, existing_token) => return Ok((port, existing_token)),
            SpawnClaim::Started(gen_id) => gen_id,
        };

        let channels = self.spawn_process_and_handshake(
            generation,
            launch,
            paths,
            &token,
            &job,
            app.as_ref(),
        )?;

        let handshake = self.wait_and_parse_handshake(
            generation,
            channels.stdout_rx,
            &channels.stderr_capture,
            app.as_ref(),
        )?;

        self.verify_backend_health(
            generation,
            handshake.port,
            &token,
            &channels.stderr_capture,
            app.as_ref(),
        )?;

        self.activate_ready_and_start_sse(generation, handshake, token, app)
    }

    pub(super) fn wait_for_ready_or_needs_spawn(
        &self,
        timeout: Duration,
    ) -> Result<Option<(u16, String)>, String> {
        let deadline = Instant::now() + timeout;
        let mut guard = lock_unpoisoned(&self.inner);
        loop {
            if guard.shutting_down {
                return Err("程序正在退出".to_string());
            }
            if guard.phase == "ready" {
                if let Some(p) = guard.port {
                    return Ok(Some((p, guard.token.clone())));
                }
            }
            if guard.phase == "failed" || guard.phase == "stopped" {
                return Ok(None);
            }

            let now = Instant::now();
            if now >= deadline {
                let msg = if guard.error.is_empty() {
                    "等待内置学习引擎就绪超时，请稍后重试".to_string()
                } else {
                    guard.error.clone()
                };
                return Err(msg);
            }

            let remaining = deadline.saturating_duration_since(now);
            let (next_guard, _) = self
                .ready_cvar
                .wait_timeout(guard, remaining)
                .unwrap_or_else(|e| e.into_inner());
            guard = next_guard;
        }
    }

    pub(super) fn ensure_ready(&self, app: Option<&AppHandle>) -> Result<(u16, String), String> {
        match self.wait_for_ready_or_needs_spawn(READY_WAIT_TIMEOUT)? {
            Some(ready) => Ok(ready),
            None => self.spawn_and_connect(app.cloned()),
        }
    }

    pub(super) async fn ensure_ready_async(
        self: &Arc<Self>,
        app: Option<&AppHandle>,
    ) -> Result<(u16, String), AppError> {
        {
            let guard = lock_unpoisoned(&self.inner);
            if guard.shutting_down {
                return Err(AppError::backend("程序正在退出"));
            }
            if guard.phase == "ready" {
                if let Some(p) = guard.port {
                    return Ok((p, guard.token.clone()));
                }
            }
        }
        let this = Arc::clone(self);
        let app_owned = app.cloned();
        tauri::async_runtime::spawn_blocking(move || this.ensure_ready(app_owned.as_ref()))
            .await
            .map_err(|e| AppError::backend(format!("等待内置学习引擎异常: {e}")))?
            .map_err(AppError::backend)
    }

    pub fn shutdown(&self) {
        let (target, startup_stdin, startup_job) = {
            let mut guard = lock_unpoisoned(&self.inner);
            guard.shutting_down = true;
            guard.phase = "stopping".to_string();
            self.ready_cvar.notify_all();
            let target = guard.port.map(|p| (p, guard.token.clone()));
            // 若后端尚在启动握手期（port 未就绪），先立即释放 stdin 并终止启动中的进程树，
            // 避免下方获取 lifecycle_lock 被 spawn_and_connect_locked 阻塞长达 25s。
            let (stdin, job) = if target.is_none() {
                (guard.child_stdin.take(), guard.job.clone())
            } else {
                (None, None)
            };
            (target, stdin, job)
        };
        drop(startup_stdin);
        if let Some(job) = startup_job {
            job.terminate();
        }

        // 1. 尝试通过 HTTP 通知优雅关闭
        if let Some((port, token)) = target {
            let url = format!("http://127.0.0.1:{port}/api/shutdown");
            let _ = self
                .api_client
                .post(&url)
                .header("X-Autovisor-Token", &token)
                .timeout(Duration::from_secs(2))
                .json(&serde_json::json!({}))
                .send();
        }

        // 2. 关闭 stdin 管道（触发 stdin-watchdog）并等待优雅退出，超时由 Job 兜底强杀
        self.terminate_current_process(true);
    }

    pub(super) fn terminate_current_process(&self, mark_stopped: bool) {
        let _lifecycle = lock_unpoisoned(&self.lifecycle_lock);
        self.terminate_current_process_locked(mark_stopped);
    }

    fn terminate_current_process_locked(&self, mark_stopped: bool) {
        let (child, stdin, job) = {
            let mut guard = lock_unpoisoned(&self.inner);
            guard.port = None;
            if mark_stopped || !guard.shutting_down {
                guard.phase = "stopped".to_string();
            }
            self.ready_cvar.notify_all();
            (
                guard.child.take(),
                guard.child_stdin.take(),
                guard.job.take(),
            )
        };
        reap_backend_process(child, stdin, job, Duration::from_secs(3));
    }

    fn terminate_for_generation_locked(&self, generation: u64, mark_stopped: bool) {
        let taken = {
            let mut guard = lock_unpoisoned(&self.inner);
            if guard.generation != generation {
                return;
            }
            guard.port = None;
            if mark_stopped || !guard.shutting_down {
                guard.phase = "stopped".to_string();
            }
            self.ready_cvar.notify_all();
            (
                guard.child.take(),
                guard.child_stdin.take(),
                guard.job.take(),
            )
        };
        reap_backend_process(taken.0, taken.1, taken.2, Duration::from_secs(3));
    }

    pub(super) fn mark_failed_for_generation(
        &self,
        generation: Option<u64>,
        message: &str,
    ) -> bool {
        let mut guard = lock_unpoisoned(&self.inner);
        if guard.shutting_down {
            return false;
        }
        if let Some(gen_id) = generation {
            if guard.generation != gen_id {
                return false;
            }
        }
        guard.phase = "failed".to_string();
        guard.error = message.to_string();
        guard.port = None;
        self.ready_cvar.notify_all();
        true
    }

    fn set_failed_for_generation(
        &self,
        generation: Option<u64>,
        message: &str,
        app: Option<&AppHandle>,
    ) {
        if self.mark_failed_for_generation(generation, message) {
            self.emit_status(app);
        }
    }

    fn emit_status(&self, app: Option<&AppHandle>) {
        emit_to_app(app, "autovisor-backend-status", &self.status());
    }
}
