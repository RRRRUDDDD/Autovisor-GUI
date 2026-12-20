use super::cdp::{
    find_free_port, launch_cdp_browser, wait_for_cdp_ws_url, CdpClient, TempProfileGuard,
};
use super::cookies::{is_login_url, load_saved_cookies, merge_cookies, PlaywrightCookie};
use super::courses::{
    discover_courses_in_current_session, fetch_courses_via_backend_api, merge_backend_courses,
    ApiCoursesResponse,
};
use super::session::{
    emit_status, finalize_session_result, resolve_session_browser, FinalizeSessionInput,
    LoginRequest, SessionResult, ZhsSessionManager,
};
use crate::backend::BackendManager;
use crate::config::{load_config_from_dir, AutovisorConfig};
use crate::credentials::{self, PHONE_PASSWORD_KEY, STUDENT_PASSWORD_KEY};
use serde_json::{json, Value};
use std::path::Path;
use std::process::Child;
use std::sync::atomic::{AtomicBool, Ordering};
use std::thread;
use std::time::{Duration, Instant};
use tauri::AppHandle;

const LOGIN_ENTRY_URL: &str =
    "https://passport.zhihuishu.com/login?service=https%3A%2F%2Fonlineweb.zhihuishu.com%2Fonlinestuh5";
const NEW_LOGIN_ENTRY_URL: &str =
    "https://login.zhihuishu.com/?origin=zhs&service=https%3A%2F%2Fonlineweb.zhihuishu.com%2Fonlinestuh5";
const ZHS_LOGIN_AUTOFILL_JS: &str =
    include_str!("../../../../resources/scripts/zhs_login_autofill.js");

struct PreparedLogin {
    is_cookie_mode: bool,
    auto_captcha: bool,
    effective_proxy: String,
    saved_cookies: Option<Vec<PlaywrightCookie>>,
    loaded_cfg: Option<AutovisorConfig>,
}

/// RAII 守卫：确保 `execute_zhs_login` 任意早退路径均会释放 `ZhsSessionManager` 的活跃会话。
struct SessionAttemptGuard<'a> {
    manager: &'a ZhsSessionManager,
    session_id: u64,
    active: bool,
}

impl<'a> SessionAttemptGuard<'a> {
    fn new(manager: &'a ZhsSessionManager, session_id: u64) -> Self {
        Self {
            manager,
            session_id,
            active: true,
        }
    }

    fn finish_with_child(&mut self, child: Option<&mut Child>) {
        if self.active {
            self.active = false;
            self.manager.finish_with_child(self.session_id, child);
        }
    }
}

impl Drop for SessionAttemptGuard<'_> {
    fn drop(&mut self) {
        if self.active {
            self.active = false;
            self.manager.finish_with_child(self.session_id, None);
        }
    }
}

enum FastCookieSync {
    Completed(SessionResult),
    Fallback(ApiCoursesResponse, Vec<PlaywrightCookie>),
    ContinueToBrowser,
}

fn load_saved_password_if_requested(base_dir: &Path, req: &mut LoginRequest) -> Result<(), String> {
    if req.password.is_empty() && req.use_saved_password {
        let secret_key = match req.mode.as_str() {
            "phone" => Some(PHONE_PASSWORD_KEY),
            "student" => Some(STUDENT_PASSWORD_KEY),
            _ => None,
        };
        if let Some(key) = secret_key {
            let loaded = credentials::load_secret(base_dir, key)?;
            match loaded {
                Some(secret) => req.password = secret,
                None => return Err("已保存的密码不可用，请重新输入密码".to_string()),
            }
        }
    }
    Ok(())
}

fn prepare_login_inputs(base_dir: &Path, req: &LoginRequest) -> Result<PreparedLogin, String> {
    let is_cookie_mode = req.mode == "cookie";
    let loaded_cfg = load_config_from_dir(base_dir).ok();
    let auto_captcha = loaded_cfg
        .as_ref()
        .map(|cfg| cfg.enable_auto_captcha)
        .unwrap_or(true);
    let effective_proxy = if !req.proxy.trim().is_empty() {
        req.proxy.trim().to_string()
    } else {
        loaded_cfg
            .as_ref()
            .map(|c| c.proxy.clone())
            .unwrap_or_default()
    };
    let saved_cookies = if is_cookie_mode {
        Some(load_saved_cookies(base_dir)?)
    } else {
        None
    };

    Ok(PreparedLogin {
        is_cookie_mode,
        auto_captcha,
        effective_proxy,
        saved_cookies,
        loaded_cfg,
    })
}

