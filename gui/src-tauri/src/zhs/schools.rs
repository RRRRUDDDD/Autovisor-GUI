use crate::backend::lock_unpoisoned;
use crate::error::AppError;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::sync::{Arc, Mutex, OnceLock};
use std::time::Duration;

const SCHOOL_LIST_URL: &str = "https://passport.zhihuishu.com/user/getAllSchool";
const SCHOOL_USER_AGENT: &str = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/149.0.0.0 Safari/537.36";

struct CachedSchool {
    item: SchoolItem,
    name_lower: String,
}

static SCHOOL_CACHE: OnceLock<Mutex<Option<Arc<Vec<CachedSchool>>>>> = OnceLock::new();
static SCHOOL_FETCH_LOCK: OnceLock<tauri::async_runtime::Mutex<()>> = OnceLock::new();
static DIRECT_SCHOOL_CLIENT: OnceLock<reqwest::Client> = OnceLock::new();

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct SchoolItem {
    pub school_id: String,
    pub name: String,
    pub letter: String,
}

fn parse_school_list(body: &Value) -> Vec<CachedSchool> {
    let mut parsed = Vec::new();
    if let Some(arr) = body.get("listSchool").and_then(|v| v.as_array()) {
        parsed.reserve(arr.len());
        for item in arr {
            let name = item
                .get("name")
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .trim()
                .to_string();
            let school_id = match item.get("schoolId") {
                Some(Value::Number(n)) => n.to_string(),
                Some(Value::String(s)) => s.trim().to_string(),
                _ => String::new(),
            };
            let letter = item
                .get("letter")
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .trim()
                .to_lowercase();
            if !name.is_empty() && !school_id.is_empty() {
                let name_lower = name.to_lowercase();
                parsed.push(CachedSchool {
                    item: SchoolItem {
                        school_id,
                        name,
                        letter,
                    },
                    name_lower,
                });
            }
        }
    }
    parsed
}

fn filter_schools(schools: &[CachedSchool], query: &str) -> Vec<SchoolItem> {
    let q = query.trim().to_lowercase();
    if q.is_empty() {
        return schools.iter().take(25).map(|c| c.item.clone()).collect();
    }

    let mut exact = Vec::new();
    let mut prefix = Vec::new();
    let mut contains = Vec::new();
    for entry in schools {
        if entry.name_lower == q {
            exact.push(&entry.item);
        } else if entry.name_lower.starts_with(&q) || entry.item.letter == q {
            prefix.push(&entry.item);
        } else if entry.name_lower.contains(&q) {
            contains.push(&entry.item);
        }
    }
    let mut out = Vec::with_capacity(30);
    for bucket in [exact, prefix, contains] {
        for item in bucket {
            if out.len() >= 30 {
                break;
            }
            out.push(item.clone());
        }
        if out.len() >= 30 {
            break;
        }
    }
    out
}

fn school_http_client(proxy: &str) -> Result<reqwest::Client, AppError> {
    let trimmed_proxy = proxy.trim();
    if trimmed_proxy.is_empty() {
        let client = DIRECT_SCHOOL_CLIENT.get_or_init(|| {
            reqwest::Client::builder()
                .timeout(Duration::from_secs(12))
                .user_agent(SCHOOL_USER_AGENT)
                .build()
                .expect("failed to build school list client")
        });
        return Ok(client.clone());
    }
    let mut builder = reqwest::Client::builder()
        .timeout(Duration::from_secs(12))
        .user_agent(SCHOOL_USER_AGENT);
    if let Ok(p) = reqwest::Proxy::all(trimmed_proxy) {
        builder = builder.proxy(p);
    }
    builder
        .build()
        .map_err(|e| AppError::backend(format!("初始化 HTTP 客户端失败: {e}")))
}

/// Fetches (and caches) Zhihuishu's school list asynchronously for Student ID login autocomplete.
pub async fn search_schools_async(query: &str, proxy: &str) -> Result<Vec<SchoolItem>, AppError> {
    let cache_mutex = SCHOOL_CACHE.get_or_init(|| Mutex::new(None));
    if let Some(list) = lock_unpoisoned(cache_mutex).as_ref().map(Arc::clone) {
        return Ok(filter_schools(&list, query));
    }

    // 合并冷启动并发请求，避免重复拉取完整学校列表
    let fetch_lock = SCHOOL_FETCH_LOCK.get_or_init(|| tauri::async_runtime::Mutex::new(()));
    let _fetch_guard = fetch_lock.lock().await;
    if let Some(list) = lock_unpoisoned(cache_mutex).as_ref().map(Arc::clone) {
        return Ok(filter_schools(&list, query));
    }

    let client = school_http_client(proxy)?;
    let resp = client
        .post(SCHOOL_LIST_URL)
        .header("Referer", "https://passport.zhihuishu.com/login")
        .send()
        .await
        .map_err(|e| AppError::backend(format!("获取智慧树学校列表失败: {e}")))?;
    let body: Value = resp
        .json()
        .await
        .map_err(|e| AppError::backend(format!("解析智慧树学校列表失败: {e}")))?;
    let parsed = parse_school_list(&body);
    if parsed.is_empty() {
        return Err(AppError::backend("智慧树学校列表为空，请稍后重试"));
    }
    let arc_list = Arc::new(parsed);
    {
        let mut guard = lock_unpoisoned(cache_mutex);
        *guard = Some(Arc::clone(&arc_list));
    }

    Ok(filter_schools(&arc_list, query))
}
