use crate::config::{save_config_to_dir, AutovisorConfig};
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::OnceLock;
use std::time::UNIX_EPOCH;

#[derive(Debug, Clone)]
pub enum BackendLaunchSpec {
    FrozenExe(PathBuf),
    PythonScript { python: PathBuf, script: PathBuf },
}

#[derive(Debug, Clone)]
pub struct AppPaths {
    pub data_dir: PathBuf,
    pub resources_dir: PathBuf,
    pub backend_launch: Option<BackendLaunchSpec>,
    pub is_portable: bool,
}

pub fn current_platform() -> &'static str {
    #[cfg(windows)]
    {
        "windows"
    }
    #[cfg(target_os = "macos")]
    {
        "macos"
    }
    #[cfg(all(unix, not(target_os = "macos")))]
    {
        "linux"
    }
    #[cfg(not(any(windows, unix)))]
    {
        "unknown"
    }
}

pub(crate) fn backend_binary_name() -> &'static str {
    #[cfg(windows)]
    {
        "autovisor-backend.exe"
    }
    #[cfg(not(windows))]
    {
        "autovisor-backend"
    }
}

pub fn appdata_dir() -> PathBuf {
    #[cfg(windows)]
    {
        if let Ok(appdata) = std::env::var("APPDATA") {
            if !appdata.trim().is_empty() {
                let dir = PathBuf::from(appdata).join("com.autovisor.gui");
                let _ = fs::create_dir_all(&dir);
                return dir;
            }
        }
    }
    #[cfg(target_os = "macos")]
    {
        if let Ok(home) = std::env::var("HOME") {
            if !home.trim().is_empty() {
                let dir = PathBuf::from(home)
                    .join("Library")
                    .join("Application Support")
                    .join("com.autovisor.gui");
                let _ = fs::create_dir_all(&dir);
                return dir;
            }
        }
    }
    #[cfg(all(unix, not(target_os = "macos")))]
    {
        if let Ok(xdg) = std::env::var("XDG_CONFIG_HOME") {
            if !xdg.trim().is_empty() {
                let dir = PathBuf::from(xdg).join("com.autovisor.gui");
                let _ = fs::create_dir_all(&dir);
                return dir;
            }
        }
        if let Ok(home) = std::env::var("HOME") {
            if !home.trim().is_empty() {
                let dir = PathBuf::from(home)
                    .join(".config")
                    .join("com.autovisor.gui");
                let _ = fs::create_dir_all(&dir);
                return dir;
            }
        }
    }
    std::env::current_exe()
        .ok()
        .and_then(|p| p.parent().map(Path::to_path_buf))
        .unwrap_or_else(|| PathBuf::from("."))
}

fn dir_is_writable(dir: &Path) -> bool {
    if fs::create_dir_all(dir).is_err() {
        return false;
    }
    let probe = dir.join(".autovisor_write_test");
    if fs::write(&probe, b"ok").is_ok() {
        let _ = fs::remove_file(&probe);
        true
    } else {
        false
    }
}

pub(crate) fn find_frozen_backend(exe_dir: &Path) -> Option<(PathBuf, PathBuf)> {
    let bin = backend_binary_name();
    let mut candidates = vec![
        exe_dir.join("runtime").join(bin),
        exe_dir.join("resources").join("runtime").join(bin),
        exe_dir.join("backend").join(bin),
        exe_dir.join(bin),
    ];
    // macOS .app bundle (Contents/MacOS/<exe> -> Contents/Resources/runtime/autovisor-backend)
    // and Linux .deb / system install (/usr/bin/<exe> -> /usr/lib/<app>/runtime/autovisor-backend)
    if let Some(parent) = exe_dir.parent() {
        candidates.push(parent.join("Resources").join("runtime").join(bin));
        candidates.push(parent.join("Resources").join("resources").join("runtime").join(bin));
        for lib_subdir in ["Autovisor GUI", "autovisor-gui"] {
            candidates.push(parent.join("lib").join(lib_subdir).join("runtime").join(bin));
            candidates.push(
                parent
                    .join("lib")
                    .join(lib_subdir)
                    .join("resources")
                    .join("runtime")
                    .join(bin),
            );
        }
    }
    for exe in candidates {
        if exe.is_file() {
            let parent = exe.parent().unwrap_or(exe_dir);
            let res = if parent.join("resources").is_dir() {
                parent.join("resources")
            } else {
                parent.to_path_buf()
            };
            return Some((exe, res));
        }
    }
    None
}