fn try_fast_cookie_api_sync(
    app: &AppHandle,
    backend: &BackendManager,
    base_dir: &Path,
    req: &LoginRequest,
    existing_cookies: &[PlaywrightCookie],
    prepared: &mut PreparedLogin,
    cancel_flag: &AtomicBool,
) -> Result<FastCookieSync, String> {
    emit_status(
        app,
        "fetching_courses",
        "正在校验登录状态并同步智慧树课程队列...",
        false,
    );
    let api_result = fetch_courses_via_backend_api(
        app,
        backend,
        existing_cookies,
        &prepared.effective_proxy,
    );
    if cancel_flag.load(Ordering::SeqCst) {
        return Err("已取消操作".to_string());
    }
    if let Ok(api_res) = api_result {
        if api_res.session_valid {
            let merged_cookies = merge_cookies(existing_cookies, &api_res.cookies);
            if !api_res.courses.is_empty() {
                let browser_override = resolve_session_browser(
                    base_dir,
                    &req.browser_exe,
                    prepared.loaded_cfg.as_ref(),
                )
                .ok()
                .map(|(d, exe, _)| (d, exe));
                let result = finalize_session_result(
                    app,
                    base_dir,
                    FinalizeSessionInput {
                        req,
                        is_cookie_mode: true,
                        browser_override,
                        cookies: &merged_cookies,
                        discovered_courses: api_res.courses,
                        detected_name: api_res.display_name,
                        detected_school: api_res.school_name,
                        loaded_cfg: prepared.loaded_cfg.take(),
                    },
                )?;
                return Ok(FastCookieSync::Completed(result));
            }
            return Ok(FastCookieSync::Fallback(api_res, merged_cookies));
        }
    }
    Ok(FastCookieSync::ContinueToBrowser)
}

fn run_login_autofill(cdp: &mut CdpClient, req: &LoginRequest) -> Result<Value, String> {
    let payload = json!({
        "mode": req.mode,
        "username": req.username.trim(),
        "schoolId": req.school_id.trim(),
        "schoolName": req.school_name.trim(),
        "studentId": req.student_id.trim(),
        "password": req.password,
    });
    let js = format!("({ZHS_LOGIN_AUTOFILL_JS})({payload})");
    cdp.eval_js(&js)
}

fn verify_saved_cookies_in_browser(
    cdp: &mut CdpClient,
    child: &mut Child,
    existing_cookies: &[PlaywrightCookie],
    cancel_flag: &AtomicBool,
) -> Result<(), String> {
    cdp.set_cookies(existing_cookies)?;
    let _ = cdp.send("Page.navigate", json!({ "url": LOGIN_ENTRY_URL }))?;
    let check_deadline = Instant::now() + Duration::from_secs(15);
    let mut landed = false;
    let mut landed_at: Option<Instant> = None;

    while Instant::now() < check_deadline {
        if cancel_flag.load(Ordering::SeqCst) {
            return Err("已取消操作".to_string());
        }
        if let Ok(Some(_)) = child.try_wait() {
            return Err("校验浏览器意外关闭".to_string());
        }
        cdp.drain_events(Duration::from_millis(350));
        let state = cdp
            .eval_js(
                r#"(() => ({
                    url: window.location.href || '',
                    ready: document.readyState || '',
                    hasNewLoginForm: Boolean(document.querySelector('.login-tabs, input[name="username"], input[name="mobile"], input[name="unid"]'))
                }))()"#,
            )
            .unwrap_or(Value::Null);
        let cur = state.get("url").and_then(|v| v.as_str()).unwrap_or("");
        let has_new_form = state
            .get("hasNewLoginForm")
            .and_then(|v| v.as_bool())
            .unwrap_or(false);

        if cur.to_ascii_lowercase().contains("login.zhihuishu.com") && has_new_form {
            return Err("已保存的登录凭证已失效，请重新登录".to_string());
        }
        if cur.contains("onlineweb.zhihuishu.com/onlinestuh5") && !cur.contains("ticket=") {
            match landed_at {
                None => landed_at = Some(Instant::now()),
                Some(since) if since.elapsed() >= Duration::from_millis(900) => {
                    landed = true;
                    break;
                }
                _ => {}
            }
        } else {
            landed_at = None;
        }
    }

    if !landed {
        let cur = cdp
            .eval_js("window.location.href")
            .ok()
            .and_then(|v| v.as_str().map(ToString::to_string))
            .unwrap_or_default();
        if is_login_url(&cur) || cur.is_empty() || cur == "about:blank" {
            return Err("已保存的登录凭证已失效，请重新登录".to_string());
        }
    }
    Ok(())
}

