#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
视频提取工具 —— 本地网页版
=====================================
引擎: yt-dlp (https://github.com/yt-dlp/yt-dlp)
抖音/小红书 URL 规范化: 复用 Jackjnz/videodowload (MIT) 的 url_converter.py

解析通道:
  1. yt-dlp 引擎  -> YouTube / B站 / 抖音 / 小红书 / TikTok 等 1000+ 站点
  2. 页面嗅探     -> 电商商品页等 yt-dlp 不支持的页面, 从 HTML 里提取 mp4 / 图片 / 文案
"""

import os
import re
import sys
import json
import time
import uuid
import shutil
import threading
import subprocess
import urllib.parse
from collections import OrderedDict
from datetime import datetime

import requests
from flask import Flask, request, jsonify, render_template, send_from_directory, abort

try:
    from url_converter import URLConverter
except Exception:
    URLConverter = None

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DOWNLOAD_DIR = os.path.join(BASE_DIR, "downloads")
os.makedirs(DOWNLOAD_DIR, exist_ok=True)

app = Flask(__name__, template_folder="templates", static_folder="static")
app.config["JSON_AS_ASCII"] = False
app.config["TEMPLATES_AUTO_RELOAD"] = True

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

# 电商 / 移动端页面用手机 UA 才会返回真实内容
UA_MOBILE = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_2 like Mac OS X) "
             "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.2 "
             "Mobile/15E148 Safari/604.1")
MOBILE_HOSTS = ("yangkeduo.com", "pinduoduo.com", "taobao.com", "tmall.com",
                "jd.com", "weidian.com", "youzan.com")

# ----------------------------------------------------------------------------
# 运行状态
# ----------------------------------------------------------------------------
TASKS = OrderedDict()          # task_id -> dict
LOCK = threading.RLock()       # 可重入，调度时会在持锁状态下复查状态
MAX_TASKS = 60                 # 最多保留的任务记录
MAX_CONCURRENT = 2             # 同时下载数

url_converter = URLConverter() if URLConverter else None

QUALITY_MAP = {
    "best":   "bestvideo+bestaudio/best",
    "1080p":  "bestvideo[height<=1080]+bestaudio/best[height<=1080]",
    "720p":   "bestvideo[height<=720]+bestaudio/best[height<=720]",
    "480p":   "bestvideo[height<=480]+bestaudio/best[height<=480]",
    "audio":  "bestaudio/best",
}

# yt-dlp 优先尝试 cookie 的站点（这些站反爬较强）
COOKIE_SITES = ("douyin.com", "xiaohongshu.com", "bilibili.com", "youtube.com",
                "youtu.be", "weibo.com", "kuaishou.com", "instagram.com")

# 读不到 Cookie 的浏览器：这台机器上 Chrome 走 DPAPI 解密失败、Edge 的
# Cookie 库被进程占用，失败一次后就不再浪费时间重试
BROKEN_COOKIE = set()
COOKIE_FAIL_HINTS = ("failed to decrypt with dpapi", "could not copy chrome cookie database",
                     "could not find", "failed to open", "no such file")

VIDEO_EXT = (".mp4", ".m3u8", ".mov", ".webm", ".flv", ".mkv", ".m4v")
IMG_EXT = (".jpg", ".jpeg", ".png", ".webp", ".gif")


# ----------------------------------------------------------------------------
# 工具函数
# ----------------------------------------------------------------------------
def safe_name(name, default="video"):
    """清洗文件名"""
    name = (name or "").strip()
    name = re.sub(r'[\\/:*?"<>|\r\n\t]', "_", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    return (name[:80] or default)


def human_size(n):
    if not n:
        return ""
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.1f}{unit}"
        n /= 1024
    return f"{n:.1f}TB"


PRIVATE_HOSTS = ("127.0.0.1", "localhost", "::1", "0.0.0.0")

# 每个域名记住"哪种连接方式能通"，避免每次都试两遍
_HOST_MODE = {}

# 走代理会被拒的 CDN（实测小红书 CDN 经代理 403、直连 200）
DIRECT_PREFER = ("xhscdn.com", "xiaohongshu.com")


def _is_private(host):
    return (host in PRIVATE_HOSTS or
            host.startswith(("192.168.", "10.", "172.16.", "172.17.",
                             "172.18.", "172.19.", "172.2", "172.30.", "172.31.")))


def proxies_for(url):
    """
    本机/内网地址必须绕过系统代理，否则会被代理拦成 502。
    外网地址返回 None，沿用系统代理设置（部分站点需要）。
    """
    try:
        host = (urllib.parse.urlparse(url).hostname or "").lower()
    except Exception:
        return None
    if _is_private(host):
        return {"http": None, "https": None}
    return None


def _proxy_modes(url):
    """返回两种候选连接方式 (名称, proxies)，按优先级排序"""
    direct = ("直连", {"http": None, "https": None})
    system = ("系统代理", None)
    try:
        host = (urllib.parse.urlparse(url).hostname or "").lower()
    except Exception:
        return [system, direct]
    if _is_private(host):
        return [direct]
    cached = _HOST_MODE.get(host)
    if cached == "direct":
        return [direct, system]
    if cached == "system":
        return [system, direct]
    if any(d in host for d in DIRECT_PREFER):
        return [direct, system]
    return [system, direct]


def http_get(url, headers=None, stream=False, timeout=30, verify=False):
    """
    带"失败换路"的 GET：先按偏好试，遇到 4xx/5xx 或连接失败就换另一种连接方式。
    实测小红书 CDN 走代理 403、直连 200；抖音反过来必须走代理。
    """
    headers = headers or {}
    last = ""
    for name, px in _proxy_modes(url):
        try:
            r = requests.get(url, headers=headers, stream=stream, timeout=timeout,
                             verify=verify, allow_redirects=True, proxies=px)
        except Exception as e:
            last = f"{type(e).__name__}（{name}）"
            continue
        if r.status_code in (401, 403, 407, 502, 503):
            last = f"HTTP {r.status_code}（{name}）"
            try:
                r.close()
            except Exception:
                pass
            continue
        try:
            _HOST_MODE[(urllib.parse.urlparse(url).hostname or "").lower()] = \
                "direct" if px else "system"
        except Exception:
            pass
        return r
    raise RuntimeError(last or "连接失败")



def fmt_duration(sec):
    try:
        sec = int(float(sec))
    except Exception:
        return ""
    if sec <= 0:
        return ""
    m, s = divmod(sec, 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


URL_RE = re.compile(r'https?://[^\s\u3000-\u303f\u4e00-\u9fa5"\'<>，。！？、；：）】]+')


def extract_urls(text):
    """从分享文案里抠出所有链接（抖音/小红书分享的都是一堆文字夹一个链接）"""
    if not text:
        return []
    found = URL_RE.findall(text)
    out, seen = [], set()
    for u in found:
        u = u.rstrip(".,;:!?)]}'\"")
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out


SHORT_HOSTS = ("v.douyin.com", "v.kuaishou.com", "xhslink.com", "b23.tv",
               "vt.tiktok.com", "vm.tiktok.com", "t.cn", "url.cn", "m.tb.cn",
               "yyds.link", "dwz.cn", "p.pinduoduo.com", "m.pinduoduo.com",
               "s.click.taobao.com", "u.jd.com")


def resolve_short_url(url, referer=None):
    """短链还原（抖音 v.douyin.com 这类必须跟一次跳转才能拿到真实地址）"""
    host = urllib.parse.urlparse(url).netloc.lower()
    if not any(h in host for h in SHORT_HOSTS):
        return url
    headers = {"User-Agent": UA}
    if referer:
        headers["Referer"] = referer
    try:
        r = requests.get(url, headers=headers, timeout=12, allow_redirects=True,
                         stream=True, verify=False, proxies=proxies_for(url))
        final = r.url
        try:
            r.close()
        except Exception:
            pass
        if final and final.startswith("http"):
            return final
    except Exception:
        pass
    return url


def normalize_url(url):
    """URL 规范化：短链还原 + 平台特定转换"""
    url = url.strip()
    url = resolve_short_url(url)
    if url_converter:
        try:
            url = url_converter.convert_url(url)
        except Exception:
            pass
    return url


def ytdlp_available():
    try:
        subprocess.run(["yt-dlp", "--version"], capture_output=True, check=True,
                       timeout=10)
        return True
    except Exception:
        return False


def run_ytdlp_json(url, use_cookie=None, timeout=45):
    """调用 yt-dlp 拿元信息"""
    cmd = ["yt-dlp", "-J", "--no-warnings", "--no-playlist",
           "--socket-timeout", "20", "--no-check-certificate"]
    if "youtube.com" in url or "youtu.be" in url:
        cmd += ["--extractor-args", "youtube:player_client=tv"]
    if use_cookie:
        cmd += ["--cookies-from-browser", use_cookie]
    cmd.append(url)
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=timeout,
                           encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        return None, "解析超时（该站点响应太慢）"
    except FileNotFoundError:
        return None, "未找到 yt-dlp，请先安装"
    if p.returncode != 0:
        err = (p.stderr or "").strip().splitlines()
        return None, (err[-1] if err else "yt-dlp 解析失败")
    try:
        return json.loads(p.stdout), ""
    except Exception:
        return None, "yt-dlp 返回内容无法解析"


def pick_thumbnail(info):
    th = info.get("thumbnail") or ""
    if not th:
        thumbs = info.get("thumbnails") or []
        if thumbs:
            th = thumbs[-1].get("url", "")
    return th


def formats_summary(info):
    """从 formats 里提取可用画质（去重、按高度降序）"""
    heights = set()
    for f in info.get("formats") or []:
        h = f.get("height")
        if h:
            heights.add(int(h))
    hs = sorted(heights, reverse=True)
    labels = []
    for h in hs:
        if h >= 4320:
            labels.append("8K")
        elif h >= 2160:
            labels.append("4K")
        elif h >= 1440:
            labels.append("2K")
        elif h >= 1080:
            labels.append("1080P")
        elif h >= 720:
            labels.append("720P")
        elif h >= 480:
            labels.append("480P")
        else:
            labels.append(f"{h}P")
    seen, out = set(), []
    for l in labels:
        if l not in seen:
            seen.add(l)
            out.append(l)
    if info.get("duration"):
        out.append("音频")
    return out[:6]


# ----------------------------------------------------------------------------
# 页面嗅探（电商商品页 / yt-dlp 不支持的页面）
# ----------------------------------------------------------------------------
def unescape_text(s):
    s = s.replace("\\u002F", "/").replace("\\u002f", "/")
    s = s.replace("\\/", "/").replace("&amp;", "&")
    s = s.replace("\\u0026", "&")
    return s


def clean_media_url(u):
    """把协议后面多余的斜杠压掉：https:////cdn.com//a.jpg -> https://cdn.com/a.jpg"""
    if not u:
        return u
    m = re.match(r'^(https?:)(/*)(.*)$', u)
    if not m:
        return u
    scheme, _, rest = m.groups()
    rest = re.sub(r'/{2,}', '/', rest).lstrip('/')
    return f"{scheme}//{rest}" if rest else u


def sniff_page(url):
    """抓页面 HTML，提取视频直链 / 图片 / 文案"""
    host = urllib.parse.urlparse(url).netloc.lower()
    ua = UA_MOBILE if any(h in host for h in MOBILE_HOSTS) else UA
    headers = {
        "User-Agent": ua,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    try:
        r = requests.get(url, headers=headers, timeout=20, verify=False,
                         proxies=proxies_for(url))
    except Exception as e:
        return None, f"页面抓取失败：{e}"

    if r.status_code >= 400:
        return None, f"页面返回 {r.status_code}，可能需要登录"

    # 编码兜底
    if not r.encoding or r.encoding.lower() in ("iso-8859-1", "ascii"):
        r.encoding = r.apparent_encoding or "utf-8"
    try:
        page = r.text
    except Exception:
        page = r.content.decode("utf-8", "ignore")

    page = unescape_text(page)
    base = "{0.scheme}://{0.netloc}".format(urllib.parse.urlparse(url))

    # 失效页 / 登录墙：这类页面里只有一堆站点图标，不能当素材返回
    dead_title = ("页面不见了", "页面不存在", "页面走丢了", "你访问的页面",
                  "访问受限", "请先登录", "登录后查看")
    raw_title_match = re.search(r"<title[^>]*>(.*?)</title>", page, re.I | re.S)
    raw_title = re.sub(r"\s+", " ", raw_title_match.group(1)).strip() if raw_title_match else ""
    if "/404" in (getattr(r, "url", "") or "") or any(k in raw_title for k in dead_title):
        return None, "页面打不开（可能已删除、失效，或需要登录）"

    def absolutize(u):
        if u.startswith("//"):
            u = "https:" + u
        elif u.startswith("/"):
            u = base + u
        return clean_media_url(u) if u.startswith("http") else None

    # ---- 文案 ----
    title = ""
    m = re.search(r"<title[^>]*>(.*?)</title>", page, re.I | re.S)
    if m:
        title = re.sub(r"\s+", " ", m.group(1)).strip()
    desc = ""
    for pat in (r'<meta[^>]+name=["\']description["\'][^>]+content=["\']([^"\']+)',
                r'<meta[^>]+property=["\']og:description["\'][^>]+content=["\']([^"\']+)'):
        m = re.search(pat, page, re.I)
        if m:
            desc = m.group(1).strip()
            break

    # ---- 视频 ----
    vid_pat = re.compile(
        r'(?:https?:)?//[^\s"\'<>\\)\]}]+?\.(?:mp4|m3u8|mov|flv)(?:\?[^\s"\'<>\\)\]}]*)?',
        re.I)
    videos, seen = [], set()
    for raw in vid_pat.findall(page):
        u = absolutize(raw.split("\\")[0])
        if not u or u in seen:
            continue
        low = u.lower()
        if any(k in low for k in ("1x1", "preview_gif", "sample.mp4")):
            continue
        seen.add(u)
        videos.append(u)

    # ---- 图片 ----
    img_pat = re.compile(
        r'(?:https?:)?//[^\s"\'<>\\)\]}]+?\.(?:jpg|jpeg|png|webp)(?:\?[^\s"\'<>\\)\]}]*)?',
        re.I)
    images, seen_i = [], set()
    skip_kw = ("logo", "icon", "avatar", "sprite", "blank", "loading", "qrcode",
               "placeholder", "1x1", "spacer", "favicon")
    for raw in img_pat.findall(page):
        u = absolutize(raw.split("\\")[0])
        if not u or u in seen_i:
            continue
        low = u.lower()
        if any(k in low for k in skip_kw):
            continue
        if len(u) < 30:
            continue
        seen_i.add(u)
        images.append(u)

    if not videos and not images:
        return None, "这个页面没有找到可提取的媒体文件（可能需要登录，或页面是动态加载的）"

    return {
        "source": "page",
        "title": title or desc[:60] or "网页素材",
        "desc": desc,
        "site": urllib.parse.urlparse(url).netloc,
        "videos": videos[:20],
        "images": images[:60],
        "text": (title + "\n" + desc).strip() if desc else title,
        "final_url": url,
    }, ""


# ----------------------------------------------------------------------------
# 抖音免登录通道
# ----------------------------------------------------------------------------
# 原理：抖音的 Argus 风控会拦掉未登录请求的作品数据，但对普通访客留了一个口子
# —— ttwid 访客标识。不用账号、不用扫码，POST 注册一次管 6 小时。
# 带上 ttwid 请求移动端分享页，服务端才会在 _ROUTER_DATA 里下发 videoInfoRes。
# 视频直链再按 ratio 参数切画质，图文取 images 原图。
# ----------------------------------------------------------------------------
DOUYIN_MOBILE_UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_2 like Mac OS X) "
                    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.2 "
                    "Mobile/15E148 Safari/604.1")