fn find_dev_backend(start: &Path) -> Option<(PathBuf, PathBuf, PathBuf)> {
    let mut cursor = Some(start);
    for _ in 0..8 {
        if let Some(dir) = cursor {
            let direct = dir.join("backend_server.py");
            let nested = dir.join("Autovisor").join("backend_server.py");
            let repo_root = if direct.is_file() {
                Some(dir.to_path_buf())
            } else if nested.is_file() {
                Some(dir.join("Autovisor"))
            } else {
                None
            };
            if let Some(root) = repo_root {
                #[cfg(windows)]
                let python = {
                    let venv_py = root.join(".venv").join("Scripts").join("python.exe");
                    if venv_py.is_file() {
                        venv_py
                    } else {
                        PathBuf::from("python")
                    }
                };
                #[cfg(not(windows))]
                let python = {
                    let venv_py = root.join(".venv").join("bin").join("python");
                    let venv_py3 = root.join(".venv").join("bin").join("python3");
                    if venv_py.is_file() {
                        venv_py
                    } else if venv_py3.is_file() {
                        venv_py3
                    } else {
                        PathBuf::from("python3")
                    }
                };
                let res = root.join("resources");
                return Some((root, res, python));
            }
            cursor = dir.parent();
        }
    }
    None
}

const DEFAULT_MIRRORS_JSON: &str = r#"{
  "Huawei": "https://mirrors.huaweicloud.com/repository/pypi",
  "Aliyun": "https://mirrors.aliyun.com/pypi",
  "Tsinghua": "https://pypi.tuna.tsinghua.edu.cn",
  "Official": "https://pypi.org"
}
"#;

pub(crate) fn ensure_data_dir_initialized(data_dir: &Path, resources_dir: Option<&Path>) {
    let data_subdir = data_dir.join("data");
    let _ = fs::create_dir_all(&data_subdir);
    let _ = fs::create_dir_all(data_dir.join("logs"));
    let mirrors_path = data_subdir.join("mirrors.json");
    if !mirrors_path.is_file() {
        let copied = resources_dir
            .map(|dir| dir.join("mirrors.json"))
            .filter(|src| src.is_file())
            .and_then(|src| fs::copy(src, &mirrors_path).ok())
            .is_some();
        if !copied {
            let _ = fs::write(&mirrors_path, DEFAULT_MIRRORS_JSON);
        }
    }
    let cfg_path = data_dir.join("config.ini");
    if !cfg_path.is_file() {
        let mut default_cfg = AutovisorConfig::default();
        if let Ok(raw) = fs::read_to_string(&mirrors_path) {
            if let Ok(parsed) = serde_json::from_str::<std::collections::BTreeMap<String, String>>(
                raw.trim_start_matches('\u{feff}'),
            ) {
                if !parsed.is_empty() {
                    default_cfg.mirrors = parsed;
                }
            }
        }
        let _ = save_config_to_dir(data_dir, &default_cfg);
    }
}

pub(crate) fn resolve_frozen_data_dir(exe_dir: &Path) -> (PathBuf, bool) {
    let portable_marker = exe_dir.join(".portable");
    let portable_data = exe_dir.join("userdata");
    if portable_marker.is_file() && dir_is_writable(&portable_data) {
        (portable_data, true)
    } else {
        (appdata_dir().join("userdata"), false)
    }
}

