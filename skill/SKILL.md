---
name: video-downloader
description: 用本机「视频下载工具」把视频/图文链接里的内容和文案扒下来存到本地。当用户发来抖音、小红书、B站、快手、微博、视频号、YouTube、TikTok、拼多多等平台的分享链接或整段分享文字，并说「下载这个视频」「把这个存下来」「去水印」「扒一下这个链接的内容」「下载这几条」时使用。支持单条、多条、合集批量逐个下载，输出无水印原片/原图，返回落盘路径与文件大小。
---

# 视频下载器（本机 YT-DLP 引擎）

把链接丢进来，工具自己解析 + 下载，落到工具目录下的 `downloads`。
底层是「视频下载工具」里的 Flask 服务和 yt-dlp 引擎，本技能只是它的无界面外壳，
不重写任何解析逻辑。工具目录由 `scripts/paths.py` 自动定位（环境变量 `VD_TOOL_DIR` 可强制指定）。

## 一条命令搞定「下载这个视频」

```bash
python "<技能目录>/scripts/vd.py" get "<链接或整段分享文字>"
```

- 用 `python` 直接调即可，脚本内部用 `sys.executable` 拉起服务，不需要写死解释器路径。
- 自动确认服务在跑（没跑就后台静默拉起，约 3 秒），自动解析，自动逐条下载，等到文件真正落盘才返回。
- 多个链接就并排写多个参数，会一条一条下完：`get "<链接1>" "<链接2>" "<链接3>"`
- stdout 是纯 JSON，可直接读；stderr 是进度日志。

## 常用参数

| 参数 | 说明 |
| --- | --- |
| `--quality 1080p` | `best` / `1080p` / `720p` / `480p` / `audio`(转 mp3)，默认 `1080p` |
| `--images` | 图文帖顺带把图片也下下来（默认只下视频） |
| `--limit N` | 合集/主页链接里最多下几条，0 = 全部（工具上限 20） |
| `--out "D:\某目录"` | 下载完成后另复制一份到指定目录 |
| `--dry-run` | 只解析出清单，不下载（想先给用户确认时用） |
| `--timeout 1800` | 单条最长等待秒数 |
| `parse "<链接>"` | 只要解析结果（标题/时长/画质/文案/图片地址） |
| `status` | 看服务在不在、yt-dlp 版本、下载目录 |
| `sph-login` | 重新登录元宝（视频号解析凭证过期时用，会弹一个浏览器窗口） |

## 工作流程建议

1. 用户给了链接 → 直接 `get`。默认就下 1080p，别多问。
2. 链接是合集/主页（`videos_found` 很多）→ 先 `--dry-run` 把清单给用户看，确认后再加 `--limit`。
3. 下载完成后按 JSON 里的 `file` 路径回报用户，报「标题 + 大小 + 路径」。
   若用户要预览，把 `file` 交给 present_files。
4. 大文件（几百 MB / 很长）→ 这条命令会跑几分钟，用后台执行（run_in_background）再收结果，别让前台超时。

## 输出长什么样

```json
{
  "ok": true, "quality": "1080p", "downloaded": 2,
  "saved_dir": "<工具目录>\\downloads",
  "results": [{
    "site": "抖音", "title": "…", "author": "…",
    "videos_found": 1, "images_found": 3, "text": "作品文案…",
    "files": [{"ok": true, "title": "…", "status": "done",
               "file": "<工具目录>\\downloads\\xxx_20261110_101814.mp4",
               "size": "12.4 MB", "error": ""}]
  }]
}
```

- `ok: false` 时看 `error` + `hint`，原样转述给用户，别自己编原因。
- 部分成功也算成功：`files` 里逐条有 `ok`，失败的单独说明。

## 各平台脾气（判断故障时用）

- **抖音**：免登录，靠 ttwid 访客标识；失败多半是作品被删/私密，或风控认了旧标识 → 重启服务（删掉 `.state/port` 后重跑）会重新注册。
- **小红书**：靠分享链接里的 `xsec_token`，**几分钟就过期**。打不开就让用户在 App 里重新「分享 → 复制链接」立刻发来，别用电脑浏览器地址栏的地址。
- **拼多多**：接口只对登录用户下发数据，本机没登录就解析不出来。要让用户在工具的「设置」页点「登录拼多多」扫码一次。
- **淘宝/天猫**：未登录读不到商品主图视频，直接告诉用户这条路不通。
- **微信视频号**（`weixin.qq.com/sph/xxx`）：**已支持，但不是走本机服务**，`get` 会自动识别并改走
  `scripts/sph.py`。链路是：元宝解析接口把分享链接换成 `wx_export_id` + `playable_url`
  → 打开预览播放页让页面自己请求 `feed/get_feed_info`，截获带 `encfilekey/token/sign` 的
  CDN 直链 → 带浏览器 UA + `Referer: channels.weixin.qq.com` 下载。
  依赖 `.state/sph_cookie.json`（元宝的 `hy_user`/`hy_token`/`hy_source`）。
  - 报 401 或「元宝登录态已失效」→ 跑 `vd.py sph-login`，弹出的窗口里扫码/自动登录一次即可。
  - 报「此内容暂时无法播放」是正常现象：纯请求换不到直链时脚本会自动回落到浏览器截获，不用管。
  - 页面本身是 2.6 KB 前端壳，`finder-preview/pages/sph` 的公开预览接口只返回封面和文案，
    没有 `videoUrl`；直接抓 `stodownload` 拿到的是 jpg 封面，不是视频。这些弯路别再走一遍。
- **B站/YouTube 1080P+**：多数要登录 Cookie，失败就降到 720p 再试。
- **任意网页**：页面里有 mp4/图片就能扒（页面嗅探通道）。

## 排错

- 服务起不来 → 看 `<技能目录>/.state/server.log`
- 卡在 0% → 工具自带 70 秒无进展看门狗，会自动中止；换一次重试通常就好
- 完全没反应 → 先 `status`，确认返回里有 `ytdlp` 版本号（空的就是没装或不在 PATH）、`ffmpeg` 在 PATH
- 提示「找不到工具本体目录」→ 设环境变量 `VD_TOOL_DIR` 指到含 `app.py` 的目录

## 依赖（换机需确认）

- Python 3.9+：需 `flask`、`requests`（`pip install -r requirements.txt`）
- yt-dlp：需在 PATH 里（`yt-dlp --version` 能出版本）
- ffmpeg / ffprobe：需在 PATH 里（高画质 DASH 合轨必需）
- 工具本体：与技能同级的 `tool/` 目录（含 `app.py` / `templates` / `static` / `downloads`）
- Playwright + 系统 Edge（`channel="msedge"`）：只用于视频号那条链路，其它平台不依赖它

仅限个人学习与素材参考，别用于搬运或商用。
