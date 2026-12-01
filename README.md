# 视频下载工具 · 本地版

把抖音 / 小红书 / 视频号 / B站 / YouTube / 快手 / 微博 / TikTok 的**分享链接**丢进去，
自动解析并下载**无水印原片**，同时把作品文案、话题标签一并扒下来。

全程跑在自己电脑上，不经过任何第三方服务器（视频号链路需借用一次腾讯元宝的解析接口，见下文）。

---

## 它由两部分组成

| 目录 | 是什么 | 给谁用 |
| --- | --- | --- |
| `tool/` | 工具本体：Flask 服务 + 网页界面 + yt-dlp 调度 | 人 |
| `skill/` | 无界面外壳：一条命令批量解析下载，输出 JSON | AI Agent（WorkBuddy / Claude Code 等）或脚本 |

`skill/` 不重写任何解析逻辑，只是调 `tool/` 的本地 HTTP 接口。两个可以单独用。

---

## 环境要求

- **Windows 10 / 11**
- **Python 3.9+**（安装时务必勾选 *Add python.exe to PATH*）
- **yt-dlp**：必须在 PATH 里 → [下载](https://github.com/yt-dlp/yt-dlp/releases/latest) `yt-dlp.exe`
- **ffmpeg / ffprobe**：必须在 PATH 里 → [下载](https://www.gyan.dev/ffmpeg/builds/) essentials 版，把 `bin` 目录加进 PATH

yt-dlp 和 ffmpeg 是**外部程序**，仓库里不打包（体积大、更新频繁），请自行下载。

---

## 三步装好

**1. 装 Python 依赖**

双击 `install.bat`。它会 `pip install`、并顺手检查 yt-dlp / ffmpeg 在不在 PATH。

也可以手动来：

```bash
python -m pip install -r requirements.txt
```

**2. 启动网页界面**

双击 `tool\启动.bat`，或：

```bash
cd tool
python app.py
```

浏览器会自动打开 `http://127.0.0.1:18080`。

**3. 贴链接 → 下载**

把整段分享文字（连「复制此链接，打开抖音搜索」那些废话一起）粘进输入框就行，不需要手动挑出 URL。
支持一次粘多条，会排队逐个下。

下载位置：`tool\downloads\`，文件名 = 作品标题 + 时间戳。

---

## 用命令行 / 给 AI 用

```bash
# 单条
python skill/scripts/vd.py get "https://v.douyin.com/xxxx/"

# 多条并排写，一条条下完
python skill/scripts/vd.py get "<链接1>" "<链接2>" "<链接3>"

# 只看解析结果，不下载
python skill/scripts/vd.py parse "<链接>"

# 看服务状态（端口 / yt-dlp 版本 / 下载目录）
python skill/scripts/vd.py status
```

输出是 JSON，`results[].files[].file` 就是落盘路径。第一次调用会自动后台拉起服务，不用手动开。

常用参数：

| 参数 | 说明 |
| --- | --- |
| `--quality best` | `best` / `1080p`(默认) / `720p` / `480p` / `audio`(转 mp3) |
| `--images` | 图文帖顺带把图片也下下来 |
| `--limit N` | 合集 / 主页链接最多下几条（0 = 全部，上限 20） |
| `--out "D:\某目录"` | 下完另存一份到指定目录 |
| `--dry-run` | 只出清单，不下载 |

### 装进 WorkBuddy 当技能

把 `skill/` 整个目录拷到 `~/.workbuddy/skills/video-downloader/`，之后直接对 AI 说
「下载这个视频」+ 链接即可。工具目录由 `skill/scripts/paths.py` 自动找，
若放在非常规位置，设环境变量 `VD_TOOL_DIR` 指到 `tool/` 的绝对路径。

---

## 各平台支持情况

| 平台 | 状态 | 说明 |
| --- | --- | --- |
| 抖音 | ✅ | 免登录，无水印原片。走 ttwid 访客标识 |
| 小红书 | ✅ | 依赖分享链接里的 `xsec_token`，**几分钟过期**，过期就重新分享一次 |
| 微信视频号 | ✅ | 需登录一次腾讯元宝，见下节 |
| B站 / YouTube | ✅ | 1080P+ 多数要登录 Cookie，没登录会自动降到 720p |
| 快手 / 微博 / TikTok | ✅ | 走 yt-dlp 通用通道 |
| 拼多多 | ⚠️ | 需在网页「设置」里扫码登录一次才给数据 |
| 淘宝 / 天猫 | ❌ | 未登录读不到商品主图视频 |
| 任意网页 | ✅ | 页面里能扒到 mp4 / 图片就能下（页面嗅探通道） |

---

## 视频号：需要登录一次

视频号没有公开下载接口，链路是：

```
分享链接 → 腾讯元宝解析接口（换 wx_export_id + playable_url）
        → 打开预览播放页，让页面自己请求 feed/get_feed_info
        → 截获带 encfilekey/token/sign 的 CDN 直链 → 下载
```

第一条箭头需要元宝的登录态。首次使用跑一次：

```bash
python skill/scripts/vd.py sph-login
```

会弹一个浏览器窗口，在里面登录腾讯元宝（微信扫码或已登录的微信 PC 端会自动授权）。
凭证存在 `skill/.state/sph_cookie.json`，**只在本机，别提交到 git**（已在 `.gitignore` 里）。

之后如果报 `401` 或「元宝登录态已失效」，重跑这条命令即可。

> 报「此内容暂时无法播放」是**正常现象**：纯请求换不到直链时脚本会自动回落到
> 无头浏览器截获，不用管它。

---

## 常见问题

**Q：下载完的画质比手机上看低？**
各平台下发的档位不同。抖音通常给 1080×1920；视频号普遍只到 576×1024 或 720×1280；
小红书多为 720×1280。这是平台 CDN 的分发策略，不是工具压缩。

**Q：提示「找不到工具本体目录」？**
`paths.py` 会依次找：环境变量 `VD_TOOL_DIR` → 技能同级 `tool/` → 技能同级 `视频下载工具/` → `H:\视频下载工具` → 用户目录。
对不上就手动设环境变量：

```bash
setx VD_TOOL_DIR "D:\你的路径\tool"
```

**Q：服务起不来？**
看 `skill/.state/server.log`。

**Q：卡在 0%？**
工具有 70 秒无进展看门狗，会自动中止。重试一次通常就好。连续失败多半是链接本身失效。

**Q：端口被占？**
会自动在 18080–18094 之间找空闲端口，不用手动处理。

---

## 目录结构

```
.
├── install.bat          一键装依赖 + 检查外部引擎
├── requirements.txt
├── README.md
├── skill/               给 AI / 脚本用的外壳
│   ├── SKILL.md
│   └── scripts/
│       ├── vd.py        主 CLI（get / parse / status / serve / sph-login）
│       ├── paths.py     定位工具目录（换机器不用改代码）
│       ├── _serve.py    拉起 Flask 服务
│       ├── sph.py       视频号解析与下载
│       └── sph_login.py 元宝登录
└── tool/                工具本体
    ├── app.py           Flask 主程序
    ├── 启动.bat
    ├── templates/ static/
    ├── downloads/       ← 下载落这里
    └── _profile/        拼多多登录态
```

---

## 隐私与免责

- **不收集、不上传任何数据。** 所有解析和下载都在本机完成，唯一的外部请求是目标平台本身
  （以及视频号链路里的腾讯元宝接口）。
- `.state/`、`tool/downloads/`、`tool/_profile/`、`tool/_db/` 都在 `.gitignore` 里，
  不会误提交你的登录凭证和下载内容。
- 本工具仅供**个人学习、研究与素材参考**。请勿用于搬运、二次分发、商业盗用。
  下载他人的作品并公开传播可能侵犯著作权，责任自负。
- 各平台的用户协议普遍不鼓励批量抓取，请控制频率，别把账号搞进风控。