fn wait_for_login_page_ready(
    cdp: &mut CdpClient,
    child: &mut Child,
    cancel_flag: &AtomicBool,
) -> Result<(), String> {
    let ready_deadline = Instant::now() + Duration::from_secs(25);
    let mut legacy_seen_since: Option<Instant> = None;
    while Instant::now() < ready_deadline {
        if cancel_flag.load(Ordering::SeqCst) {
            return Err("已取消登录".to_string());
        }
        if let Ok(Some(_)) = child.try_wait() {
            return Err("登录浏览器已关闭".to_string());
        }
        let state = cdp
            .eval_js(
                r#"(() => ({
                    url: location.href || '',
                    host: location.hostname || '',
                    ready: document.readyState || '',
                    hasNewControls: Boolean(document.querySelector('.login-tabs') && (document.querySelector('input[name="username"]') || document.querySelector('input[name="mobile"]') || document.querySelector('input[name="unid"]') || document.getElementById('tab-3'))),
                    hasLegacyControls: Boolean(document.querySelector('#qSignin'))
                }))()"#,
            )
            .unwrap_or(Value::Null);
        let url = state.get("url").and_then(|v| v.as_str()).unwrap_or("");
        let host = state
            .get("host")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_ascii_lowercase();
        let ready_state = state.get("ready").and_then(|v| v.as_str()).unwrap_or("");
        let has_new = state
            .get("hasNewControls")
            .and_then(|v| v.as_bool())
            .unwrap_or(false);
        let has_legacy = state
            .get("hasLegacyControls")
            .and_then(|v| v.as_bool())
            .unwrap_or(false);

        if !url.is_empty() && url != "about:blank" && !is_login_url(url) {
            break;
        }
        if host.contains("login.zhihuishu.com") && has_new {
            break;
        }
        if host.contains("passport.zhihuishu.com") && ready_state == "complete" && has_legacy {
            match legacy_seen_since {
                None => legacy_seen_since = Some(Instant::now()),
                Some(since) if since.elapsed() >= Duration::from_secs(2) => break,
                _ => {}
            }
        } else {
            legacy_seen_since = None;
        }
        thread::sleep(Duration::from_millis(250));
    }
    Ok(())
}

fn build_autofill_hint(
    req: &LoginRequest,
    autofill_res: &Result<Value, String>,
    auto_captcha: bool,
) -> &'static str {
    let school_missing = matches!(
        autofill_res,
        Ok(val) if req.mode == "student" && val.get("schoolPicked").and_then(|v| v.as_bool()) == Some(false)
    );
    let autofill_failed = autofill_res.is_err()
        || matches!(
            autofill_res,
            Ok(val) if val.get("ok").and_then(|v| v.as_bool()) == Some(false)
        );
    if autofill_failed {
        "登录页控件加载异常，请在弹出的浏览器窗口中手动完成登录"
    } else if school_missing {
        "已自动填写学号与密码，请在浏览器中确认学校后点击登录并完成滑块验证"
    } else if auto_captcha {
        match req.mode.as_str() {
            "student" => {
                "已自动填写学校与学号并触发登录，正在尝试自动完成滑块验证（失败请在弹出的浏览器窗口中手动完成）"
            }
            "qrcode" => "已切换到扫码登录，请在弹出的浏览器窗口中使用微信或知到 App 扫码",
            _ => {
                "已自动填写手机号与密码并触发登录，正在尝试自动完成滑块验证（失败请在弹出的浏览器窗口中手动完成）"
            }
        }
    } else {
        match req.mode.as_str() {
            "student" => "已自动填写学校与学号并触发登录，请在弹出的浏览器窗口中完成滑块验证",
            "qrcode" => "已切换到扫码登录，请在弹出的浏览器窗口中使用微信或知到 App 扫码",
            _ => "已自动填写手机号与密码并触发登录，请在弹出的浏览器窗口中完成滑块验证",
        }
    }
}