_douyin_ttwid = {"v": "", "ts": 0.0}
_ttwid_lock = threading.Lock()

AWEME_RE = re.compile(r"/(?:video|note|slides)/(\d{15,25})")
MODAL_RE = re.compile(r"modal_id=(\d{15,25})")

DOUYIN_MEDIA_HOSTS = ("snssdk.com", "douyinvod.com", "douyinpic.com",
                      "douyinstatic.com", "byteimg.com", "ixigua.com")


def is_douyin_media(url):
    return any(h in url for h in DOUYIN_MEDIA_HOSTS)


def douyin_headers(url=""):
    """抖音媒体 CDN 必须有正确 Referer，否则 403"""
    if is_douyin_media(url):
        return {"User-Agent": DOUYIN_MOBILE_UA, "Referer": "https://www.douyin.com/"}
    return {"User-Agent": UA}


def douyin_ttwid(force=False):
    """取访客标识 ttwid（缓存 6 小时）"""
    with _ttwid_lock:
        now = time.time()
        if not force and _douyin_ttwid["v"] and now - _douyin_ttwid["ts"] < 6 * 3600:
            return _douyin_ttwid["v"]
        try:
            r = requests.post(
                "https://ttwid.bytedance.com/ttwid/union/register/",
                json={"region": "cn", "aid": 1768, "needFid": False,
                      "service": "www.douyin.com",
                      "migrate_info": {"ticket": "", "source": "node"},
                      "cbUrlProtocol": "https", "union": True},
                headers={"User-Agent": DOUYIN_MOBILE_UA,
                         "Content-Type": "application/json"},
                timeout=15, verify=False)
            v = r.cookies.get_dict().get("ttwid", "")
            if v:
                _douyin_ttwid["v"] = v
                _douyin_ttwid["ts"] = now
                print("✅ 抖音访客标识 ttwid 已注册")
        except Exception as e:
            print("⚠️ ttwid 注册失败:", e)
        return _douyin_ttwid["v"]


