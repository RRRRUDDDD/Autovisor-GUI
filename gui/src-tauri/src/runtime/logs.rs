use crate::error::AppError;
use serde::{Deserialize, Serialize};
use std::fs;
use std::path::Path;
use std::time::{SystemTime, UNIX_EPOCH};

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct LogFileItem {
    pub name: String,
    pub path: String,
    pub size_bytes: u64,
    pub size_label: String,
    pub modified_at: String,
    pub modified_epoch: u64,
}

fn format_size(bytes: u64) -> String {
    if bytes < 1024 {
        format!("{bytes} B")
    } else if bytes < 1024 * 1024 {
        format!("{:.1} KB", bytes as f64 / 1024.0)
    } else {
        format!("{:.1} MB", bytes as f64 / (1024.0 * 1024.0))
    }
}

fn system_time_epoch(st: SystemTime) -> u64 {
    st.duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0)
}

pub fn list_log_files(base_dir: &Path) -> Vec<LogFileItem> {
    let logs_dir = base_dir.join("logs");
    let Ok(entries) = fs::read_dir(logs_dir) else {
        return Vec::new();
    };
    let mut items: Vec<LogFileItem> = entries
        .flatten()
        .filter_map(|entry| {
            let path = entry.path();
            if !path.is_file() {
                return None;
            }
            let name = entry.file_name().to_string_lossy().to_string();
            let meta = entry.metadata().ok()?;
            let size_bytes = meta.len();
            let modified_epoch = meta.modified().map(system_time_epoch).unwrap_or(0);
            Some(LogFileItem {
                name,
                path: path.to_string_lossy().to_string(),
                size_bytes,
                size_label: format_size(size_bytes),
                modified_at: String::new(),
                modified_epoch,
            })
        })
        .collect();
    items.sort_by(|a, b| {
        b.modified_epoch
            .cmp(&a.modified_epoch)
            .then_with(|| b.name.cmp(&a.name))
    });
    items
}

pub fn read_log_tail(path: &Path, max_bytes: u64) -> Result<String, AppError> {
    use std::io::{Read, Seek, SeekFrom};
    let mut file = fs::File::open(path).map_err(|e| AppError::io(format!("无法打开日志文件: {e}")))?;
    let len = file
        .metadata()
        .map_err(|e| AppError::io(format!("读取文件信息失败: {e}")))?
        .len();
    let truncated = len > max_bytes;
    let mut prefix = String::new();
    if truncated {
        file.seek(SeekFrom::Start(len - max_bytes))
            .map_err(|e| AppError::io(format!("定位日志失败: {e}")))?;
        prefix = format!(
            "...（文件共 {}，仅显示末尾 {}）...\n\n",
            format_size(len),
            format_size(max_bytes)
        );
    }
    let mut buf = Vec::new();
    file.read_to_end(&mut buf)
        .map_err(|e| AppError::io(format!("读取日志失败: {e}")))?;
    // 截断起点可能落在多字节 UTF-8 字符中间，跳过最多 3 个前导 continuation bytes (10xxxxxx)
    let slice = if truncated {
        let skip = buf
            .iter()
            .take(3)
            .take_while(|&&b| (b & 0b1100_0000) == 0b1000_0000)
            .count();
        &buf[skip..]
    } else {
        &buf[..]
    };
    let content = String::from_utf8_lossy(slice);
    Ok(format!("{prefix}{content}"))
}

pub fn read_log_tail_scoped(
    base_dir: &Path,
    requested_path: &Path,
    max_bytes: u64,
) -> Result<String, AppError> {
    let logs_dir = base_dir.join("logs");
    let canonical_logs_dir =
        fs::canonicalize(&logs_dir).map_err(|_| AppError::io("仅允许读取日志目录下的文件"))?;
    let canonical_file = fs::canonicalize(requested_path)
        .map_err(|_| AppError::io("仅允许读取日志目录下的文件"))?;
    if !canonical_file.starts_with(&canonical_logs_dir) || !canonical_file.is_file() {
        return Err(AppError::io("仅允许读取日志目录下的文件"));
    }
    read_log_tail(&canonical_file, max_bytes)
}