fn try_auto_solve_captcha(
    app: &AppHandle,
    backend: &BackendManager,
    port: u16,
    url_now: &str,
    captcha_hint_shown: &mut bool,
) {
    emit_status(
        app,
        "verifying",
        "检测到安全验证，正在自动完成滑块验证...",
        true,
    );
    let payload = json!({
        "cdpUrl": format!("http://127.0.0.1:{port}"),
        "pageUrl": url_now,
        "appearMs": 8000,
        "maxAttempts": 2,
    });
    match backend.post_json(Some(app), "/api/captcha/solve", &payload, 75) {
        Ok(res) if res.get("solved").and_then(|v| v.as_bool()) == Some(true) => {
            emit_status(
                app,
                "verifying",
                "自动验证已通过，正在等待登录结果...",
                true,
            );
            *captcha_hint_shown = false;
        }
        Ok(res) => {
            let reason = res
                .get("reason")
                .and_then(|v| v.as_str())
                .unwrap_or("自动验证未通过");
            if !*captcha_hint_shown {
                emit_status(
                    app,
                    "waiting_user",
                    &format!("{reason}，请在浏览器窗口中手动完成验证"),
                    true,
                );
                *captcha_hint_shown = true;
            }
        }
        Err(err) => {
            if !*captcha_hint_shown {
                emit_status(
                    app,
                    "waiting_user",
                    &format!("自动验证不可用（{err}），请在浏览器窗口中手动完成验证"),
                    true,
                );
                *captcha_hint_shown = true;
            }
        }
    }
}

fn wait_for_login_completion(
    cdp: &mut CdpClient,
    child: &mut Child,
    ctx: &CdpSessionContext<'_>,
) -> Result<(), String> {
    let login_deadline = Instant::now() + Duration::from_secs(300);
    let mut last_err_text = String::new();
    let mut captcha_attempts: u32 = 0;
    let mut last_captcha_attempt: Option<Instant> = None;
    let mut captcha_hint_shown = false;

    while Instant::now() < login_deadline {
        if ctx.cancel_flag.load(Ordering::SeqCst) {
            return Err("已取消登录".to_string());
        }
        if let Ok(Some(_)) = child.try_wait() {
            return Err("登录窗口已关闭，未完成登录".to_string());
        }
        cdp.drain_events(Duration::from_millis(350));

        let state = cdp
            .eval_js(
                r#"(() => {
                    const url = window.location.href || '';
                    const errs = [];
                    document.querySelectorAll('.el-message__content, .el-form-item__error, .el-notification__content, .form-ipt-error.is-visible, .validate-error-tip-text, .layui-layer-content, .error-tips-pop').forEach(el => {
                        const s = getComputedStyle(el);
                        if (s.display !== 'none' && s.visibility !== 'hidden' && el.offsetWidth > 0) {
                            const t = (el.innerText || '').trim();
                            if (t) errs.push(t);
                        }
                    });
                    const captchaSelectors = '.yidun_bg-img, .yidun_bgimg, .yidun_popup, .yidun_modal, #tcaptcha_iframe_dy, iframe[id^="tcaptcha"]';
                    const captcha = Array.from(document.querySelectorAll(captchaSelectors)).some(el => {
                        const s = getComputedStyle(el);
                        const r = el.getBoundingClientRect();
                        return s.display !== 'none' && s.visibility !== 'hidden'
                            && Number.parseFloat(s.opacity || '1') > 0.05
                            && r.width > 20 && r.height > 20;
                    });
                    return { url, err: errs[0] || '', captcha };
                })()"#,
            )
            .unwrap_or(Value::Null);

        let url_now = state.get("url").and_then(|v| v.as_str()).unwrap_or("");
        if !url_now.is_empty() && !is_login_url(url_now) && url_now != "about:blank" {
            break;
        }
        let err_now = state
            .get("err")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .trim();
        if !err_now.is_empty() && err_now != last_err_text {
            last_err_text = err_now.to_string();
            emit_status(
                ctx.app,
                "waiting_user",
                &format!("智慧树提示：{err_now}（可在浏览器中修正后继续登录）"),
                true,
            );
        }

        let captcha_now = state
            .get("captcha")
            .and_then(|v| v.as_bool())
            .unwrap_or(false);
        if ctx.prepared.auto_captcha && captcha_now && !url_now.is_empty() && is_login_url(url_now)
        {
            let should_try = last_captcha_attempt
                .map(|seen| seen.elapsed() >= Duration::from_secs(10))
                .unwrap_or(true);
            if should_try && captcha_attempts < 3 {
                captcha_attempts += 1;
                last_captcha_attempt = Some(Instant::now());
                try_auto_solve_captcha(
                    ctx.app,
                    ctx.backend,
                    ctx.port,
                    url_now,
                    &mut captcha_hint_shown,
                );
            }
        } else if !captcha_now {
            captcha_attempts = 0;
            last_captcha_attempt = None;
            captcha_hint_shown = false;
        }
    }

    let final_url = cdp
        .eval_js("window.location.href")
        .ok()
        .and_then(|v| v.as_str().map(ToString::to_string))
        .unwrap_or_default();
    if final_url.is_empty() || is_login_url(&final_url) {
        return Err("等待登录超时，请重试".to_string());
    }
    Ok(())
}