static APP_PATHS_CACHE: OnceLock<AppPaths> = OnceLock::new();

pub fn resolve_app_paths() -> &'static AppPaths {
    APP_PATHS_CACHE.get_or_init(resolve_app_paths_uncached)
}

fn resolve_app_paths_uncached() -> AppPaths {
    if let Ok(exe) = std::env::current_exe() {
        if let Some(exe_dir) = exe.parent() {
            // 调试开发模式（tauri dev / target/debug）：优先使用仓库最新 Python 源码，
            // 避免被 target/debug/runtime 中残留的旧版打包后端劫持。
            #[cfg(debug_assertions)]
            if let Some((repo_root, resources_dir, python)) = find_dev_backend(exe_dir) {
                let script = repo_root.join("backend_server.py");
                ensure_data_dir_initialized(&repo_root, Some(&resources_dir));
                return AppPaths {
                    data_dir: repo_root,
                    resources_dir,
                    backend_launch: Some(BackendLaunchSpec::PythonScript { python, script }),
                    is_portable: false,
                };
            }

            // 1. 生产/安装模式：优先查找内置后端；仅存在 .portable 标记文件且可写时使用便携目录
            if let Some((backend_exe, resources_dir)) = find_frozen_backend(exe_dir) {
                let (data_dir, is_portable) = resolve_frozen_data_dir(exe_dir);
                ensure_data_dir_initialized(&data_dir, Some(&resources_dir));
                return AppPaths {
                    data_dir,
                    resources_dir,
                    backend_launch: Some(BackendLaunchSpec::FrozenExe(backend_exe)),
                    is_portable,
                };
            }

            // 2. 开发模式：从 exe 目录向上查找仓库 backend_server.py
            #[cfg(not(debug_assertions))]
            if let Some((repo_root, resources_dir, python)) = find_dev_backend(exe_dir) {
                let script = repo_root.join("backend_server.py");
                ensure_data_dir_initialized(&repo_root, Some(&resources_dir));
                return AppPaths {
                    data_dir: repo_root,
                    resources_dir,
                    backend_launch: Some(BackendLaunchSpec::PythonScript { python, script }),
                    is_portable: false,
                };
            }
        }
    }

    // 3. 开发模式兜底：从当前工作目录向上查找
    if let Ok(cwd) = std::env::current_dir() {
        if let Some((repo_root, resources_dir, python)) = find_dev_backend(&cwd) {
            let script = repo_root.join("backend_server.py");
            ensure_data_dir_initialized(&repo_root, Some(&resources_dir));
            return AppPaths {
                data_dir: repo_root,
                resources_dir,
                backend_launch: Some(BackendLaunchSpec::PythonScript { python, script }),
                is_portable: false,
            };
        }
    }

    // 4. 缺失内置后端组件时仍保证 data_dir 可用，避免配置/登录逻辑崩溃
    let fallback_data = appdata_dir().join("userdata");
    ensure_data_dir_initialized(&fallback_data, None);
    AppPaths {
        data_dir: fallback_data.clone(),
        resources_dir: fallback_data,
        backend_launch: None,
        is_portable: false,
    }
}

pub fn inspect_cookies(base_dir: &Path) -> (bool, usize, Option<u64>) {
    let cookie_file = base_dir.join("data").join("cookies.json");
    if !cookie_file.is_file() {
        return (false, 0, None);
    }
    let modified = fs::metadata(&cookie_file)
        .ok()
        .and_then(|m| m.modified().ok())
        .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
        .map(|d| d.as_secs());
    let count = fs::read_to_string(&cookie_file)
        .ok()
        .and_then(|raw| serde_json::from_str::<Vec<serde::de::IgnoredAny>>(&raw).ok())
        .map(|arr| arr.len())
        .unwrap_or(0);
    (count > 0, count, modified)
}