def douyin_aweme_id(url):
    """从各种形态的链接里拿到作品 ID"""
    m = AWEME_RE.search(url) or MODAL_RE.search(url)
    if m:
        return m.group(1), url
    try:
        r = requests.get(url, headers={"User-Agent": DOUYIN_MOBILE_UA},
                         timeout=15, verify=False, allow_redirects=True)
        final = r.url
        m = AWEME_RE.search(final) or MODAL_RE.search(final)
        if m:
            return m.group(1), final
        m = re.search(r'"aweme_id"\s*:\s*"(\d{15,25})"', r.text[:60000])
        if m:
            return m.group(1), final
    except Exception:
        pass
    return None, url


def douyin_fetch_item(aweme_id, ttwid):
    """请求分享页，从 SSR 数据里取作品"""
    for kind in ("video", "note", "slides"):
        try:
            r = requests.get(
                f"https://www.iesdouyin.com/share/{kind}/{aweme_id}/",
                headers={"User-Agent": DOUYIN_MOBILE_UA,
                         "Referer": "https://www.douyin.com/",
                         "Cookie": f"ttwid={ttwid}"},
                timeout=20, verify=False)
        except Exception:
            continue
        if "_ROUTER_DATA" not in r.text:
            continue
        m = re.search(r'window\._ROUTER_DATA\s*=\s*(\{.*?\})\s*;?\s*</script>',
                      r.text, re.S)
        if not m:
            continue
        try:
            data = json.loads(m.group(1))
        except Exception:
            continue
        for val in (data.get("loaderData") or {}).values():
            if not isinstance(val, dict):
                continue
            items = (val.get("videoInfoRes") or {}).get("item_list") or []
            if items:
                return items[0]
    return None


def douyin_set_ratio(url, quality):
    """视频直链按画质改写 ratio 参数（图片/音乐直链不动）"""
    if "aweme/v1/play" not in url and "douyinvod" not in url:
        return url
    ratio = {"1080p": "1080p", "720p": "720p", "480p": "540p",
             "best": "1080p", "audio": "1080p"}.get(quality, "1080p")
    if "ratio=" in url:
        return re.sub(r"ratio=[^&]*", f"ratio={ratio}", url)
    return url + ("" if "?" in url else "?") + f"ratio={ratio}"


def douyin_vid(url):
    """从抖音播放地址里取出 video_id"""
    m = re.search(r"[?&]video_id=([^&]+)", url or "")
    return m.group(1) if m else ""


def douyin_browser_urls(source_url, timeout_ms=25000):
    """网页端兜底：用无头浏览器打开作品页，拦截 detail 接口拿签名播放地址。

    背景：部分作品的 vid 在 aweme.snssdk.com 的通用播放网关上会 404
    （作品本身活着，网页端也能播），但桌面网页版走的是带签名的
    douyinvod CDN 直链，同样免登录、可直接下载。返回按码率从高到低
    排序的完整 MP4 地址列表（H.264 + AAC，音视频合一）。
    """
    try:
        aid, _ = douyin_aweme_id(source_url or "")
    except Exception:
        aid = ""
    if not aid:
        return []
    try:
        sp = _pdd_playwright()
    except Exception:
        return []

    got = {}
    UAD = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
           "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36")
    try:
        with sp() as p:
            b = p.chromium.launch(channel="msedge", headless=True,
                                  args=["--disable-blink-features=AutomationControlled"])
            ctx = b.new_context(user_agent=UAD, viewport={"width": 1280, "height": 800},
                                locale="zh-CN")
            ctx.add_init_script(
                "Object.defineProperty(navigator,'webdriver',{get:()=>undefined});")
            pg = ctx.new_page()

            def on_resp(r):
                if got.get("detail"):
                    return
                u = r.url
                if "aweme/v1/web/aweme/detail" not in u:
                    return
                try:
                    j = r.json()
                except Exception:
                    return
                d = j.get("aweme_detail") or (j.get("item_list") or [None])[0]
                if d:
                    got["detail"] = d

            pg.on("response", on_resp)
            pg.goto(f"https://www.douyin.com/video/{aid}",
                    wait_until="domcontentloaded", timeout=timeout_ms)
            pg.wait_for_timeout(9000)
            b.close()
    except Exception:
        return []

    d = got.get("detail")
    if not d:
        return []
    video = d.get("video") or {}

    urls = []
    # bit_rate 里 format=mp4 的是完整文件（含音轨），dash 的是分轨不收
    gears = [g for g in (video.get("bit_rate") or [])
             if (g.get("format") or "mp4") == "mp4"]
    gears.sort(key=lambda g: g.get("bit_rate") or 0, reverse=True)
    for g in gears:
        for u in ((g.get("play_addr") or {}).get("url_list") or []):
            if u.startswith("http") and "douyinvod" in u and u not in urls:
                urls.append(u)
    # play_addr / download_addr 也可能是签名完整地址
    for name in ("play_addr", "download_addr"):
        for u in ((video.get(name) or {}).get("url_list") or []):
            if u.startswith("https://") and "douyinvod" in u and u not in urls:
                urls.append(u)
    return urls


def douyin_build(item):
    """把作品 JSON 转成统一的解析结果"""
    desc = (item.get("desc") or "").strip() or "抖音作品"
    author = (item.get("author") or {}).get("nickname") or ""
    video = item.get("video") or {}

    cover_urls = ((video.get("cover") or {}).get("url_list")
                  or (video.get("origin_cover") or {}).get("url_list") or [])
    cover = cover_urls[0] if cover_urls else ""

    images = []
    for im in (item.get("images") or []):
        urls = (im or {}).get("url_list") or []
        if not urls:
            continue
        # 这些 URL 带 x-signature 签名，必须整条保留（砍 ~tplv 会连同签名一起丢掉 -> 403）
        # jpeg 那条是体积最大的原图，优先取它
        best = next((u for u in urls if ".jpeg" in u or ".jpg" in u), urls[0])
        images.append(best)

    dur_ms = video.get("duration") or 0
    play_urls = ((video.get("play_addr") or {}).get("url_list") or [])
    play = play_urls[0] if play_urls else ""

    # playwm = play + watermark，走的是带水印转码通道；换成 play 拿原片
    if play:
        play = play.replace("/playwm/", "/play/").replace("playwm", "play")
        play = play.replace("&watermark=1", "").replace("watermark=1&", "")

    # 图文作品的 play_addr 是背景音乐（mp3）或空壳地址，不能当视频下
    is_note = bool(images) and ("music" in play or ".mp3" in play or not dur_ms)

    # 备用直链：同一作品常有多个 vid/CDN 通道，主链 404 时逐个换着试
    alt_urls = []
    for u in play_urls:
        if not u:
            continue
        u = u.replace("/playwm/", "/play/").replace("playwm", "play")
        u = u.replace("&watermark=1", "").replace("watermark=1&", "")
        if u not in alt_urls:
            alt_urls.append(u)
    for br in (video.get("bit_rate") or []):
        for u in ((br.get("play_addr") or {}).get("url_list") or []):
            u = u.replace("/playwm/", "/play/").replace("playwm", "play")
            if u and u not in alt_urls:
                alt_urls.append(u)

    items = []
    if play and not is_note:
        items.append({
            "kind": "video",
            "url": play,
            "download_url": douyin_set_ratio(play, "1080p"),
            "alt_urls": alt_urls,
            "title": desc,
            "cover": cover,
            "duration": fmt_duration(dur_ms / 1000) if dur_ms else "",
            "qualities": ["1080P", "720P", "540P"],
            "extractor": "抖音",
            "referer": "https://www.douyin.com/",
        })

    return {
        "ok": True,
        "source": "douyin",
        "site": "抖音",
        "title": desc,
        "author": author,
        "items": items,
        "images": images,
        "text": desc,
        "kind": "note" if is_note else "video",
    }, ""