fn perform_interactive_browser_login(
    cdp: &mut CdpClient,
    child: &mut Child,
    ctx: &CdpSessionContext<'_>,
) -> Result<(), String> {
    wait_for_login_page_ready(cdp, child, ctx.cancel_flag)?;

    let cur_url = cdp
        .eval_js("window.location.href")
        .ok()
        .and_then(|v| v.as_str().map(ToString::to_string))
        .unwrap_or_default();
    if is_login_url(&cur_url) {
        let autofill_res = run_login_autofill(cdp, ctx.req);
        let hint = build_autofill_hint(ctx.req, &autofill_res, ctx.prepared.auto_captcha);
        emit_status(ctx.app, "waiting_user", hint, true);
        wait_for_login_completion(cdp, child, ctx)?;
    }
    Ok(())
}

struct CdpSessionContext<'a> {
    app: &'a AppHandle,
    backend: &'a BackendManager,
    base_dir: &'a Path,
    req: &'a LoginRequest,
    prepared: &'a PreparedLogin,
    driver: &'a str,
    browser_exe: &'a str,
    port: u16,
    cancel_flag: &'a AtomicBool,
}

fn run_cdp_login_and_sync(
    ctx: &CdpSessionContext<'_>,
    child: &mut Child,
) -> Result<SessionResult, String> {
    let ws_url = wait_for_cdp_ws_url(ctx.port, child, ctx.cancel_flag)?;
    let mut cdp = CdpClient::connect(&ws_url)?;
    let _ = cdp.send("Page.enable", json!({}))?;
    let _ = cdp.send("Network.enable", json!({}))?;
    let _ = cdp.send("Runtime.enable", json!({}))?;

    if let Some(ref existing_cookies) = ctx.prepared.saved_cookies {
        verify_saved_cookies_in_browser(&mut cdp, child, existing_cookies, ctx.cancel_flag)?;
    } else {
        perform_interactive_browser_login(&mut cdp, child, ctx)?;
    }

    let (browser_courses, mut detected_name, mut detected_school) =
        discover_courses_in_current_session(&mut cdp, ctx.app, ctx.backend, ctx.cancel_flag)?;

    let mut cookies = cdp.get_zhihuishu_cookies()?;
    if cookies.is_empty() {
        return Err("登录成功但未获取到智慧树 Cookie，请重试".to_string());
    }

    let mut api_courses = Vec::new();
    let api_result = fetch_courses_via_backend_api(
        ctx.app,
        ctx.backend,
        &cookies,
        &ctx.prepared.effective_proxy,
    );
    if ctx.cancel_flag.load(Ordering::SeqCst) {
        return Err("已取消操作".to_string());
    }
    if let Ok(api_res) = api_result {
        cookies = merge_cookies(&cookies, &api_res.cookies);
        api_courses = api_res.courses;
        if !api_res.display_name.is_empty() {
            detected_name = api_res.display_name;
        }
        if !api_res.school_name.is_empty() {
            detected_school = api_res.school_name;
        }
    }
    let discovered_courses = merge_backend_courses(api_courses, browser_courses);

    finalize_session_result(
        ctx.app,
        ctx.base_dir,
        FinalizeSessionInput {
            req: ctx.req,
            is_cookie_mode: ctx.prepared.is_cookie_mode,
            browser_override: Some((ctx.driver.to_string(), ctx.browser_exe.to_string())),
            cookies: &cookies,
            discovered_courses,
            detected_name,
            detected_school,
            loaded_cfg: ctx.prepared.loaded_cfg.clone(),
        },
    )
}

