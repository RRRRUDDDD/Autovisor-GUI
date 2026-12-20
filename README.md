<div align="center">

<img src="gui/public/logo.svg" width="96" alt="Autovisor GUI">

# Autovisor GUI

**知到 / 智慧树自动学习桌面客户端**

登录 → 选课 → 一键开始，进度、日志一目了然！

[![Release](https://img.shields.io/badge/release-v1.4.0-2563eb)](https://github.com/RRRRUDDDD/Autovisor-GUI/releases)
[![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux-lightgrey)](#-下载)
[![License](https://img.shields.io/badge/license-MIT-green)](LICENSE)

[**下载**](https://github.com/RRRRUDDDD/Autovisor-GUI/releases) · [使用手册](docs/USER_GUIDE.md) · [常见问题](#-常见问题) · [反馈](https://github.com/RRRRUDDDD/Autovisor-GUI/issues)

</div>

---

## ✨ 功能

- 🎬 **自动刷课**：支持共享课、翻转课、校内课、AI 智慧课，自动切换课时
- 📝 **自动答题**：作业、考试、课中弹题都能处理，可以接入大模型和题库
- 🧩 **自动过验证**：滑块、点选验证码自动处理，处理不了时会提醒你
- 🙈 **后台运行**：浏览器可以隐藏，`Ctrl+Alt+H` 随时切换显示
- 🔔 **消息推送**：支持系统通知、Server 酱、Bark、Telegram 等
- 🔒 **本地运行**：所有数据只保存在你的电脑上

👉 支持的课程类型和每个开关的说明，请看 [使用手册](docs/USER_GUIDE.md)。

## 📦 下载

前往 [Releases](https://github.com/RRRRUDDDD/Autovisor-GUI/releases) 下载：

| 系统 | 推荐下载 |
| --- | --- |
| Windows | `Setup-…-windows-x64.exe`（安装版）或 `…-windows-amd64.zip`（便携版） |
| macOS | `…-macos-arm64.dmg`（M 系列芯片）或 `…-macos-x64.dmg`（Intel） |
| Linux | `…-linux-amd64.deb` 或 `…-linux-amd64.tar.gz` |

> [!NOTE]
> 电脑上需要装有 **Chrome 或 Edge**（其他 Chromium 内核浏览器也可以）。

## 🚀 快速上手

1. **登录**：选择手机号、学号或扫码登录
2. **选课**：程序会自动拉取你的课程，勾选要学的课
3. **开始**：选择运行模式（标准学习 / 复习刷分 / 仅做题），点击开始
4. **挂机**：在监控页查看进度；需要手动验证时会弹出浏览器并提醒你

> [!TIP]
> **想让它自动答题？** 在「系统设置 → 答题与 AI」中填写大模型的 API Key 即可，DeepSeek、通义千问、Kimi、GPT、Claude 等都可以用。[配置说明 →](docs/USER_GUIDE.md#大模型与题库)

## ❓ 常见问题

<details>
<summary><b>提示「内置学习引擎异常」</b></summary>

点击「重试启动引擎」。如果反复失败，多半是安全软件拦截了程序，把程序目录加入信任列表即可。

Linux 发行包需要 glibc 2.35+（Ubuntu 22.04 及以上）。

</details>

<details>
<summary><b>检测不到浏览器</b></summary>

在登录页点「选择浏览器」，手动选择 `chrome.exe` 或 `msedge.exe`。

</details>

<details>
<summary><b>登录后没有识别到课程</b></summary>

点击「刷新课程」；如果还是没有，用「手动补充链接」粘贴课程的**播放页**地址。

</details>

<details>
<summary><b>课程卡住不动</b></summary>

不要**最小化**学习浏览器，否则页面会暂停。需要后台运行时，请开启「隐藏浏览器窗口」或按 `Ctrl+Alt+H`。

如果还是卡住，请到 [Issues](https://github.com/RRRRUDDDD/Autovisor-GUI/issues) 反馈，并附上课程类型和日志。

</details>

<details>
<summary><b>想取消自动关机 / 彻底重置</b></summary>

- 取消关机：在倒计时期间点击「取消关机」，或运行 `shutdown /a`
- 彻底重置：删除 [数据目录](docs/USER_GUIDE.md#数据目录) 后重新启动

</details>

## 🛠️ 开发者

技术栈为 Tauri 2 + React + Python/Playwright。开发、构建和命令行模式的说明，请看 [开发指南](docs/DEVELOPMENT.md) 和 [命令行模式](docs/USER_GUIDE.md#命令行--服务器模式)。

## 👥 贡献者

感谢所有为本项目做出贡献的开发者！点击头像墙可查看完整贡献统计：

<a href="https://github.com/RRRRUDDDD/Autovisor-GUI/graphs/contributors">
  <img src="https://contrib.rocks/image?repo=RRRRUDDDD/Autovisor-GUI" alt="Autovisor GUI Contributors" />
</a>

## 🙏 致谢

本项目的开发参考并受益于以下优秀的开源项目，在此表示衷心感谢：

| 项目 | 说明 |
| --- | --- |
| [CXRunfree/Autovisor](https://github.com/CXRunfree/Autovisor) | 基于 Playwright 的智慧树自动化学习程序，本项目的起点 |
| [VermiIIi0n/fuckZHS](https://github.com/VermiIIi0n/fuckZHS) | 智慧树刷课脚本 |
| [pjm314159/zhs](https://github.com/pjm314159/zhs) | 智慧树公开接口字段文档参考 |

## 📄 许可证与声明

本项目基于 [MIT License](LICENSE) 开源。

> [!WARNING]
> 本程序**仅供学习和研究使用**，请勿用于商业或非法用途。使用者应遵守所在学校及平台的相关规定，因使用本程序产生的一切后果由使用者自行承担。

<div align="center">

如果这个项目对你有帮助，欢迎点个 **Star** ⭐

</div>
