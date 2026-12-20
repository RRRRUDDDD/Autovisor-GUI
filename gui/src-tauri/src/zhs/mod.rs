pub mod cdp;
pub mod cookies;
pub mod courses;
pub mod login;
pub mod schools;
pub mod session;

pub use login::execute_zhs_login;
pub use schools::{search_schools_async, SchoolItem};
#[allow(unused_imports)]
pub use session::{LoginRequest, LoginStatusEvent, SessionResult, ZhsSessionManager};

#[cfg(test)]
mod tests {
    use super::cdp::decode_base64_utf8;
    use super::cookies::{merge_cookies, normalize_cdp_cookies, now_epoch_secs, PlaywrightCookie};
    use super::courses::{merge_backend_courses, parse_backend_courses_response};
    use super::session::merge_and_save_session_config;
    use super::*;
    use crate::config::CourseItem;
    use crate::process_tree::Job;
    use serde_json::json;
    use std::fs;
    use std::sync::atomic::Ordering;
    use std::sync::Arc;
    use std::time::{SystemTime, UNIX_EPOCH};

    #[test]
    fn normalizes_cdp_cookies_filtering_domains_and_expired() {
        let future = (now_epoch_secs() + 86400) as f64;
        let past = (now_epoch_secs().saturating_sub(3600)) as f64;
        let raw = vec![
            json!({
                "name": "CASTGC",
                "value": "tgt-123",
                "domain": ".zhihuishu.com",
                "path": "/",
                "expires": future,
                "httpOnly": true,
                "secure": true,
                "sameSite": "Lax"
            }),
            json!({
                "name": "expired_cookie",
                "value": "old",
                "domain": ".zhihuishu.com",
                "expires": past
            }),
            json!({
                "name": "other_site",
                "value": "x",
                "domain": ".example.com",
                "expires": future
            }),
        ];

        let cookies = normalize_cdp_cookies(&raw);
        assert_eq!(cookies.len(), 1);
        assert_eq!(cookies[0].name, "CASTGC");
        assert!(cookies[0].http_only);
        assert_eq!(cookies[0].same_site.as_deref(), Some("Lax"));
    }

    #[test]
    fn merge_backend_courses_prefers_real_title_and_richer_metadata() {
        let primary = vec![CourseItem {
            id: "1".into(),
            title: "智慧共享课".into(),
            url: "https://studyvideoh5.zhihuishu.com/stuStudy?recruitAndCourseId=abc12345".into(),
            enabled: true,
            teacher: "".into(),
            school: "".into(),
            progress: "".into(),
            course_type: "智慧共享课".into(),
            auto_detected: true,
        }];
        let secondary = vec![CourseItem {
            id: "2".into(),
            title: "数据结构与算法".into(),
            url: "https://studyvideoh5.zhihuishu.com/stuStudy?recruitAndCourseId=abc12345".into(),
            enabled: true,
            teacher: "刘教授".into(),
            school: "示范大学".into(),
            progress: "88%".into(),
            course_type: "智慧共享课".into(),
            auto_detected: true,
        }];
        let merged = merge_backend_courses(primary, secondary);
        assert_eq!(merged.len(), 1);
        assert_eq!(merged[0].title, "数据结构与算法");
        assert_eq!(merged[0].teacher, "刘教授");
        assert_eq!(merged[0].school, "示范大学");
        assert_eq!(merged[0].progress, "88%");
    }