def douyin_parse(url):
    """抖音专用解析：免登录"""
    aid, final = douyin_aweme_id(url)
    if not aid:
        return None, "没能从链接里取到抖音作品 ID"

    for attempt in (1, 2):
        ttwid = douyin_ttwid(force=(attempt == 2))
        if not ttwid:
            continue
        item = douyin_fetch_item(aid, ttwid)
        if item:
            res, err = douyin_build(item)
            if res:
                res["final_url"] = f"https://www.douyin.com/video/{aid}"
                return res, ""
        # 第一轮拿不到，可能是 ttwid 过期，强制重新注册再来一次
    return None, "分享页没有返回作品数据"


# ----------------------------------------------------------------------------
# 小红书通道（免登录：靠分享链接自带的 xsec_token）
# ----------------------------------------------------------------------------
# 小红书 Web 端没带 xsec_token 会直接跳 404 / 登录页。App 里「分享 → 复制链接」
# 出来的地址带 xsec_token + xsec_source，服务端才会在页面里下发 noteDetailMap，
# 里面就有视频直链和原图。注意 token 有效期很短，过期只能重新分享一次。

XHS_ID_RE = re.compile(r"/(?:explore|discovery/item)/([0-9a-zA-Z]{24})")
XHS_PROFILE_RE = re.compile(r"/user/profile/[0-9a-zA-Z]+/([0-9a-zA-Z]{24})")
XHS_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


def xhs_note_id(url):
    m = XHS_ID_RE.search(url)
    if m:
        return m.group(1)
    m = XHS_PROFILE_RE.search(url)
    return m.group(1) if m else ""


def xhs_extract_note(html):
    """从页面里抠 window.__INITIAL_STATE__，取出笔记对象"""
    m = re.search(r"window\.__INITIAL_STATE__\s*=\s*(\{.*?\})\s*</script>", html, re.S)
    if not m:
        return None
    raw = m.group(1).replace("undefined", "null")
    try:
        data = json.loads(raw)
    except Exception:
        return None
    detail = ((data.get("note") or {}).get("noteDetailMap")) or {}
    if not isinstance(detail, dict):
        return None
    for _, v in detail.items():
        note = (v or {}).get("note") or {}
        if note.get("noteId") or note.get("title") or note.get("imageList"):
            return note
    return None


def xhs_video_url(note):
    """取视频直链：优先 h264（兼容性最好）"""
    media = ((note.get("video") or {}).get("media")) or {}
    stream = media.get("stream") or {}
    for codec in ("h264", "h265", "av1", "h266"):
        for f in (stream.get(codec) or media.get(codec) or []):
            u = (f or {}).get("masterUrl") or ""
            if not u:
                backup = (f or {}).get("backupUrls") or []
                u = backup[0] if backup else ""
            if u:
                return u
    return ""


def xhs_duration(note):
    video = note.get("video") or {}
    d = ((video.get("capa") or {}).get("duration")
         or ((video.get("media") or {}).get("video") or {}).get("duration")
         or 0)
    try:
        d = float(d)
    except Exception:
        return ""
    if d <= 0:
        return ""
    if d > 10000:          # 毫秒
        d = d / 1000
    return fmt_duration(d)


def xhs_build(note, nid, final_url):
    desc = (note.get("desc") or "").strip()
    title = (note.get("title") or "").strip() or desc[:40] or "小红书笔记"
    author = ((note.get("user") or {}).get("nickname") or "")

    images = []
    for im in (note.get("imageList") or []):
        u = (im or {}).get("urlDefault") or ""
        if not u:
            for info in ((im or {}).get("infoList") or []):
                if info.get("url"):
                    u = info["url"]
                    break
        if u and u not in images:
            images.append(u)

    vurl = xhs_video_url(note)
    items = []
    if vurl:
        items.append({
            "kind": "video",
            "url": vurl,
            "download_url": vurl,
            "title": title,
            "cover": images[0] if images else "",
            "duration": xhs_duration(note),
            "qualities": ["原始画质"],
            "extractor": "小红书",
            "referer": "https://www.xiaohongshu.com/",
            # mp4 直链直接下；m3u8 分片交给 yt-dlp 处理
            "mode": "ytdlp" if ".m3u8" in vurl.lower() else "direct",
        })

    return {
        "ok": True,
        "source": "xiaohongshu",
        "site": "小红书",
        "title": title,
        "author": author,
        "items": items,
        "images": images,
        "text": desc or title,
        "kind": "video" if status_has_video(items) else "note",
        "final_url": final_url or f"https://www.xiaohongshu.com/explore/{nid}",
    }


def status_has_video(items):
    return any(i.get("kind") == "video" for i in items)


def xhs_parse(url):
    """小红书专用解析：页面结构里直接拿直链，不依赖登录态"""
    nid = xhs_note_id(url)
    if not nid:
        return None, "没能从链接里取到小红书笔记 ID"

    candidates = [url]
    if "xsec_token=" not in url:
        candidates.append(f"https://www.xiaohongshu.com/explore/{nid}")

    headers = {
        "User-Agent": XHS_UA,
        "Accept": ("text/html,application/xhtml+xml,application/xml;q=0.9,"
                   "image/avif,image/webp,*/*;q=0.8"),
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Referer": "https://www.xiaohongshu.com/",
    }
    last_err = ""
    for u in candidates:
        try:
            r = requests.get(u, headers=headers, timeout=20, verify=False,
                             allow_redirects=True, proxies=proxies_for(u))
        except Exception as e:
            last_err = f"页面请求失败：{e}"
            continue

        if "/404" in r.url:
            last_err = "token 已失效"
            continue
        if "/login" in r.url:
            last_err = "被要求登录"
            continue

        note = xhs_extract_note(r.text)
        if not note:
            last_err = "页面里没有笔记数据"
            continue
        res = xhs_build(note, nid, r.url)
        if res.get("items") or res.get("images"):
            return res, ""
        last_err = "笔记里没有视频也没有图片"

    return None, last_err or "解析失败"


# ----------------------------------------------------------------------------
# 拼多多（多多视频 / 商品页）—— 必须带本地登录态
# ----------------------------------------------------------------------------
# 实测结论（2026-11）：mobile.yangkeduo.com 的 dsp_detail 接口对未登录请求
# 一律返回 403 / error_code 40001，即使带上有效的 anti-content 签名也一样，
# 说明"是否登录"这一关排在签名之前。所以这里走"本地登录一次，复用登录态"。
PDD_PROFILE_DIR = os.path.join(BASE_DIR, "_profile", "pdd")
PDD_MARK = os.path.join(BASE_DIR, "_profile", "pdd_login.json")
PDD_LOGIN_RUNNING = threading.Event()


def is_pdd(host):
    return "yangkeduo.com" in host or "pinduoduo.com" in host


def pdd_logged_in():
    try:
        with open(PDD_MARK, encoding="utf-8") as f:
            return bool(json.load(f).get("token"))
    except Exception:
        return False


def _pdd_playwright():
    from playwright.sync_api import sync_playwright
    return sync_playwright