pub fn execute_zhs_login(
    app: &AppHandle,
    manager: &ZhsSessionManager,
    backend: &BackendManager,
    base_dir: &Path,
    mut req: LoginRequest,
) -> Result<SessionResult, String> {
    load_saved_password_if_requested(base_dir, &mut req)?;

    let (session_id, cancel_flag) = manager.start_attempt();
    let mut attempt_guard = SessionAttemptGuard::new(manager, session_id);
    let mut prepared = prepare_login_inputs(base_dir, &req)?;

    let mut valid_api_fallback: Option<(ApiCoursesResponse, Vec<PlaywrightCookie>)> = None;
    if let Some(existing_cookies) = prepared.saved_cookies.clone() {
        match try_fast_cookie_api_sync(
            app,
            backend,
            base_dir,
            &req,
            &existing_cookies,
            &mut prepared,
            &cancel_flag,
        )? {
            FastCookieSync::Completed(result) => return Ok(result),
            FastCookieSync::Fallback(api_res, merged_cookies) => {
                valid_api_fallback = Some((api_res, merged_cookies));
            }
            FastCookieSync::ContinueToBrowser => {}
        }
    }

    let (driver, browser_exe, browser_name) =
        match resolve_session_browser(base_dir, &req.browser_exe, prepared.loaded_cfg.as_ref()) {
            Ok(resolved) => resolved,
            Err(err) => {
                if let Some((api_res, merged_cookies)) = valid_api_fallback {
                    return finalize_session_result(
                        app,
                        base_dir,
                        FinalizeSessionInput {
                            req: &req,
                            is_cookie_mode: true,
                            browser_override: None,
                            cookies: &merged_cookies,
                            discovered_courses: api_res.courses,
                            detected_name: api_res.display_name,
                            detected_school: api_res.school_name,
                            loaded_cfg: prepared.loaded_cfg.take(),
                        },
                    );
                }
                return Err(err);
            }
        };

    let _profile_guard = TempProfileGuard::create()?;
    let port = find_free_port()?;

    let launch_msg = if prepared.is_cookie_mode {
        format!("正在使用本机 {browser_name} 校验已保存的登录状态...")
    } else {
        format!("正在启动本机 {browser_name} 进行登录...")
    };
    emit_status(app, "launching", &launch_msg, false);

    let initial_url = if prepared.is_cookie_mode {
        "about:blank"
    } else {
        NEW_LOGIN_ENTRY_URL
    };
    let mut child = launch_cdp_browser(
        &browser_exe,
        port,
        &_profile_guard.dir,
        prepared.is_cookie_mode,
        initial_url,
        &prepared.effective_proxy,
        manager,
        session_id,
    )?;

    let ctx = CdpSessionContext {
        app,
        backend,
        base_dir,
        req: &req,
        prepared: &prepared,
        driver: &driver,
        browser_exe: &browser_exe,
        port,
        cancel_flag: &cancel_flag,
    };
    let result = run_cdp_login_and_sync(&ctx, &mut child);

    attempt_guard.finish_with_child(Some(&mut child));
    if child.try_wait().ok().flatten().is_none() {
        let _ = child.kill();
        let _ = child.wait();
    }
    if result.is_err() {
        if let Some((api_res, merged_cookies)) = valid_api_fallback {
            return finalize_session_result(
                app,
                base_dir,
                FinalizeSessionInput {
                    req: &req,
                    is_cookie_mode: true,
                    browser_override: Some((driver, browser_exe)),
                    cookies: &merged_cookies,
                    discovered_courses: api_res.courses,
                    detected_name: api_res.display_name,
                    detected_school: api_res.school_name,
                    loaded_cfg: prepared.loaded_cfg.take(),
                },
            );
        }
    }
    result
}

#[cfg(test)]
mod tests {
    use super::*;

    fn req_with_mode(mode: &str) -> LoginRequest {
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
    fn build_autofill_hint_covers_failure_school_missing_and_modes() {
        let student_req = req_with_mode("student");
        assert!(
            build_autofill_hint(&student_req, &Err("boom".into()), true).contains("手动完成登录")
        );
        assert!(
            build_autofill_hint(&student_req, &Ok(json!({ "ok": false })), true)
                .contains("手动完成登录")
        );
        assert!(build_autofill_hint(
            &student_req,
            &Ok(json!({ "ok": true, "schoolPicked": false })),
            true
        )
        .contains("确认学校"));
        assert!(
            build_autofill_hint(&student_req, &Ok(json!({ "ok": true })), true)
                .contains("自动完成滑块验证")
        );
        assert!(
            build_autofill_hint(&student_req, &Ok(json!({ "ok": true })), false)
                .contains("弹出的浏览器窗口中完成滑块验证")
        );
        let qr_req = req_with_mode("qrcode");
        assert!(build_autofill_hint(&qr_req, &Ok(json!({ "ok": true })), true).contains("扫码"));
    }
}
