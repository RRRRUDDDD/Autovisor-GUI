use super::cdp::CdpClient;
use super::cookies::PlaywrightCookie;
use super::session::emit_status;
use crate::backend::BackendManager;
use crate::config::CourseItem;
use serde_json::{json, Value};
use std::collections::HashMap;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::{Duration, Instant};
use tauri::AppHandle;

const STUDENT_HOME_URL: &str = "https://onlineweb.zhihuishu.com/onlinestuh5";
const ZHS_TAB_SWITCH_JS: &str = include_str!("../../../../resources/scripts/zhs_tab_switch.js");
const ZHS_DOM_EXTRACT_JS: &str = include_str!("../../../../resources/scripts/zhs_dom_extract.js");

pub(super) struct ApiCoursesResponse {
    pub session_valid: bool,
    pub courses: Vec<CourseItem>,
    pub display_name: String,
    pub school_name: String,
    pub cookies: Vec<PlaywrightCookie>,
}

fn get_string_field(obj: &serde_json::Map<String, Value>, keys: &[&str]) -> String {
    for key in keys {
        if let Some(val) = obj.get(*key) {
            match val {
                Value::String(s) if !s.trim().is_empty() => return s.trim().to_string(),
                Value::Number(n) => return n.to_string(),
                _ => {}
            }
        }
    }
    String::new()
}

fn short_hash(input: &str) -> String {
    let mut h: u64 = 0xcbf29ce484222325;
    for b in input.as_bytes() {
        h ^= u64::from(*b);
        h = h.wrapping_mul(0x100000001b3);
    }
    format!("{h:016x}")
}

pub(super) fn merge_backend_courses(
    primary: Vec<CourseItem>,
    secondary: Vec<CourseItem>,
) -> Vec<CourseItem> {
    let mut by_url: HashMap<String, CourseItem> = HashMap::new();
    let mut order: Vec<String> = Vec::new();
    for item in primary.into_iter().chain(secondary) {
        let url = item.url.trim().to_string();
        if url.is_empty() {
            continue;
        }
        if let Some(existing) = by_url.get_mut(&url) {
            let existing_is_fallback =
                existing.title.is_empty() || existing.title == existing.course_type;
            let item_is_real = !item.title.is_empty() && item.title != item.course_type;
            if existing_is_fallback && item_is_real {
                existing.title = item.title;
            }
            if existing.teacher.is_empty() && !item.teacher.is_empty() {
                existing.teacher = item.teacher;
            }
            if existing.school.is_empty() && !item.school.is_empty() {
                existing.school = item.school;
            }
            if existing.progress.is_empty() && !item.progress.is_empty() {
                existing.progress = item.progress;
            }
            if existing.course_type == "智慧树课程" && item.course_type != "智慧树课程" {
                existing.course_type = item.course_type;
            }
        } else {
            order.push(url.clone());
            by_url.insert(url, item);
        }
    }
    order
        .into_iter()
        .filter_map(|k| by_url.remove(&k))
        .collect()
}

pub(super) fn parse_backend_courses_response(resp: &Value) -> ApiCoursesResponse {
    let session_valid = resp
        .get("sessionValid")
        .and_then(|v| v.as_bool())
        .unwrap_or(false);
    let display_name = resp
        .get("displayName")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .trim()
        .to_string();
    let school_name = resp
        .get("schoolName")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .trim()
        .to_string();
    let mut courses = Vec::new();
    if let Some(arr) = resp.get("courses").and_then(|v| v.as_array()) {
        for item in arr {
            let Some(map) = item.as_object() else {
                continue;
            };
            let url = get_string_field(map, &["url"]);
            if url.is_empty() {
                continue;
            }
            let course_type = {
                let raw_ct = get_string_field(map, &["courseType", "course_type"]);
                if raw_ct.is_empty() {
                    "智慧树课程".to_string()
                } else {
                    raw_ct
                }
            };
            let raw_title = get_string_field(map, &["title"]);
            let title = if raw_title.is_empty() {
                course_type.clone()
            } else {
                raw_title
            };
            courses.push(CourseItem {
                id: format!("auto-{}", short_hash(&url)),
                title,
                url,
                enabled: false,
                teacher: get_string_field(map, &["teacher"]),
                school: get_string_field(map, &["school"]),
                progress: get_string_field(map, &["progress"]),
                course_type,
                auto_detected: true,
            });
        }
    }
    let refreshed_cookies: Vec<PlaywrightCookie> = resp
        .get("cookies")
        .and_then(|v| serde_json::from_value(v.clone()).ok())
        .unwrap_or_default();

    ApiCoursesResponse {
        session_valid,
        courses: merge_backend_courses(courses, Vec::new()),
        display_name,
        school_name,
        cookies: refreshed_cookies,
    }
}

pub(super) fn fetch_courses_via_backend_api(
    app: &AppHandle,
    backend: &BackendManager,
    cookies: &[PlaywrightCookie],
    proxy: &str,
) -> Result<ApiCoursesResponse, String> {
    let payload = json!({
        "cookies": cookies,
        "proxy": proxy,
    });
    let resp = backend.post_json(Some(app), "/api/courses/fetch", &payload, 30)?;
    Ok(parse_backend_courses_response(&resp))
}