def pdd_login_blocking(timeout=300):
    """弹出真实浏览器让用户登录，登录成功后把登录态存下来"""
    PDD_LOGIN_RUNNING.set()
    try:
        os.makedirs(PDD_PROFILE_DIR, exist_ok=True)
        sp = _pdd_playwright()
        with sp() as p:
            ctx = p.chromium.launch_persistent_context(
                PDD_PROFILE_DIR, headless=False, channel="msedge",
                viewport={"width": 460, "height": 920}, locale="zh-CN",
            )
            pg = ctx.pages[0] if ctx.pages else ctx.new_page()
            try:
                pg.goto("https://mobile.yangkeduo.com/login.html",
                        wait_until="domcontentloaded", timeout=45000)
            except Exception:
                pass
            token = ""
            t0 = time.time()
            away = 0          # 连续多少次检测到"已离开登录页"
            while time.time() - t0 < timeout:
                names = {}
                for c in ctx.cookies():
                    names[c["name"]] = c["value"]
                # 登录成功的标志：拿到访问令牌（不同版本字段名略有差异）
                for key in ("PDDAccessToken", "pdd_user_id", "PDD_USER_ID",
                            "pdd_user_uin", "pdd_access_token"):
                    if names.get(key):
                        token = names[key]
                        break
                # 退一步：连续两次检测到已离开登录页，也算登录成功
                if not token:
                    try:
                        away = away + 1 if "login.html" not in (pg.url or "") else 0
                    except Exception:
                        away = 0
                    if away >= 2:
                        token = names.get("api_uid") or "session"
                if token:
                    break
                time.sleep(2)
            cookies = {c["name"]: c["value"] for c in ctx.cookies()}
            try:
                ctx.close()
            except Exception:
                pass
        if token:
            os.makedirs(os.path.dirname(PDD_MARK), exist_ok=True)
            with open(PDD_MARK, "w", encoding="utf-8") as f:
                json.dump({"token": token, "cookies": cookies,
                           "time": time.time()}, f, ensure_ascii=False)
            print("✅ 拼多多登录态已保存")
            return True
        print("⚠️ 拼多多登录超时，未取到登录态")
        return False
    except Exception as e:
        print(f"⚠️ 拼多多登录流程出错：{e}")
        return False
    finally:
        PDD_LOGIN_RUNNING.clear()


def _pdd_open(ctx_owner, headless):
    """用固定 profile 打开拼多多，并抹掉自动化特征"""
    ctx = ctx_owner.chromium.launch_persistent_context(
        PDD_PROFILE_DIR, headless=headless, channel="msedge",
        user_agent=UA_MOBILE, viewport={"width": 414, "height": 896},
        locale="zh-CN", is_mobile=True, has_touch=True,
        args=["--disable-blink-features=AutomationControlled"],
    )
    try:
        ctx.add_init_script(
            "Object.defineProperty(navigator,'webdriver',{get:()=>undefined});")
    except Exception:
        pass
    return ctx


_VID_JS = """() => {
    const out = [];
    document.querySelectorAll('video').forEach(v => {
        if (v.src) out.push(v.src);
        if (v.currentSrc) out.push(v.currentSrc);
        const s = v.querySelector && v.querySelector('source');
        if (s && s.src) out.push(s.src);
    });
    try {
        performance.getEntriesByType('resource').forEach(e => {
            if (/\\.mp4|\\.m3u8/.test(e.name)) out.push(e.name);
        });
    } catch (e) {}
    return [...new Set(out)];
}"""

_IMG_JS = """() => {
    const out = [];
    document.querySelectorAll('img').forEach(i => {
        const s = i.currentSrc || i.src || '';
        if (s && /pddpic\\.com|yangkeduo/.test(s)) out.push(s);
    });
    try {
        performance.getEntriesByType('resource').forEach(e => {
            if (/pddpic\\.com.*\\.(jpe?g|png|webp)/.test(e.name)) out.push(e.name);
        });
    } catch (e) {}
    return [...new Set(out)];
}"""


def pdd_render(url, headless=True):
    """用登录态打开分享页，返回 (数据, 错误码)；错误码 need_login 表示登录态无效"""
    sp = _pdd_playwright()
    with sp() as p:
        ctx = _pdd_open(p, headless)
        try:
            pg = ctx.pages[0] if ctx.pages else ctx.new_page()
            pg.goto(url, wait_until="domcontentloaded", timeout=45000)
            pg.wait_for_timeout(6500)
            if "login.html" in pg.url:
                return None, "need_login"
            vids = pg.evaluate(_VID_JS)
            imgs = pg.evaluate(_IMG_JS)
            title = pg.evaluate(
                "() => { const m = document.querySelector('meta[property=\"og:title\"]');"
                "return ((m && m.content) || document.title || '').trim(); }")
            cover = pg.evaluate(
                "() => { const v = document.querySelector('video');"
                "return v ? (v.poster || '') : ''; }")
            return {"vids": vids, "imgs": imgs, "title": title, "cover": cover}, ""
        finally:
            try:
                ctx.close()
            except Exception:
                pass


def pdd_parse(url):
    """带登录态打开分享页，直接从渲染后的页面里取视频直链"""
    if not pdd_logged_in():
        return None, "还没登录拼多多"
    try:
        _pdd_playwright()
    except Exception:
        return None, "本机缺少 playwright，无法走登录通道"

    data, err = None, ""
    # 无头模式被识别时，用有头模式再试一次（有头窗口会短暂出现）
    for headless in (True, False):
        try:
            data, err = pdd_render(url, headless=headless)
        except Exception as e:
            return None, f"打开页面失败：{str(e)[:80]}"
        if data or err != "need_login":
            break

    if not data:
        if err == "need_login":
            return None, "登录态已失效"
        return None, err or "页面打不开"

    vids = [v for v in (data.get("vids") or []) if v.startswith("http")]
    imgs = [u for u in (data.get("imgs") or []) if u.startswith("http")
            and not re.search(r"logo|/icon/|\.ico", u, re.I)]
    title = re.sub(r"^拼多多\s*[丨|]\s*", "", data.get("title") or "") or "拼多多内容"
    cover = data.get("cover") or ""

    if not vids and not imgs:
        return None, "页面里没有视频/图片（作品可能已下架，或这条是纯文本内容）"

    items = []
    if vids:
        items.append({
            "kind": "video",
            "url": vids[0],
            "download_url": vids[0],
            "title": title,
            "cover": cover or (imgs[0] if imgs else ""),
            "duration": "",
            "qualities": ["原始画质"],
            "extractor": "拼多多",
            "referer": "https://mobile.yangkeduo.com/",
        })

    return {
        "ok": True,
        "source": "pdd-login",
        "site": "拼多多",
        "kind": "video" if vids else "image",
        "title": title,
        "author": "",
        "items": items,
        "images": imgs[:24],
        "text": "",
        "final_url": url,
    }, ""