    #[test]
    fn decodes_base64_utf8_response_body() {
        let encoded = "eyJjb3Vyc2VOYW1lIjoi6auY562J5pWw5a2mIn0=";
        let decoded = decode_base64_utf8(encoded).expect("valid utf8 base64");
        assert_eq!(decoded, r#"{"courseName":"高等数学"}"#);
    }

    #[test]
    fn parses_backend_courses_response_and_merges_cookies() {
        let resp = json!({
            "ok": true,
            "sessionValid": true,
            "displayName": "王小明",
            "schoolName": "哈尔滨工程大学",
            "courses": [
                {
                    "title": "大学物理思维导引（下）",
                    "url": "https://studyvideoh5.zhihuishu.com/stuStudy?recruitAndCourseId=abc123",
                    "courseType": "智慧共享课",
                    "teacher": "姜海丽",
                    "school": "哈尔滨工程大学",
                    "progress": "95.5%"
                },
                {
                    "title": "劳动教育",
                    "url": "https://hike.zhihuishu.com/aidedteaching/sourceLearning/sourceLearning?courseId=11497949",
                    "courseType": "翻转 / 智慧课",
                    "teacher": "曾富珍",
                    "progress": "0%"
                }
            ],
            "cookies": [
                {
                    "name": "SESSION",
                    "value": "new-online-sess",
                    "domain": "onlineservice-api.zhihuishu.com",
                    "path": "/"
                }
            ]
        });
        let parsed = parse_backend_courses_response(&resp);
        assert!(parsed.session_valid);
        assert_eq!(parsed.display_name, "王小明");
        assert_eq!(parsed.school_name, "哈尔滨工程大学");
        assert_eq!(parsed.courses.len(), 2);
        assert_eq!(parsed.courses[0].course_type, "智慧共享课");
        assert_eq!(parsed.courses[1].course_type, "翻转 / 智慧课");
        assert!(!parsed.courses[0].enabled);
        assert!(!parsed.courses[1].enabled);

        let base = vec![
            PlaywrightCookie {
                name: "SESSION".into(),
                value: "old-online-sess".into(),
                domain: "onlineservice-api.zhihuishu.com".into(),
                path: "/".into(),
                expires: None,
                http_only: true,
                secure: true,
                same_site: None,
            },
            PlaywrightCookie {
                name: "SESSION".into(),
                value: "hike-sess".into(),
                domain: "hikeservice.zhihuishu.com".into(),
                path: "/".into(),
                expires: None,
                http_only: true,
                secure: true,
                same_site: None,
            },
        ];
        let merged = merge_cookies(&base, &parsed.cookies);
        assert_eq!(merged.len(), 2);
        assert_eq!(merged[0].value, "new-online-sess");
        assert!(merged[0].http_only);
        assert!(merged[0].secure);
        assert_eq!(merged[1].value, "hike-sess");
    }

    #[test]
    fn merge_cookies_preserves_metadata_without_downgrade() {
        let base = vec![
            PlaywrightCookie {
                name: "CASTGC".into(),
                value: "tgt-1".into(),
                domain: ".zhihuishu.com".into(),
                path: "/".into(),
                expires: Some(1893456000.0),
                http_only: true,
                secure: true,
                same_site: Some("Lax".into()),
            },
            PlaywrightCookie {
                name: "SESSION".into(),
                value: "old-sess".into(),
                domain: "onlineservice-api.zhihuishu.com".into(),
                path: "/".into(),
                expires: Some(1893456500.0),
                http_only: true,
                secure: true,
                same_site: Some("None".into()),
            },
        ];
        let updates = vec![
            PlaywrightCookie {
                name: "CASTGC".into(),
                value: "tgt-1".into(),
                domain: ".zhihuishu.com".into(),
                path: "/".into(),
                expires: None,
                http_only: false,
                secure: false,
                same_site: None,
            },
            PlaywrightCookie {
                name: "SESSION".into(),
                value: "new-sess".into(),
                domain: "onlineservice-api.zhihuishu.com".into(),
                path: "/".into(),
                expires: None,
                http_only: false,
                secure: false,
                same_site: None,
            },
        ];
        let merged = merge_cookies(&base, &updates);
        assert_eq!(merged.len(), 2);
        assert_eq!(merged[0].value, "tgt-1");
        assert_eq!(merged[0].expires, Some(1893456000.0));
        assert!(merged[0].http_only);
        assert!(merged[0].secure);
        assert_eq!(merged[0].same_site.as_deref(), Some("Lax"));

        assert_eq!(merged[1].value, "new-sess");
        assert_eq!(merged[1].expires, Some(1893456500.0));
        assert!(merged[1].http_only);
        assert!(merged[1].secure);
        assert_eq!(merged[1].same_site.as_deref(), Some("None"));
    }

    #[test]
    fn session_manager_isolates_cancellation_across_overlapping_attempts() {
        let mgr = ZhsSessionManager::new();
        let (_sid1, cancel1) = mgr.start_attempt();
        assert!(!cancel1.load(Ordering::SeqCst));

        let (sid2, cancel2) = mgr.start_attempt();
        assert!(cancel1.load(Ordering::SeqCst));
        assert!(!cancel2.load(Ordering::SeqCst));

        mgr.cancel();
        assert!(cancel2.load(Ordering::SeqCst));

        let (sid3, cancel3) = mgr.start_attempt();
        assert_ne!(sid2, sid3);
        assert!(cancel2.load(Ordering::SeqCst));
        assert!(!cancel3.load(Ordering::SeqCst));
    }

    #[test]
    fn session_manager_finish_ignores_stale_session_id() {
        let mgr = ZhsSessionManager::new();
        let job1 = Arc::new(Job::create().unwrap());
        let job2 = Arc::new(Job::create().unwrap());
        let sid1 = mgr.begin(job1);
        let sid2 = mgr.begin(job2);
        assert_ne!(sid1, sid2);

        mgr.finish(sid1);
        assert_eq!(mgr.active_session_id(), Some(sid2));

        mgr.finish(sid2);
        assert_eq!(mgr.active_session_id(), None);
    }

    #[test]
    fn merge_and_save_session_config_errors_and_preserves_corrupt_config() {
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let base_dir = std::env::temp_dir().join(format!("autovisor_t14_zhs_{nanos}"));
        fs::create_dir_all(&base_dir).unwrap();
        let config_path = base_dir.join("config.ini");
        let corrupt_bytes = b"[user-account]\nusername = keepme\n\0corrupt";
        fs::write(&config_path, corrupt_bytes).unwrap();

        let req = LoginRequest {
            mode: "cookie".to_string(),
            username: String::new(),
            school_id: String::new(),
            school_name: String::new(),
            student_id: String::new(),
            password: String::new(),
            browser_exe: String::new(),
            proxy: String::new(),
            remember_credentials: false,
            use_saved_password: false,
        };
        let res = merge_and_save_session_config(&base_dir, &req, None, Vec::new(), None);
        assert!(res.is_err());
        assert_eq!(fs::read(&config_path).unwrap(), corrupt_bytes);

        let _ = fs::remove_dir_all(&base_dir);
    }

    #[test]
    fn merge_and_save_session_config_syncs_student_credentials_and_clears_stale_phone() {
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let base_dir = std::env::temp_dir().join(format!("autovisor_student_sync_{nanos}"));
        fs::create_dir_all(&base_dir).unwrap();

        // Seed stale phone credentials first
        let phone_req = LoginRequest {
            mode: "phone".to_string(),
            username: "13800138000".to_string(),
            school_id: String::new(),
            school_name: String::new(),
            student_id: String::new(),
            password: "phone-pw".to_string(),
            browser_exe: String::new(),
            proxy: String::new(),
            remember_credentials: true,
            use_saved_password: false,
        };
        let saved_phone =
            merge_and_save_session_config(&base_dir, &phone_req, None, Vec::new(), None).unwrap();
        assert_eq!(saved_phone.login_mode, "phone");
        assert_eq!(saved_phone.username, "13800138000");
        assert_eq!(saved_phone.password, "phone-pw");

        // Switch to student login with remember_credentials = true
        let student_req = LoginRequest {
            mode: "student".to_string(),
            username: String::new(),
            school_id: "1001".to_string(),
            school_name: "清华大学".to_string(),
            student_id: "20240001".to_string(),
            password: "student-pw".to_string(),
            browser_exe: String::new(),
            proxy: String::new(),
            remember_credentials: true,
            use_saved_password: false,
        };
        let saved_student =
            merge_and_save_session_config(&base_dir, &student_req, None, Vec::new(), None).unwrap();
        assert_eq!(saved_student.login_mode, "student");
        assert!(saved_student.username.is_empty());
        assert_eq!(saved_student.school_id, "1001");
        assert_eq!(saved_student.school_name, "清华大学");
        assert_eq!(saved_student.student_id, "20240001");
        assert_eq!(saved_student.password, "student-pw");

        // Student login with remember_credentials = false clears stored credentials
        let student_no_remember = LoginRequest {
            remember_credentials: false,
            ..student_req
        };
        let cleared = merge_and_save_session_config(
            &base_dir,
            &student_no_remember,
            None,
            Vec::new(),
            None,
        )
        .unwrap();
        assert_eq!(cleared.login_mode, "student");
        assert!(cleared.username.is_empty());
        assert!(cleared.school_name.is_empty());
        assert!(cleared.student_id.is_empty());
        assert!(cleared.password.is_empty());

        let _ = fs::remove_dir_all(&base_dir);
    }
}
