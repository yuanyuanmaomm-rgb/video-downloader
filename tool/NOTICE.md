# 开源组件归属声明

本项目在实现中复用、依赖了以下开源项目，特此声明。

---

## 1. yt-dlp

- 项目：https://github.com/yt-dlp/yt-dlp
- 许可：Unlicense（公共领域）
- 用途：视频解析与下载引擎。`app.py` 通过子进程调用 `yt-dlp` 命令行完成元信息解析（`-J`）与下载（`-f` / `-o` / `--merge-output-format`）。
- 本机版本：2026.08.19

## 2. Jackjnz/videodowload（Jack叔叔视频下载器）

- 项目：https://github.com/Jackjnz/videodowload
- 许可：MIT
- 用途：以下四个模块直接复用自该项目，未做逻辑修改（仅可能因路径调整而复制到同目录）：
  - `url_converter.py` —— URL 规范化（抖音 `modal_id` 转标准视频地址、B站追踪参数清理）
  - `douyin_helper.py` —— 抖音多策略 Cookie 下载
  - `xiaohongshu_helper.py` —— 小红书多策略 Cookie 下载
  - `base_helper.py` —— 子进程执行与进度解析
- 另外参考了该项目「按成功率排序依次尝试 chrome / edge / firefox / 无 cookie」的策略思路，在 `app.py` 的 `COOKIE_SITES` 逻辑中实现。

MIT 许可要求保留原始版权与许可声明。原始项目的完整声明请见上述仓库。

## 3. FFmpeg

- 项目：https://ffmpeg.org
- 许可：LGPL / GPL（取决于编译选项）
- 用途：合并分离的视频流与音频流、音频转码。通过命令行调用，未链接其代码。

## 4. Python 依赖

- Flask（BSD-3-Clause）—— Web 服务
- requests（Apache-2.0）—— 页面抓取与直链下载

---

## 本项目新增部分

`app.py` 中的解析调度（三通道：抖音免登录 / yt-dlp 引擎 / 页面嗅探）、**抖音 ttwid 访客通道与分享页 SSR 解析**、媒体 URL 提取与规范化、任务队列与并发调度、进度回传、图片代理，以及 `templates/index.html`、`static/app.css`、`static/app.js`、`启动.bat`，为本次新编写。

### 关于抖音通道

抖音免登录解析使用的是抖音面向普通访客下发的 `ttwid` 标识（通过其公开注册端点获取），不涉及任何账号凭据、不绕开登录鉴权、不破解加密。该标识由平台主动发放给未登录访客，用于区分请求来源。

`playwm` → `play` 的替换属于社区长期公开的已知规律，本工具仅将其用于生成无水印版本。

这条通道的可用性完全取决于平台策略，随时可能失效。

---

## 使用限制

上述开源项目的许可不构成对下载内容的授权。请仅下载你有权保存的内容，遵守各平台服务条款与著作权法。

本工具不提供批量抓取、账号信息获取或内容再分发能力。下载他人作品仅限个人学习、离线观看，不得用于搬运、二次发布或商业用途。