# ----------------------------------------------------------------------------
# 统一解析入口
# ----------------------------------------------------------------------------
def parse_link(raw_url, quality="1080p"):
    url = normalize_url(raw_url)
    host = urllib.parse.urlparse(url).netloc.lower()
    is_douyin = "douyin.com" in host or "iesdouyin.com" in host
    is_xhs = "xiaohongshu.com" in host or "xhslink.com" in host
    douyin_err = ""

    # ---- 通道 0: 抖音免登录（ttwid 访客身份 + 移动端分享页）----
    if is_douyin:
        res, douyin_err = douyin_parse(url)
        if res and (res.get("items") or res.get("images")):
            return res, ""
        print(f"⚠️ 抖音免登录通道未取到内容（{douyin_err}），降级 yt-dlp")

    # ---- 通道 0.5: 小红书免登录（分享链接自带的 xsec_token）----
    xhs_err = ""
    if is_xhs:
        res, xhs_err = xhs_parse(url)
        if res and (res.get("items") or res.get("images")):
            return res, ""
        print(f"⚠️ 小红书通道未取到内容（{xhs_err}），降级 yt-dlp")

    # ---- 通道 0.6: 拼多多（本地登录态 + 浏览器渲染）----
    pdd_err = ""
    if is_pdd(host):
        res, pdd_err = pdd_parse(url)
        if res and (res.get("items") or res.get("images")):
            return res, ""
        print(f"⚠️ 拼多多通道未取到内容（{pdd_err}），降级 yt-dlp")

    # ---- 通道 1: yt-dlp ----
    if ytdlp_available():
        info, err = run_ytdlp_json(url)
        need_cookie = any(s in host for s in COOKIE_SITES)
        if not info and need_cookie:
            # 直连拿不到，再试浏览器 Cookie（读不到的直接跳过）
            for browser in ("chrome", "edge"):
                if browser in BROKEN_COOKIE:
                    continue
                info, err = run_ytdlp_json(url, use_cookie=browser, timeout=50)
                if info:
                    break

        if info:
            # 合集 / 图文帖
            if info.get("_type") == "playlist" and info.get("entries"):
                items = []
                for e in info["entries"][:20]:
                    if not e:
                        continue
                    items.append({
                        "kind": "video",
                        "url": e.get("webpage_url") or e.get("url") or "",
                        "download_url": e.get("webpage_url") or e.get("url") or "",
                        "title": e.get("title") or info.get("title") or "未命名",
                        "cover": pick_thumbnail(e),
                        "duration": fmt_duration(e.get("duration")),
                        "qualities": ["最高", "1080P", "720P", "音频"],
                        "extractor": info.get("extractor_key", ""),
                    })
                return {
                    "ok": True, "source": "yt-dlp", "site": info.get("extractor_key", ""),
                    "title": info.get("title") or "合集",
                    "items": items, "text": info.get("description") or "",
                    "images": [], "final_url": url,
                }, ""

            cover = pick_thumbnail(info)
            title = info.get("title") or "未命名视频"
            extractor = info.get("extractor_key") or ""
            text = info.get("description") or ""
            images = []

            # yt-dlp 的通用 extractor 说明这是个普通网页（商品页/资讯页），
            # 它只给视频，图片和文案要再嗅探一次补齐
            if extractor.lower() in ("generic", "html5mediaembed", "html5", ""):
                title = re.sub(r"\s*\(\d+\)\s*$", "", title)
                page, _ = sniff_page(url)
                if page:
                    images = page.get("images") or []
                    text = text or page.get("text") or ""
                    if not cover:
                        cover = images[0] if images else ""

            return {
                "ok": True,
                "source": "yt-dlp",
                "site": extractor or host,
                "title": title,
                "author": info.get("uploader") or info.get("channel") or "",
                "items": [{
                    "kind": "video",
                    "url": url,
                    "download_url": url,
                    "title": title,
                    "cover": cover,
                    "duration": fmt_duration(info.get("duration")),
                    "qualities": formats_summary(info) or ["最高", "1080P", "720P", "音频"],
                    "extractor": extractor,
                    "description": text[:500],
                }],
                "text": text,
                "images": images,
                "final_url": url,
            }, ""

    # ---- 通道 2: 页面嗅探（抖音/小红书已有专用通道，失败就直接给准确报错）----
    err2 = ""
    if not is_douyin and not is_xhs:
        page, err2 = sniff_page(url)
    else:
        page = None
    if page:
        items = []
        for i, v in enumerate(page["videos"]):
            items.append({
                "kind": "video", "url": v, "download_url": v,
                "title": page["title"] if len(page["videos"]) == 1 else f'{page["title"]}-{i+1}',
                "cover": page["images"][0] if page["images"] else "",
                "duration": "", "qualities": ["原始画质"],
                "referer": url, "extractor": "页面嗅探",
            })
        images = page["images"]
        return {
            "ok": True, "source": "page", "site": page["site"],
            "title": page["title"], "items": items,
            "images": images, "text": page["text"],
            "final_url": url,
        }, ""

    # ---- 全部失败 ----
    if is_douyin:
        return {
            "ok": False,
            "error": "抖音这条没解析出来：" + (douyin_err or "分享页没有返回作品数据"),
            "hint": "常见原因：作品已删除/设为私密，或访客标识被风控。重启工具会自动重新注册一次再试。",
        }, ""

    if is_xhs:
        return {
            "ok": False,
            "error": "小红书这条没解析出来：" + (xhs_err or "页面没有返回笔记数据"),
            "hint": ("小红书链接里的 xsec_token 有效期很短，过期就打不开了。"
                     "请在 App 里重新点「分享 → 复制链接」再粘过来，别从电脑浏览器地址栏复制。"),
        }, ""

    if is_pdd(host):
        if not pdd_logged_in():
            return {
                "ok": False,
                "error": "拼多多需要登录后才能读取",
                "hint": ("多多视频/商品页的接口只对登录用户下发数据，未登录一律返回未授权。"
                         "去「设置」页点「登录拼多多」，扫一次码，之后就能直接解析。"),
            }, ""
        return {
            "ok": False,
            "error": "拼多多这条没解析出来：" + (pdd_err or "页面没有返回视频"),
            "hint": ("可能是登录态过期了，去「设置」页重新登录一次；"
                     "如果这条是图文或已下架作品，页面里本来就没有视频。"),
        }, ""

    if any(k in host for k in ("taobao.com", "tmall.com")):
        return {
            "ok": False,
            "error": "这个平台的商品页需要登录才能读取",
            "hint": ("淘宝/天猫未登录会直接跳登录页，商品主图视频拿不到。"
                     "可以把商品页在浏览器里登录好再试，或者把链接发我，我针对这个平台单独做一条解析。"),
        }, ""

    return {
        "ok": False,
        "error": err2 or err or "解析失败",
        "hint": "换个链接再试，或确认这个页面是公开可访问的。",
    }, ""


# ----------------------------------------------------------------------------
# 下载执行
# ----------------------------------------------------------------------------
def update_task(tid, **kw):
    with LOCK:
        if tid in TASKS:
            TASKS[tid].update(kw)
            TASKS[tid]["updated"] = time.time()
            TASKS[tid]["_beat"] = time.time()


def new_task(**kw):
    tid = uuid.uuid4().hex[:12]
    task = {
        "id": tid, "status": "queued", "progress": 0, "speed": "",
        "size": "", "error": "", "file": "", "filename": "",
        "created": time.time(), "updated": time.time(), "kind": "video",
    }
    task.update(kw)
    with LOCK:
        TASKS[tid] = task
        while len(TASKS) > MAX_TASKS:
            for k, v in list(TASKS.items()):
                if v["status"] in ("done", "failed", "canceled"):
                    TASKS.pop(k, None)
                    break
            else:
                TASKS.popitem(last=False)
    return task


PROGRESS_RE = re.compile(r"\[download\]\s+(\d+\.?\d*)%\s+of\s+~?\s*([\d.]+\s*\w+)(?:\s+at\s+([\d.]+\s*\w+/s|Unknown speed))?")
FILE_RE = re.compile(r"\[download\]\s+Destination:\s+(.+)$")
MERGE_RE = re.compile(r"\[Merger\]|\[VideoConvertor\]|\[FixupM3u8\]")


def _watchdog(tid, proc, stall=70, total=1500):
    """下载卡住检测：长时间没有任何进展就杀掉，避免永远停在 0%"""
    t0 = time.time()
    while proc.poll() is None:
        time.sleep(4)
        with LOCK:
            beat = (TASKS.get(tid) or {}).get("_beat") or t0
        if time.time() - beat > stall or time.time() - t0 > total:
            update_task(tid, _stalled=True)
            try:
                proc.kill()
            except Exception:
                pass
            return


