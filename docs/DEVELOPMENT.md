# 开发指南

> 返回 [README](../README.md)

## 架构

```mermaid
flowchart LR
    subgraph App["Autovisor GUI"]
        UI["前端<br/>React + Tailwind"]
        Host["宿主<br/>Tauri 2 / Rust"]
    end
    Engine["学习引擎<br/>Python + Playwright"]
    B1["本机浏览器<br/>(登录)"]
    B2["学习浏览器"]

    UI <-->|"IPC"| Host
    Host -->|"托管进程"| Engine
    Host <-->|"HTTP + SSE"| Engine
    Host -->|"CDP"| B1
    Engine -->|"Playwright"| B2
```

| 层 | 技术 | 职责 |
| --- | --- | --- |
| 前端 | React 18 · Tailwind · Vite | 界面、配置、日志展示 |
| 宿主 | Tauri 2 · Rust | 窗口 / 托盘、浏览器检测、登录、凭据存储、引擎生命周期 |
| 引擎 | Python · Playwright · OpenCV · SQLite | 课程解析、播放、验证码、作业考试、题库、推送 |

宿主启动时通过 `stdin` 传递随机令牌并拉起引擎，再通过 SSE 接收进度。进程树由 Windows Job Object 管理，关闭窗口后不会留下残留进程。

## 目录结构

```text
gui/
├── src/              React 前端（components / hooks / lib）
└── src-tauri/        Rust 宿主
modules/              引擎核心模块
backend_server.py     引擎入口
Autovisor.py          命令行入口
resources/  data/     脚本资源、大模型预设、配置模板
docs/                 接口 / IPC 契约文档
tests/                Python 单元测试
```

## 环境准备

| 工具 | 版本 |
| --- | --- |
| Python | 3.10 – 3.13（推荐 [uv](https://docs.astral.sh/uv/)） |
| Node.js | 20+ |
| Rust | stable + [Tauri 系统依赖](https://tauri.app/start/prerequisites/) |

## 启动

```powershell
uv sync
cd gui
npm install
npm run tauri dev
```

> [!TIP]
> 只调试界面时，可以运行 `npm run dev`，在浏览器中使用演示数据。

## 测试

```powershell
uv run --no-sync python -m unittest discover -s tests -v
cd gui; npm run lint; npm test; npm run build
cd src-tauri; cargo clippy --all-targets -- -D warnings; cargo test
```

CI 会在 Windows / macOS / Ubuntu 上运行以上全部检查。

## 打包

```powershell
cd gui
powershell -ExecutionPolicy Bypass -File .\build-portable.ps1    # 便携版
powershell -ExecutionPolicy Bypass -File .\build-installer.ps1   # 安装版
```

加 `-SkipBackendBuild` 参数可以复用已经构建好的引擎。

> [!IMPORTANT]
> 发版前请确保以下四处的版本号一致：`modules/version.py`、`gui/package.json`、`gui/src-tauri/Cargo.toml`、`gui/src-tauri/tauri.conf.json`。
