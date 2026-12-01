"""视频号（weixin.qq.com/sph/...）解析与下载。

链路：
  ① 腾讯元宝解析接口（需登录 Cookie）把分享链接换成 wx_export_id + playable_url
  ② 打开 playable_url（预览播放页），由页面自己去调 feed/get_feed_info，
     从中截获真实 videoUrl（带 encfilekey/token/sign 的 CDN 直链）
  ③ 带浏览器 UA + Referer 下载，最后校验 MP4 结构

凭证：.state/sph_cookie.json，需含 hy_user / hy_token / hy_source
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import time
from urllib.parse import parse_qs, urlparse

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(os.path.dirname(HERE), ".state")
COOKIE_FILE = os.path.join(STATE, "sph_cookie.json")
LEGACY_COOKIE_FILE = os.path.join(STATE, "_yb_cookie.json")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

S = requests.Session()
S.trust_env = False


class SphError(RuntimeError):
    pass


def load_cookie() -> str:
    for p in (COOKIE_FILE, LEGACY_COOKIE_FILE):
        if os.path.exists(p):
            try:
                c = json.load(open(p, encoding="utf-8"))
            except Exception:
                continue
            if c.get("hy_token"):
                return "; ".join(f"{k}={v}" for k, v in c.items())
    raise SphError(
        "缺少元宝登录态。请先运行 scripts/sph_login.py 登录一次，"
        f"凭证会保存到 {COOKIE_FILE}")


def parse(share_url: str) -> dict:
    """分享链接 -> {export_id, playable_url, author, desc, cover}"""
    cookie = load_cookie()
    h = {
        "User-Agent": UA,
        "Content-Type": "application/json",
        "Cookie": cookie,
        "X-Source": "web",
        "X-Requested-With": "XMLHttpRequest",
        "Origin": "https://yuanbao.tencent.com",
        "Referer": "https://yuanbao.tencent.com/",
    }
    body = {"type": "video_channel_url", "url": share_url, "scene": 1}
    r = S.post("https://yuanbao.tencent.com/api/weixin/get_parse_result",
               headers=h, json=body, timeout=30, verify=False)
    if r.status_code == 401:
        raise SphError("元宝登录态已失效（401），请重新运行 scripts/sph_login.py")
    try:
        j = r.json()
    except Exception:
        raise SphError(f"元宝返回非 JSON: HTTP {r.status_code}")
    if j.get("code") != 0:
        raise SphError(f"元宝解析失败: {j.get('code')} {j.get('msg')}")
    d = j.get("data") or {}
    if not d.get("playable_url"):
        raise SphError("元宝没有返回 playable_url，可能是私密、已删除或暂不支持的内容")
    return {
        "export_id": d.get("wx_export_id", ""),
        "playable_url": d["playable_url"],
        "author": d.get("author", ""),
        "desc": d.get("desc", ""),
        "cover": d.get("cover_url", ""),
    }


def _feed_direct(playable_url: str, export_id: str) -> str | None:
    """尝试纯请求换直链；部分内容会被判“暂时无法播放”，失败返回 None。"""
    q = parse_qs(urlparse(playable_url).query)
    tok = (q.get("token") or [""])[0]
    eid = (q.get("eid") or [""])[0]
    if not tok or not eid:
        return None
    page = "https://channels.weixin.qq.com/finder-preview/pages/feed"
    rid = f"{os.urandom(4).hex()}-{os.urandom(4).hex()}"
    h = {"User-Agent": UA, "Content-Type": "application/json",
         "Referer": page, "Origin": "https://channels.weixin.qq.com",
         "Accept": "application/json"}
    params = {"_rid": rid, "_pageUrl": page, "token": tok,
              "entry_scene": "0", "eid": eid}
    body = {"baseReq": {"generalToken": tok}, "exportId": export_id}
    try:
        r = S.post("https://channels.weixin.qq.com/finder-preview/api/feed/get_feed_info",
                   params=params, headers=h, json=body, timeout=25, verify=False)
        fi = ((r.json().get("data") or {}).get("feedInfo")) or {}
        return fi.get("videoUrl") or None
    except Exception:
        return None


def _feed_browser(playable_url: str) -> str:
    """用浏览器打开播放页，截获页面自己请求到的 videoUrl。"""
    from playwright.async_api import async_playwright

    found: dict[str, str] = {}

    async def run() -> None:
        async with async_playwright() as p:
            b = await p.chromium.launch(headless=True, channel="msedge")
            ctx = await b.new_context(user_agent=UA, locale="zh-CN")
            pg = await ctx.new_page()

            async def on_resp(r):
                if "get_feed_info" in r.url:
                    try:
                        t = await r.text()
                    except Exception:
                        return
                    m = re.search(r'"videoUrl":"([^"]+)"', t)
                    if m and "videoUrl" not in found:
                        found["videoUrl"] = m.group(1).replace("\\u0026", "&")

            pg.on("response", lambda r: asyncio.ensure_future(on_resp(r)))
            try:
                await pg.goto(playable_url, wait_until="domcontentloaded", timeout=60000)
            except Exception:
                pass
            for _ in range(12):
                if "videoUrl" in found:
                    break
                await pg.wait_for_timeout(1500)
            await b.close()

    asyncio.run(run())
    if "videoUrl" not in found:
        raise SphError("页面没有下发视频地址，可能已失效或受权限限制")
    return found["videoUrl"]


def resolve(share_url: str) -> dict:
    """分享链接 -> 完整信息（含 videoUrl）"""
    info = parse(share_url)
    vu = _feed_direct(info["playable_url"], info["export_id"])
    if not vu:
        vu = _feed_browser(info["playable_url"])
    # 封面/作者等以元宝返回为准，直链以 feed 为准
    info["videoUrl"] = vu
    return info


def sanitize(text: str, limit: int = 60) -> str:
    s = re.sub(r'[\\/:*?"<>|\r\n\t]', "_", text or "").strip()
    s = re.sub(r"_+", "_", s).strip("_ .")
    return s[:limit] or "视频号视频"


def download(video_url: str, out_path: str) -> int:
    h = {"User-Agent": UA, "Referer": "https://channels.weixin.qq.com/"}
    r = S.get(video_url, headers=h, timeout=180, stream=True, verify=False)
    if r.status_code != 200:
        raise SphError(f"CDN 返回 {r.status_code}，直链可能已过期")
    part = out_path + ".part"
    n = 0
    with open(part, "wb") as f:
        for ch in r.iter_content(262144):
            if ch:
                f.write(ch)
                n += len(ch)
    os.replace(part, out_path)
    with open(out_path, "rb") as f:
        head = f.read(64)
    if b"ftyp" not in head[:20]:
        raise SphError("下载结果不是标准 MP4（可能被加密），文件已保留待检查")
    return n


def get(share_url: str, out_dir: str, name: str | None = None) -> dict:
    info = resolve(share_url)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    base = name or f"视频号_{sanitize(info['author'], 20)}_{sanitize(info['desc'])}"
    out_path = os.path.join(out_dir, f"{base}_{stamp}.mp4")
    size = download(info["videoUrl"], out_path)
    info["file"] = out_path
    info["size"] = size
    return info