fn collect_captured_responses(
    cdp: &mut CdpClient,
    include_unfinished: bool,
    captured: &mut Vec<Value>,
) {
    let pending: Vec<(String, String)> = cdp
        .responses
        .iter()
        .filter(|(_, meta)| !meta.parsed && (include_unfinished || meta.finished))
        .map(|(id, meta)| (id.clone(), meta.url.clone()))
        .collect();

    for (req_id, source_url) in pending {
        if let Some(entry) = cdp.responses.get_mut(&req_id) {
            entry.parsed = true;
        }
        if let Some(body_str) = cdp.get_response_body(&req_id) {
            let trimmed = body_str.trim();
            if !(trimmed.starts_with('{') || trimmed.starts_with('[')) {
                continue;
            }
            captured.push(json!({
                "url": source_url,
                "body": trimmed,
            }));
        }
    }
}

fn extract_courses_via_backend(
    app: &AppHandle,
    backend: &BackendManager,
    responses: &[Value],
    dom_courses: &[Value],
    dom_user_name: &str,
) -> Result<ApiCoursesResponse, String> {
    let payload = json!({
        "responses": responses,
        "domCourses": dom_courses,
        "domUserName": dom_user_name,
    });
    let resp = backend.post_json(Some(app), "/api/courses/extract", &payload, 30)?;
    Ok(parse_backend_courses_response(&resp))
}

fn navigate_to_student_home(cdp: &mut CdpClient, force_reload: bool) {
    if !force_reload {
        let current_url = cdp
            .eval_js("window.location.href")
            .ok()
            .and_then(|v| v.as_str().map(ToString::to_string))
            .unwrap_or_default();
        if current_url.contains("onlineweb.zhihuishu.com/onlinestuh5") {
            return;
        }
    }
    let _ = cdp.send("Page.navigate", json!({ "url": STUDENT_HOME_URL }));
}

fn wait_for_student_home_ready(
    cdp: &mut CdpClient,
    cancel_flag: &AtomicBool,
    captured_responses: &mut Vec<Value>,
) -> Result<(), String> {
    let wait_deadline = Instant::now() + Duration::from_secs(6);
    let mut ready_ticks = 0u32;
    while Instant::now() < wait_deadline {
        if cancel_flag.load(Ordering::SeqCst) {
            return Err("已取消操作".to_string());
        }
        cdp.drain_events(Duration::from_millis(400));
        collect_captured_responses(cdp, false, captured_responses);
        let page_ready = cdp
            .eval_js(
                r#"(() => ({
                    url: location.href || '',
                    ready: document.readyState || '',
                    hasBody: Boolean(document.body && (document.body.innerText || '').trim().length > 20)
                }))()"#,
            )
            .ok()
            .map(|v| {
                let url = v.get("url").and_then(|x| x.as_str()).unwrap_or("");
                let ready = v.get("ready").and_then(|x| x.as_str()).unwrap_or("");
                let has_body = v.get("hasBody").and_then(|x| x.as_bool()).unwrap_or(false);
                url.contains("onlineweb.zhihuishu.com") && ready != "loading" && has_body
            })
            .unwrap_or(false);
        if page_ready {
            ready_ticks += 1;
            let has_course_resp = captured_responses.iter().any(|entry| {
                entry
                    .get("url")
                    .and_then(|v| v.as_str())
                    .map(|u| u.to_ascii_lowercase().contains("course"))
                    .unwrap_or(false)
            });
            if ready_ticks >= 3 && (has_course_resp || ready_ticks >= 5) {
                break;
            }
        }
    }
    Ok(())
}

pub(super) fn discover_courses_in_current_session(
    cdp: &mut CdpClient,
    app: &AppHandle,
    backend: &BackendManager,
    cancel_flag: &AtomicBool,
) -> Result<(Vec<CourseItem>, String, String), String> {
    emit_status(
        app,
        "fetching_courses",
        "登录成功，正在自动识别智慧树课程队列...",
        false,
    );

    let mut discovered: Vec<CourseItem> = Vec::new();
    let mut display_name = String::new();
    let mut school_name = String::new();

    for attempt in 0..2 {
        let mut captured_responses: Vec<Value> = Vec::new();
        navigate_to_student_home(cdp, attempt > 0);
        wait_for_student_home_ready(cdp, cancel_flag, &mut captured_responses)?;

        let _ = cdp.eval_js(ZHS_TAB_SWITCH_JS);
        cdp.drain_events(Duration::from_millis(1200));

        collect_captured_responses(cdp, true, &mut captured_responses);

        let dom_val = cdp.eval_js(ZHS_DOM_EXTRACT_JS).unwrap_or(Value::Null);
        let dom_courses: Vec<Value> = dom_val
            .get("courses")
            .and_then(|v| v.as_array())
            .cloned()
            .unwrap_or_default();
        let dom_user_name = dom_val
            .get("userName")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .trim();

        if let Ok(extracted) = extract_courses_via_backend(
            app,
            backend,
            &captured_responses,
            &dom_courses,
            dom_user_name,
        ) {
            discovered = merge_backend_courses(discovered, extracted.courses);
            if display_name.is_empty() && !extracted.display_name.is_empty() {
                display_name = extracted.display_name;
            }
            if school_name.is_empty() && !extracted.school_name.is_empty() {
                school_name = extracted.school_name;
            }
        } else if display_name.is_empty() && !dom_user_name.is_empty() {
            display_name = dom_user_name.to_string();
        }

        if !discovered.is_empty() {
            break;
        }
    }

    Ok((discovered, display_name, school_name))
}