def download_with_ytdlp(task, url, quality, referer=None):
    tid = task["id"]
    fmt = QUALITY_MAP.get(quality, QUALITY_MAP["1080p"])
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_tmpl = os.path.join(DOWNLOAD_DIR, f"{safe_name(task['title'])}_{ts}.%(ext)s")

    cmd = ["yt-dlp", "--ignore-config", "--no-check-certificate", "--newline",
           "--no-warnings", "-f", fmt,
           "-o", out_tmpl, "--merge-output-format", "mp4",
           "--socket-timeout", "25", "--retries", "5",
           "--concurrent-fragments", "4",
           "--progress", "--print", "after_move:filepath"]
    if quality == "audio":
        cmd += ["-x", "--audio-format", "mp3"]
    if referer:
        cmd += ["--referer", referer]
    if "youtube.com" in url or "youtu.be" in url:
        cmd += ["--extractor-args", "youtube:player_client=tv"]

    site_hint = url.lower()
    cookie_tries = [None]
    if any(s in site_hint for s in COOKIE_SITES):
        # 先直连试一次（多数情况够用），失败再逐个试浏览器 Cookie
        for browser in ("chrome", "edge"):
            if browser not in BROKEN_COOKIE:
                cookie_tries.append(browser)

    last_err = ""
    for browser in cookie_tries:
        run_cmd = cmd + (["--cookies-from-browser", browser] if browser else []) + [url]
        update_task(tid, status="downloading", progress=0, speed="连接中…", error="", _stalled=False)
        try:
            p = subprocess.Popen(run_cmd, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, text=True,
                                 encoding="utf-8", errors="replace",
                                 bufsize=1, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except FileNotFoundError:
            update_task(tid, status="failed", error="未找到 yt-dlp")
            return
        except Exception as e:
            update_task(tid, status="failed", error=str(e))
            return

        with LOCK:
            TASKS[tid]["_proc"] = p
        threading.Thread(target=_watchdog, args=(tid, p), daemon=True).start()

        final_path = ""
        tail = []
        for line in iter(p.stdout.readline, ""):
            line = line.rstrip()
            if not line:
                continue
            tail.append(line)
            if len(tail) > 15:
                tail.pop(0)

            m = PROGRESS_RE.search(line)
            if m:
                pct = float(m.group(1))
                speed = m.group(3) or ""
                update_task(tid, progress=round(pct, 1), size=m.group(2),
                            speed=speed.replace("Unknown speed", "…"))
                continue
            if MERGE_RE.search(line):
                with LOCK:
                    cur = TASKS.get(tid, {}).get("progress", 0)
                update_task(tid, progress=max(cur, 96), speed="合并音轨…")
                continue
            fm = FILE_RE.search(line)
            if fm:
                final_path = fm.group(1).strip()
            if line.startswith("/") or re.match(r"^[A-Za-z]:\\", line):
                if os.path.splitext(line)[1].lower() in (".mp4", ".mkv", ".webm", ".mp3", ".m4a"):
                    final_path = line
            if "[download] 100%" in line:
                update_task(tid, progress=99.5, speed="收尾…")

            low = line.lower()
            if browser and any(h in low for h in COOKIE_FAIL_HINTS):
                BROKEN_COOKIE.add(browser)

        p.wait()
        with LOCK:
            TASKS[tid].pop("_proc", None)
            stalled = TASKS.get(tid, {}).get("_stalled")

        if p.returncode == 0:
            path = final_path
            if not path or not os.path.exists(path):
                path = newest_file(DOWNLOAD_DIR, task["created"])
            update_task(tid, status="done", progress=100, speed="",
                        file=path or "", filename=os.path.basename(path) if path else "")
            return

        if stalled:
            update_task(tid, status="failed", speed="",
                        error="下载卡住了，已自动中止（平台限速或链接过期，重新提取一次通常就好）")
            return

        last_err = next((l for l in reversed(tail)
                         if "ERROR" in l or "error" in l.lower()), "") or f"下载失败（exit {p.returncode}）"
        last_err = last_err.replace("ERROR: ", "").strip()[:180]
        if browser:
            update_task(tid, error=f"{browser} Cookie 方式失败，正在换一种…")

    update_task(tid, status="failed", error=last_err or "下载失败", speed="")


def newest_file(folder, since):
    best, best_t = None, 0
    for fn in os.listdir(folder):
        fp = os.path.join(folder, fn)
        try:
            m = os.path.getmtime(fp)
        except Exception:
            continue
        if m >= since - 5 and m > best_t:
            best, best_t = fp, m
    return best


def _download_once(task, url, headers, ts, kind="video"):
    """单次直链下载；失败抛异常，由上层换线路重试"""
    tid = task["id"]
    tmp = ""
    try:
        with http_get(url, headers=headers, stream=True, timeout=30) as r:
            r.raise_for_status()

            ct = (r.headers.get("Content-Type") or "").lower()
            if "json" in ct or "text/html" in ct:
                raise RuntimeError("返回的是网页/JSON，不是文件")

            # 扩展名：URL 里没有就用 Content-Type 兜底
            ext = os.path.splitext(urllib.parse.urlparse(url).path)[1].lower()
            if ext not in VIDEO_EXT + IMG_EXT:
                if "webp" in ct:
                    ext = ".webp"
                elif "png" in ct:
                    ext = ".png"
                elif "gif" in ct:
                    ext = ".gif"
                elif "video" in ct:
                    ext = ".mp4"
                else:
                    ext = ".jpg" if kind == "image" else ".mp4"

            name = safe_name(task["title"]) + f"_{ts}{ext}"
            path = os.path.join(DOWNLOAD_DIR, name)
            tmp = path + ".part"

            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            t0 = time.time()
            with open(tmp, "wb") as f:
                for chunk in r.iter_content(chunk_size=262144):
                    if not chunk:
                        continue
                    f.write(chunk)
                    done += len(chunk)
                    el = max(time.time() - t0, 0.1)
                    sp = done / el
                    update_task(tid,
                                progress=round(done / total * 100, 1) if total else 0,
                                size=human_size(total) if total else human_size(done),
                                speed=f"{human_size(sp)}/s")
            if done < 1024:
                raise RuntimeError("文件为空")
        os.replace(tmp, path)
        update_task(tid, status="done", progress=100, speed="",
                    file=path, filename=name)
        return True
    except Exception:
        try:
            if tmp and os.path.exists(tmp):
                os.remove(tmp)
        except Exception:
            pass
        raise


def download_direct(task, url, referer=None, kind="video"):
    """直链下载（抖音直链 / 页面嗅探出来的 mp4 / 图片）

    抖音的 vid 是会失效的：分享页给的地址可能指向一个已经下架/换通道的作品，
    直接下会 404。所以这里准备一串候选地址，挨个试，最后用 yt-dlp 拿原始链接兜底。
    """
    tid = task["id"]
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")

    headers = dict(douyin_headers(url))
    if referer and not is_douyin_media(url):
        headers["Referer"] = referer

    update_task(tid, status="downloading", progress=0, speed="连接中…")

    cands = [url]
    for u in (task.get("alt_urls") or []):
        if u and u not in cands:
            cands.append(u)
    if is_douyin_media(url):
        vid = douyin_vid(url)
        if vid:
            for extra in (f"https://aweme.snssdk.com/aweme/v1/playwm/?video_id={vid}",
                          f"https://www.douyin.com/aweme/v1/play/?video_id={vid}",
                          f"https://api.amemv.com/aweme/v1/play/?video_id={vid}"):
                if extra not in cands:
                    cands.append(extra)

    last_err = None
    for i, u in enumerate(cands):
        if i:
            update_task(tid, progress=0, size="", speed=f"换线路重试 {i + 1}/{len(cands)}…")
        try:
            if is_douyin_media(u):
                h = dict(douyin_headers(u))
            else:
                h = dict(headers)
                if referer:
                    h["Referer"] = referer
            return _download_once(task, u, h, ts, kind)
        except Exception as e:
            last_err = e

    # 所有直链都取不到 -> 先走网页端签名地址兜底，再退 yt-dlp
    src = (task.get("source") or "").strip()
    if is_douyin_media(url) or "douyin.com" in src:
        probe = src if src and "douyin" in src else url
        update_task(tid, progress=0, size="", error="",
                    speed="通用网关取不到，改从网页版取签名直链…")
        for u in douyin_browser_urls(probe):
            try:
                return _download_once(task, u,
                                      {"User-Agent": UA,
                                       "Referer": "https://www.douyin.com/"},
                                      ts, kind)
            except Exception as e:
                last_err = e

    if src and not is_douyin_media(src):
        update_task(tid, progress=0, size="", error="", speed="直链失效，改用下载引擎重试…")
        download_with_ytdlp(task, src, task.get("quality", "1080p"), referer)
        with LOCK:
            cur = dict(TASKS.get(tid) or {})
        if cur.get("status") == "done" or cur.get("error"):
            return

    msg = f"下载失败：{last_err}"
    if is_douyin_media(url) and "404" in str(last_err):
        msg = ("抖音服务器上取不到这个视频（视频地址已失效，作品可能被下架、"
               "设为不可见，或只对部分用户开放）。可以换个作品试试，或先在网页版确认能正常播放。")
    update_task(tid, status="failed", error=msg)


def task_worker(tid):
    with LOCK:
        task = dict(TASKS.get(tid) or {})
    if not task:
        return
    try:
        if task.get("mode") == "direct":
            download_direct(task, task["url"], task.get("referer"), task.get("kind", "video"))
        else:
            download_with_ytdlp(task, task["url"], task.get("quality", "1080p"),
                                task.get("referer"))
    except Exception as e:
        update_task(tid, status="failed", error=str(e))


def active_count():
    with LOCK:
        return sum(1 for t in TASKS.values() if t["status"] in ("queued", "downloading"))


def dispatch():
    """简单的并发调度：最多 MAX_CONCURRENT 个同时跑"""
    slots = MAX_CONCURRENT - active_count()
    if slots <= 0:
        return
    started = []
    with LOCK:
        for t in TASKS.values():
            if slots <= 0:
                break
            if t["status"] == "queued" and not t.get("_started"):
                t["_started"] = True
                t["status"] = "starting"
                started.append(t["id"])
                slots -= 1
    for tid in started:
        threading.Thread(target=task_worker, args=(tid,), daemon=True).start()


# ----------------------------------------------------------------------------
# 路由
# ----------------------------------------------------------------------------
@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/env")
def api_env():
    try:
        v = subprocess.run(["yt-dlp", "--version"], capture_output=True, text=True,
                           timeout=10).stdout.strip()
    except Exception:
        v = ""
    return jsonify({
        "ytdlp": v, "ready": bool(v),
        "download_dir": DOWNLOAD_DIR,
        "concurrent": MAX_CONCURRENT,
        "pdd_logged_in": pdd_logged_in(),
        "pdd_logging": PDD_LOGIN_RUNNING.is_set(),
    })


@app.route("/api/pdd/status")
def api_pdd_status():
    return jsonify({"ok": True, "logged_in": pdd_logged_in(),
                    "running": PDD_LOGIN_RUNNING.is_set()})


@app.route("/api/pdd/login", methods=["POST"])
def api_pdd_login():
    """弹出浏览器窗口让用户登录一次，登录态持久化到本地"""
    if PDD_LOGIN_RUNNING.is_set():
        return jsonify({"ok": True, "running": True, "msg": "登录窗口已经打开了"})
    threading.Thread(target=pdd_login_blocking, daemon=True).start()
    time.sleep(0.4)
    return jsonify({"ok": True, "running": True,
                    "msg": "已打开登录窗口，请在窗口里完成登录"})


@app.route("/api/pdd/logout", methods=["POST"])
def api_pdd_logout():
    try:
        if os.path.exists(PDD_MARK):
            os.remove(PDD_MARK)
    except Exception:
        pass
    return jsonify({"ok": True})


@app.route("/api/parse", methods=["POST"])
def api_parse():
    data = request.get_json(silent=True) or {}
    text = (data.get("text") or data.get("url") or "").strip()
    if not text:
        return jsonify({"ok": False, "error": "请先粘贴链接"})

    urls = extract_urls(text)
    if not urls:
        return jsonify({"ok": False, "error": "没有识别到链接，请检查粘贴内容"})

    target = urls[0]
    result, err = parse_link(target)
    if not result.get("ok"):
        return jsonify(result)

    # 多链接一起粘：追加解析其余链接
    extra = []
    for u in urls[1:4]:
        r2, _ = parse_link(u)
        if r2 and r2.get("ok"):
            extra.extend(r2.get("items") or [])
            result["images"] = (result.get("images") or []) + (r2.get("images") or [])
    if extra:
        result["items"] = (result.get("items") or []) + extra

    result["url"] = target
    result["raw_input"] = text
    return jsonify(result)


@app.route("/api/download", methods=["POST"])
def api_download():
    data = request.get_json(silent=True) or {}
    url = (data.get("url") or "").strip()
    if not url:
        return jsonify({"ok": False, "error": "缺少下载地址"})

    quality = data.get("quality") or "1080p"
    mode = data.get("mode") or ("direct" if data.get("kind") == "image" else "ytdlp")

    # 抖音直链：按画质改写 ratio，并且直接用 CDN 地址下（无需 yt-dlp 再解析）
    alt_urls = data.get("alt_urls") or []
    if is_douyin_media(url):
        url = douyin_set_ratio(url, quality)
        alt_urls = [douyin_set_ratio(u, quality) for u in alt_urls if u]
        mode = "direct"

    task = new_task(
        url=url,
        title=data.get("title") or "未命名",
        cover=data.get("cover") or "",
        quality=quality,
        kind=data.get("kind") or "video",
        referer=data.get("referer") or "",
        mode=mode,
        site=data.get("site") or "",
        source=(data.get("source") or "").strip(),
        alt_urls=alt_urls,
    )
    dispatch()
    return jsonify({"ok": True, "task": public_task(task)})


def public_task(t):
    return {k: v for k, v in t.items() if not k.startswith("_")}


@app.route("/api/tasks")
def api_tasks():
    with LOCK:
        items = [public_task(t) for t in TASKS.values()]
    items.sort(key=lambda x: x["created"], reverse=True)
    return jsonify({"tasks": items, "active": active_count()})


@app.route("/api/task/<tid>")
def api_task(tid):
    with LOCK:
        t = TASKS.get(tid)
        if not t:
            return jsonify({"ok": False}), 404
        return jsonify({"ok": True, "task": public_task(t)})


@app.route("/api/cancel", methods=["POST"])
def api_cancel():
    tid = (request.get_json(silent=True) or {}).get("id")
    with LOCK:
        t = TASKS.get(tid)
    if not t:
        return jsonify({"ok": False, "error": "任务不存在"})
    proc = t.get("_proc")
    if proc:
        try:
            proc.terminate()
        except Exception:
            pass
    update_task(tid, status="canceled", speed="")
    return jsonify({"ok": True})


@app.route("/api/clear", methods=["POST"])
def api_clear():
    with LOCK:
        for k in [k for k, v in TASKS.items() if v["status"] in ("done", "failed", "canceled")]:
            TASKS.pop(k, None)
    return jsonify({"ok": True})


@app.route("/api/reveal", methods=["POST"])
def api_reveal():
    tid = (request.get_json(silent=True) or {}).get("id")
    target = DOWNLOAD_DIR
    if tid:
        with LOCK:
            t = TASKS.get(tid)
        if t and t.get("file"):
            target = t["file"]
    try:
        if os.path.isdir(target):
            os.startfile(target)          # noqa: S606
        else:
            subprocess.Popen(["explorer", "/select,", target])
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})


