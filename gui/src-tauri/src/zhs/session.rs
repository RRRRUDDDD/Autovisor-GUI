use super::cookies::{now_epoch_secs, save_cookies_atomic, PlaywrightCookie};
use crate::backend::lock_unpoisoned;
use crate::browser_detect::{detect_installed_browsers, resolve_browser_choice};
use crate::config::{
    load_config_from_dir, merge_discovered_courses, save_config_to_dir, AutovisorConfig, CourseItem,
};
use crate::credentials::{self, PHONE_PASSWORD_KEY, STUDENT_PASSWORD_KEY};
use crate::process_tree::Job;
use crate::runtime::{update_prefs, SavedLoginInfo, SessionProfile};
use serde::{Deserialize, Serialize};
use std::path::Path;
use std::process::Child;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use tauri::{AppHandle, Emitter};

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct LoginRequest {
    pub mode: String, // "phone" | "student" | "qrcode" | "cookie"
    #[serde(default)]
    pub username: String,
    #[serde(default)]
    pub school_id: String,
    #[serde(default)]
    pub school_name: String,
    #[serde(default)]
    pub student_id: String,
    #[serde(default)]
    pub password: String,
    #[serde(default)]
    pub browser_exe: String,
    #[serde(default)]
    pub proxy: String,
    #[serde(default)]
    pub remember_credentials: bool,
    #[serde(default)]
    pub use_saved_password: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct LoginStatusEvent {
    pub phase: String,
    pub message: String,
    pub needs_action: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct SessionResult {
    pub profile: SessionProfile,
    pub courses: Vec<CourseItem>,
    pub cookie_count: usize,
}

struct ActiveSession {
    id: u64,
    job: Option<Arc<Job>>,
    cancel_flag: Arc<AtomicBool>,
}

pub struct ZhsSessionManager {
    active_session: Mutex<Option<ActiveSession>>,
    next_session_id: AtomicU64,
}

impl Default for ZhsSessionManager {
    fn default() -> Self {
        Self::new()
    }
}

impl ZhsSessionManager {
    pub fn new() -> Self {
        Self {
            active_session: Mutex::new(None),
            next_session_id: AtomicU64::new(0),
        }
    }

    pub fn cancel(&self) {
        let prev = {
            let mut guard = lock_unpoisoned(&self.active_session);
            guard.take()
        };
        if let Some(sess) = prev {
            sess.cancel_flag.store(true, Ordering::SeqCst);
            if let Some(j) = sess.job {
                j.terminate();
            }
        }
    }

    pub(super) fn start_attempt(&self) -> (u64, Arc<AtomicBool>) {
        let sid = self.next_session_id.fetch_add(1, Ordering::SeqCst) + 1;
        let cancel_flag = Arc::new(AtomicBool::new(false));
        let prev = {
            let mut guard = lock_unpoisoned(&self.active_session);
            guard.replace(ActiveSession {
                id: sid,
                job: None,
                cancel_flag: Arc::clone(&cancel_flag),
            })
        };
        if let Some(old) = prev {
            old.cancel_flag.store(true, Ordering::SeqCst);
            if let Some(j) = old.job {
                j.terminate();
            }
        }
        (sid, cancel_flag)
    }

    pub(crate) fn attach_job(&self, session_id: u64, job: Arc<Job>) -> bool {
        let mut guard = lock_unpoisoned(&self.active_session);
        if let Some(ref mut sess) = *guard {
            if sess.id == session_id && !sess.cancel_flag.load(Ordering::SeqCst) {
                let old_job = sess.job.replace(job);
                drop(guard);
                if let Some(old) = old_job {
                    old.terminate();
                }
                return true;
            }
        }
        drop(guard);
        job.terminate();
        false
    }

    #[cfg(test)]
    pub(super) fn begin(&self, job: Arc<Job>) -> u64 {
        let (sid, _) = self.start_attempt();
        let _ = self.attach_job(sid, job);
        sid
    }

    pub(super) fn finish_with_child(&self, session_id: u64, child: Option<&mut Child>) {
        let job = {
            let mut guard = lock_unpoisoned(&self.active_session);
            if guard.as_ref().map(|s| s.id) == Some(session_id) {
                guard.take().and_then(|s| s.job)
            } else {
                None
            }
        };
        if let Some(j) = job {
            j.terminate_with_child(child);
        } else if let Some(c) = child {
            let _ = c.try_wait();
        }
    }

    #[cfg(test)]
    pub(super) fn finish(&self, session_id: u64) {
        self.finish_with_child(session_id, None);
    }

    #[cfg(test)]
    pub(super) fn active_session_id(&self) -> Option<u64> {
        lock_unpoisoned(&self.active_session).as_ref().map(|s| s.id)
    }
}

pub(super) fn emit_status(app: &AppHandle, phase: &str, message: &str, needs_action: bool) {
    let _ = app.emit(
        "autovisor-login-status",
        &LoginStatusEvent {
            phase: phase.to_string(),
            message: message.to_string(),
            needs_action,
        },
    );
}

pub(super) fn resolve_session_browser(
    base_dir: &Path,
    requested_exe: &str,
    loaded_cfg: Option<&AutovisorConfig>,
) -> Result<(String, String, String), String> {
    let detected = detect_installed_browsers();
    let fallback_cfg;
    let cfg = match loaded_cfg {
        Some(c) => c,
        None => {
            fallback_cfg = load_config_from_dir(base_dir).unwrap_or_default();
            &fallback_cfg
        }
    };
    let preferred_exe = if !requested_exe.trim().is_empty() {
        requested_exe.trim()
    } else {
        cfg.exe_path.trim()
    };
    if let Some((driver, exe_path)) = resolve_browser_choice(&cfg.driver, preferred_exe, &detected)
    {
        let display_name = detected
            .iter()
            .find(|b| b.exe_path.eq_ignore_ascii_case(&exe_path))
            .map(|b| b.name.clone())
            .unwrap_or_else(|| driver.clone());
        return Ok((driver, exe_path, display_name));
    }
    Err(
        "未在当前设备上检测到 Edge / Chrome 等 Chromium 内核浏览器，请先安装 Chrome 或 Edge 后重试"
            .to_string(),
    )
}

pub(super) fn mask_account(raw: &str) -> String {
    let t = raw.trim();
    let chars: Vec<char> = t.chars().collect();
    if chars.len() >= 11 && chars.iter().all(|c| c.is_ascii_digit()) {
        let head: String = chars[..3].iter().collect();
        let tail: String = chars[chars.len() - 4..].iter().collect();
        format!("{head}****{tail}")
    } else {
        t.to_string()
    }
}

pub(super) fn merge_and_save_session_config(
    base_dir: &Path,
    req: &LoginRequest,
    browser_override: Option<(String, String)>,
    discovered_courses: Vec<CourseItem>,
    loaded_cfg: Option<AutovisorConfig>,
) -> Result<AutovisorConfig, String> {
    let mut cfg = match loaded_cfg {
        Some(c) => c,
        None => load_config_from_dir(base_dir)?,
    };
    if let Some((driver, browser_exe)) = browser_override {
        cfg.driver = driver;
        cfg.exe_path = browser_exe;
    }
    match req.mode.as_str() {
        "phone" => {
            cfg.login_mode = "phone".to_string();
            if req.remember_credentials {
                cfg.username = req.username.trim().to_string();
                cfg.password = req.password.clone();
                cfg.school_id.clear();
                cfg.school_name.clear();
                cfg.student_id.clear();
            } else {
                cfg.username.clear();
                cfg.school_id.clear();
                cfg.school_name.clear();
                cfg.student_id.clear();
                cfg.password.clear();
            }
        }
        "student" => {
            cfg.login_mode = "student".to_string();
            if req.remember_credentials {
                cfg.username.clear();
                cfg.school_id = req.school_id.trim().to_string();
                cfg.school_name = req.school_name.trim().to_string();
                cfg.student_id = req.student_id.trim().to_string();
                cfg.password = req.password.clone();
            } else {
                cfg.username.clear();
                cfg.school_id.clear();
                cfg.school_name.clear();
                cfg.student_id.clear();
                cfg.password.clear();
            }
        }
        _ => {}
    }
    if !discovered_courses.is_empty() {
        cfg.courses = merge_discovered_courses(&cfg.courses, discovered_courses);
    }
    save_config_to_dir(base_dir, &cfg)
}

pub(super) struct FinalizeSessionInput<'a> {
    pub req: &'a LoginRequest,
    pub is_cookie_mode: bool,
    pub browser_override: Option<(String, String)>,
    pub cookies: &'a [PlaywrightCookie],
    pub discovered_courses: Vec<CourseItem>,
    pub detected_name: String,
    pub detected_school: String,
    pub loaded_cfg: Option<AutovisorConfig>,
}

fn build_session_profile(
    req: &LoginRequest,
    prev_session: Option<&SessionProfile>,
    is_cookie_mode: bool,
    detected_name: &str,
    detected_school: &str,
) -> SessionProfile {
    let account = if req.mode == "student" && !req.student_id.trim().is_empty() {
        req.student_id.trim().to_string()
    } else if req.mode == "phone" && !req.username.trim().is_empty() {
        mask_account(&req.username)
    } else if is_cookie_mode {
        prev_session.map(|s| s.account.clone()).unwrap_or_default()
    } else {
        String::new()
    };

    let school_name = if !req.school_name.trim().is_empty() {
        req.school_name.trim().to_string()
    } else if !detected_school.is_empty() {
        detected_school.to_string()
    } else if is_cookie_mode {
        prev_session
            .map(|s| s.school_name.clone())
            .unwrap_or_default()
    } else {
        String::new()
    };

    let school_id = if !req.school_id.trim().is_empty() {
        req.school_id.trim().to_string()
    } else if is_cookie_mode {
        prev_session
            .map(|s| s.school_id.clone())
            .unwrap_or_default()
    } else {
        String::new()
    };

    let login_mode = if is_cookie_mode {
        prev_session
            .map(|s| s.login_mode.clone())
            .filter(|m| !m.is_empty())
            .unwrap_or_else(|| "cookie".to_string())
    } else {
        req.mode.clone()
    };

    let display_name = if !detected_name.is_empty() {
        detected_name.to_string()
    } else if !account.is_empty() {
        account.clone()
    } else if is_cookie_mode {
        prev_session
            .map(|s| s.display_name.clone())
            .filter(|d| !d.is_empty())
            .unwrap_or_else(|| "智慧树学员".to_string())
    } else {
        "智慧树学员".to_string()
    };

    SessionProfile {
        logged_in: true,
        display_name,
        account,
        login_mode,
        school_name,
        school_id,
        last_synced_at: Some(now_epoch_secs()),
    }
}

fn sync_saved_login_credentials(base_dir: &Path, req: &LoginRequest, saved: &mut SavedLoginInfo) {
    if matches!(req.mode.as_str(), "phone" | "student" | "qrcode") {
        saved.login_mode = req.mode.clone();
    }
    if req.mode == "phone" {
        if req.remember_credentials {
            let stored_ok = if !req.password.is_empty() {
                credentials::store_secret(base_dir, PHONE_PASSWORD_KEY, &req.password).is_ok()
            } else {
                credentials::has_secret(base_dir, PHONE_PASSWORD_KEY)
            };
            saved.remember_phone = true;
            saved.phone_username = req.username.trim().to_string();
            saved.phone_password.clear();
            saved.has_saved_phone_password = stored_ok;
        } else {
            let _ = credentials::delete_secret(base_dir, PHONE_PASSWORD_KEY);
            saved.remember_phone = false;
            saved.phone_username.clear();
            saved.phone_password.clear();
            saved.has_saved_phone_password = false;
        }
    } else if req.mode == "student" {
        if req.remember_credentials {
            let stored_ok = if !req.password.is_empty() {
                credentials::store_secret(base_dir, STUDENT_PASSWORD_KEY, &req.password).is_ok()
            } else {
                credentials::has_secret(base_dir, STUDENT_PASSWORD_KEY)
            };
            saved.remember_student = true;
            saved.school_id = req.school_id.trim().to_string();
            saved.school_name = req.school_name.trim().to_string();
            saved.student_id = req.student_id.trim().to_string();
            saved.student_password.clear();
            saved.has_saved_student_password = stored_ok;
        } else {
            let _ = credentials::delete_secret(base_dir, STUDENT_PASSWORD_KEY);
            saved.remember_student = false;
            saved.school_id.clear();
            saved.school_name.clear();
            saved.student_id.clear();
            saved.student_password.clear();
            saved.has_saved_student_password = false;
        }
    }
}

pub(super) fn finalize_session_result(
    app: &AppHandle,
    base_dir: &Path,
    input: FinalizeSessionInput<'_>,
) -> Result<SessionResult, String> {
    let FinalizeSessionInput {
        req,
        is_cookie_mode,
        browser_override,
        cookies,
        discovered_courses,
        detected_name,
        detected_school,
        loaded_cfg,
    } = input;

    save_cookies_atomic(base_dir, cookies)?;

    let saved_cfg = merge_and_save_session_config(
        base_dir,
        req,
        browser_override,
        discovered_courses,
        loaded_cfg,
    )?;

    let mut profile_out: Option<SessionProfile> = None;
    let _ = update_prefs(|prefs| {
        let profile = build_session_profile(
            req,
            prefs.session.as_ref(),
            is_cookie_mode,
            &detected_name,
            &detected_school,
        );

        if !is_cookie_mode {
            let mut saved: SavedLoginInfo = prefs.saved_login.clone().unwrap_or_default();
            sync_saved_login_credentials(base_dir, req, &mut saved);
            prefs.saved_login = Some(saved);
        }

        prefs.session = Some(profile.clone());
        profile_out = Some(profile);
    });

    let profile = profile_out.unwrap_or_else(|| SessionProfile {
        logged_in: true,
        display_name: if !detected_name.is_empty() {
            detected_name
        } else {
            "智慧树学员".to_string()
        },
        account: String::new(),
        login_mode: req.mode.clone(),
        school_name: detected_school,
        school_id: req.school_id.trim().to_string(),
        last_synced_at: Some(now_epoch_secs()),
    });

    emit_status(
        app,
        "done",
        &format!("已同步 {} 门课程", saved_cfg.courses.len()),
        false,
    );

    Ok(SessionResult {
        profile,
        courses: saved_cfg.courses,
        cookie_count: cookies.len(),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn empty_request(mode: &str) -> LoginRequest {
        LoginRequest {
            mode: mode.to_string(),
            username: String::new(),
            school_id: String::new(),
            school_name: String::new(),
            student_id: String::new(),
            password: String::new(),
            browser_exe: String::new(),
            proxy: String::new(),
            remember_credentials: false,
            use_saved_password: false,
        }
    }

    #[test]
    fn mask_account_masks_11_digit_phone_and_preserves_other_ids() {
        assert_eq!(mask_account(" 13800138000 "), "138****8000");
        assert_eq!(mask_account("20240001"), "20240001");
        assert_eq!(mask_account("user@example.com"), "user@example.com");
    }

    #[test]
    fn build_session_profile_preserves_previous_metadata_in_cookie_mode() {
        let prev = SessionProfile {
            logged_in: true,
            display_name: "旧名字".to_string(),
            account: "138****8000".to_string(),
            login_mode: "phone".to_string(),
            school_name: "清华大学".to_string(),
            school_id: "1001".to_string(),
            last_synced_at: Some(100),
        };
        let req = empty_request("cookie");
        let profile = build_session_profile(&req, Some(&prev), true, "", "");
        assert!(profile.logged_in);
        assert_eq!(profile.display_name, "138****8000");
        assert_eq!(profile.account, "138****8000");
        assert_eq!(profile.login_mode, "phone");
        assert_eq!(profile.school_name, "清华大学");
        assert_eq!(profile.school_id, "1001");

        let refreshed = build_session_profile(&req, Some(&prev), true, "新名字", "北大");
        assert_eq!(refreshed.display_name, "新名字");
        assert_eq!(refreshed.school_name, "北大");
    }
}