@app.route("/api/file/<tid>")
def api_file(tid):
    with LOCK:
        t = TASKS.get(tid)
    if not t or not t.get("file") or not os.path.exists(t["file"]):
        abort(404)
    return send_from_directory(os.path.dirname(t["file"]),
                               os.path.basename(t["file"]), as_attachment=True)


@app.route("/api/proxy_image")
def api_proxy_image():
    """封面/图片走本地代理，绕过防盗链"""
    u = request.args.get("u", "")
    if not u.startswith("http"):
        abort(400)
    ref = request.args.get("ref", "")
    # 抖音 CDN 要移动端 UA + douyin Referer，其它站点用普通浏览器 UA
    headers = dict(douyin_headers(u))
    if ref and not is_douyin_media(u):
        headers["Referer"] = ref
    try:
        r = requests.get(u, headers=headers, timeout=15, verify=False, stream=True,
                         proxies=proxies_for(u))
        return app.response_class(r.iter_content(8192),
                                  content_type=r.headers.get("Content-Type", "image/jpeg"))
    except Exception:
        abort(502)


def main():
    print("\n" + "=" * 52)
    print("  视频提取工具  ·  本地版")
    print("=" * 52)
    try:
        v = subprocess.run(["yt-dlp", "--version"], capture_output=True, text=True,
                           timeout=10).stdout.strip()
        print(f"  ✅ 下载引擎 yt-dlp: {v}")
    except Exception:
        print("  ⚠️  未检测到 yt-dlp，短视频平台将无法解析")
        print("     安装: pip install -U yt-dlp")
    try:
        fv = subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True,
                            timeout=10).stdout.splitlines()[0]
        print(f"  ✅ 音视频合并 ffmpeg: 就绪")
    except Exception:
        print("  ⚠️  未检测到 ffmpeg，高画质视频可能无法合并音轨")
    print(f"  📁 保存目录: {DOWNLOAD_DIR}")

    import socket
    import webbrowser
    # 默认监听全部网卡：本机用 127.0.0.1，局域网同事用本机 IP 访问
    lan_ip = ""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("223.5.5.5", 80))
        lan_ip = s.getsockname()[0]
        s.close()
    except Exception:
        pass
    port = 18080
    for p in range(18080, 18095):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", p)) != 0:
                port = p
                break

    url = f"http://127.0.0.1:{port}"
    print(f"  🌐 本机使用:   {url}")
    if lan_ip:
        print(f"  🌐 局域网使用: http://{lan_ip}:{port}  （发给同事，需防火墙放行 {port} 端口）")
    print("=" * 52)
    print("  关闭窗口即可退出\n")
    threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    try:
        app.run(host="0.0.0.0", port=port, debug=False, threaded=True,
                use_reloader=False)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
