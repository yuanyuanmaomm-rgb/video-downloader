#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
vd.py —— 「视频下载工具」的无界面 CLI，供 Agent / 终端调用。

底层复用 H:\\视频下载工具 里的 Flask 服务（解析 + 下载调度），
本脚本只做三件事：确保服务在跑、把链接逐条解析、逐条下载并等到落盘。

用法：
    vd.py status
    vd.py parse "<链接或整段分享文字>"
    vd.py get   "<链接>" [更多链接...] [--quality 1080p] [--images] [--limit 3] [--out DIR]

所有命令都把结果以 JSON 打到 stdout，进度/日志打到 stderr。
"""

import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(HERE)

# 工具本体目录：不再写死路径，交给 paths.py 按「环境变量 → 同级目录 → 常见位置」找
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import paths as _paths

TOOL_DIR = _paths.tool_dir(required=False)

# 解释器：跟着当前运行 vd.py 的那个走，换机器不用改
PY_EXE = sys.executable
_PYW = os.path.join(os.path.dirname(PY_EXE), "pythonw.exe")
PYW_EXE = _PYW if os.path.isfile(_PYW) else PY_EXE
STATE_DIR = os.path.join(SKILL_DIR, ".state")
PORT_FILE = os.path.join(STATE_DIR, "port")
LOG_FILE = os.path.join(STATE_DIR, "server.log")
SERVE_PY = os.path.join(HERE, "_serve.py")

PORTS = list(range(18080, 18095))
DETACHED = 0x00000008 | 0x00000200 | 0x08000000  # DETACHED | NEW_PROCESS_GROUP | NO_WINDOW
BREAKAWAY = 0x01000000                            # CREATE_BREAKAWAY_FROM_JOB

# 强制不走系统代理：本机回环地址一旦走代理就必然连不上
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------
def http(path, data=None, port=None, timeout=180):
    url = f"http://127.0.0.1:{port}{path}"
    headers = {"Accept": "application/json"}
    body = None
    method = "GET"
    if data is not None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
        method = "POST"
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    with _OPENER.open(req, timeout=timeout) as r:
        raw = r.read().decode("utf-8", "replace")
    return json.loads(raw) if raw.strip() else {}


def log(msg):
    sys.stderr.write(msg + "\n")
    sys.stderr.flush()


# ---------------------------------------------------------------------------
# 服务生命周期
# ---------------------------------------------------------------------------
def probe(port, timeout=2):
    try:
        env = http("/api/env", port=port, timeout=timeout)
        return env if isinstance(env, dict) else None
    except Exception:
        return None


def free_port(start=18080, end=18095):
    for p in range(start, end):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", p)) != 0:
                return p
    raise RuntimeError("18080-18094 端口都被占用了")


def cached_port():
    try:
        with open(PORT_FILE, "r", encoding="utf-8") as f:
            p = int((f.read() or "").strip())
        if 1 < p < 65536:
            return p
    except Exception:
        pass
    return None


def find_port():
    p = cached_port()
    if p and probe(p):
        return p
    for p in PORTS:
        if probe(p, timeout=1):
            try:
                os.makedirs(STATE_DIR, exist_ok=True)
                with open(PORT_FILE, "w", encoding="utf-8") as f:
                    f.write(str(p))
            except Exception:
                pass
            return p
    return None


def start_server(wait=90):
    global TOOL_DIR
    if not TOOL_DIR:
        # 抛出的错误里会列出所有尝试过的路径，方便用户直接用 VD_TOOL_DIR 指定
        TOOL_DIR = _paths.tool_dir(required=True)
    if not os.path.isdir(TOOL_DIR):
        raise RuntimeError(f"工具目录不存在：{TOOL_DIR}")
    if not os.path.isfile(os.path.join(TOOL_DIR, "app.py")):
        raise RuntimeError(f"找不到 {TOOL_DIR}\\app.py")

    port = free_port()
    os.makedirs(STATE_DIR, exist_ok=True)
    exe = PYW_EXE if os.path.isfile(PYW_EXE) else PY_EXE
    py = exe
    if exe == PY_EXE:
        # 没有 pythonw 时仍可启动，只是会带一个控制台窗口
        pass

    logf = open(LOG_FILE, "ab")
    logf.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} start on {port} =====\n".encode("utf-8"))
    logf.flush()

    cmd = [py, SERVE_PY, str(port)]

    def _spawn(flags):
        subprocess.Popen(cmd, cwd=TOOL_DIR, stdin=subprocess.DEVNULL,
                         stdout=logf, stderr=logf, creationflags=flags, close_fds=True)

    try:
        # 优先脱离当前作业对象，这样关掉这次调用服务也能活着
        _spawn(DETACHED | BREAKAWAY)
    except Exception:
        try:
            _spawn(DETACHED)
        except Exception as e:
            logf.close()
            raise RuntimeError(f"服务启动失败：{e}")
    logf.close()

    t0 = time.time()
    while time.time() - t0 < wait:
        if probe(port):
            with open(PORT_FILE, "w", encoding="utf-8") as f:
                f.write(str(port))
            log(f"[vd] 本地服务已启动：127.0.0.1:{port}")
            return port
        time.sleep(0.6)
    raise RuntimeError(f"服务启动超时（{wait}s），看日志：{LOG_FILE}")


def ensure_server():
    p = find_port()
    if p:
        return p
    log("[vd] 服务没在跑，正在后台拉起…")
    return start_server()


# ---------------------------------------------------------------------------
# 参数美化
# ---------------------------------------------------------------------------
def human(n):
    try:
        n = float(n)
    except Exception:
        return ""
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.1f} {unit}"
        n /= 1024
    return ""


def file_size(path):
    try:
        return human(os.path.getsize(path))
    except Exception:
        return ""


# ---- 视频号（weixin.qq.com/sph/...）：走元宝 + feed 接口，不经过本地服务 ----

SPH_RE = re.compile(
    r"(weixin\.qq\.com/sph/|channels\.weixin\.qq\.com/finder-preview/pages/(?:sph|feed))")


def is_sph(text):
    return bool(SPH_RE.search(text or ""))


def _do_sph(raw, args):
    """解析并下载一条视频号内容，返回与其它平台一致的结果结构。"""
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    import sph

    entry = {"input": raw, "ok": True, "site": "视频号", "title": "", "author": "",
             "videos_found": 1, "images_found": 0, "text": "", "files": []}

    if args.dry_run:
        try:
            info = sph.parse(raw)
        except Exception as e:
            entry["ok"] = False
            entry["error"] = str(e)
            return entry
        entry["title"] = info["desc"] or "视频号视频"
        entry["author"] = info["author"]
        entry["text"] = info["desc"]
        entry["files"] = [{"title": entry["title"], "author": info["author"],
                           "cover": info["cover"]}]
        return entry

    log("[vd] 视频号：元宝解析 → 换直链 → 下载")
    try:
        info = sph.resolve(raw)
    except Exception as e:
        entry["ok"] = False
        entry["error"] = str(e)
        return entry

    entry["title"] = info["desc"] or "视频号视频"
    entry["author"] = info["author"]
    entry["text"] = info["desc"]

    out_dir = os.path.join(TOOL_DIR, "downloads")
    os.makedirs(out_dir, exist_ok=True)
    base = f"视频号_{sph.sanitize(info['author'], 20)}_{sph.sanitize(info['desc'])}"
    out_path = os.path.join(out_dir, f"{base}_{time.strftime('%Y%m%d_%H%M%S')}.mp4")
    try:
        size = sph.download(info["videoUrl"], out_path)
        entry["files"].append({"ok": True, "title": entry["title"], "status": "done",
                               "file": out_path, "size": human(size), "error": ""})
    except Exception as e:
        entry["ok"] = False
        entry["files"].append({"ok": False, "title": entry["title"], "status": "error",
                               "file": "", "size": "", "error": str(e)})
    return entry



def pick_quality(item, want):
    """把用户想给的画质对齐到这台工具认的取值"""
    q = (want or "").lower()
    alias = {
        "best": "best", "max": "best", "最高": "best", "原画": "best",
        "4k": "best", "2160p": "best",
        "1080": "1080p", "1080p": "1080p", "高清": "1080p",
        "720": "720p", "720p": "720p",
        "480": "480p", "480p": "480p", "540p": "480p",
        "audio": "audio", "mp3": "audio", "音频": "audio", "音乐": "audio",
    }
    return alias.get(q, "1080p")


# ---------------------------------------------------------------------------
# 命令
# ---------------------------------------------------------------------------
def cmd_status(args):
    p = find_port()
    if not p:
        out = {"ok": False, "running": False,
               "tool_dir": TOOL_DIR or "(未找到，请设置环境变量 VD_TOOL_DIR 指向工具目录)",
               "hint": "服务未运行；执行任意 parse/get 会自动拉起"}
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    env = probe(p) or {}
    print(json.dumps({"ok": True, "running": True, "port": p,
                      "tool_dir": TOOL_DIR, "env": env}, ensure_ascii=False, indent=2))
    return 0


def cmd_serve(args):
    p = find_port() or start_server()
    print(json.dumps({"ok": True, "port": p, "url": f"http://127.0.0.1:{p}"},
                     ensure_ascii=False, indent=2))
    return 0


def cmd_parse(args):
    if is_sph(args.target):
        if HERE not in sys.path:
            sys.path.insert(0, HERE)
        import sph
        try:
            info = sph.parse(args.target)
            res = {"ok": True, "site": "视频号", "title": info["desc"],
                   "author": info["author"], "cover": info["cover"],
                   "has_video": bool(info.get("playable_url"))}
        except Exception as e:
            res = {"ok": False, "error": str(e)}
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 1
    port = ensure_server()
    res = http("/api/parse", {"text": args.target}, port=port, timeout=args.parse_timeout)
    res["_port"] = port
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


def cmd_sph_login(args):
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    import sph_login
    import asyncio
    asyncio.run(sph_login.main())
    return 0



def wait_task(tid, port, timeout=1800, tag=""):
    t0 = time.time()
    last = -1
    tty = sys.stderr.isatty()
    while True:
        try:
            r = http(f"/api/task/{tid}", port=port, timeout=20)
        except Exception as e:
            r = {"ok": False, "error": str(e)}
        t = r.get("task") or {}
        st = t.get("status")
        if st in ("done", "failed", "canceled"):
            if tty:
                sys.stderr.write("\r" + " " * 78 + "\r")
                sys.stderr.flush()
            return t
        pct = int(float(t.get("progress") or 0))
        if tty and pct != last:
            last = pct
            sys.stderr.write(f"\r  {tag} {pct:3d}%  {t.get('speed') or ''}"
                             f"  {t.get('size') or ''}"[:78].ljust(78))
            sys.stderr.flush()
        if time.time() - t0 > timeout:
            try:
                http("/api/cancel", {"id": tid}, port=port)
            except Exception:
                pass
            return {"id": tid, "status": "timeout", "error": f"超过 {timeout}s 未完成",
                    "file": t.get("file", ""), "title": t.get("title", "")}
        time.sleep(1.5)


def submit(body, port):
    r = http("/api/download", body, port=port, timeout=60)
    if not r.get("ok"):
        raise RuntimeError(r.get("error") or "提交下载失败")
    return r["task"]["id"]


def download_one(item, res, args, port, tag):
    """提交单条视频并等它落盘，返回结果 dict"""
    body = {
        "url": item.get("download_url") or item.get("url") or "",
        "title": item.get("title") or "未命名",
        "cover": item.get("cover") or "",
        "quality": args.quality,
        "mode": item.get("mode") or ("direct" if item.get("referer") else "ytdlp"),
        "kind": "video",
        "referer": item.get("referer") or "",
        "site": res.get("site") or "",
        "alt_urls": item.get("alt_urls") or [],
        "source": res.get("url") or res.get("raw_input") or "",
    }
    try:
        tid = submit(body, port)
        t = wait_task(tid, port, timeout=args.timeout, tag=tag)
    except Exception as e:
        return {"ok": False, "title": body["title"], "error": str(e)}

    ok = t.get("status") == "done" and bool(t.get("file"))
    out = {
        "ok": ok,
        "title": t.get("title") or body["title"],
        "status": t.get("status"),
        "file": t.get("file") or "",
        "size": file_size(t.get("file") or "") if ok else (t.get("size") or ""),
        "error": "" if ok else (t.get("error") or "下载未完成"),
    }
    return out


def cmd_get(args):
    need_server = any(not is_sph(t) for t in args.targets)
    port = ensure_server() if need_server else (cached_port() or "")
    quality = pick_quality(None, args.quality)
    args.quality = quality

    report = {"ok": True, "port": port, "quality": quality,
              "saved_dir": os.path.join(TOOL_DIR, "downloads"), "results": []}

    for raw in args.targets:
        log(f"[vd] 解析：{raw[:90]}")
        if is_sph(raw):
            entry = _do_sph(raw, args)
            if args.out and entry.get("files"):
                try:
                    os.makedirs(args.out, exist_ok=True)
                    for f in entry["files"]:
                        src = f.get("file")
                        if src and os.path.isfile(src):
                            dst = os.path.join(args.out, os.path.basename(src))
                            shutil.copy2(src, dst)
                            f["copied_to"] = dst
                    entry["copied_dir"] = os.path.abspath(args.out)
                except Exception as e:
                    entry["copy_error"] = str(e)
            if not entry["ok"]:
                report["ok"] = False
            report["results"].append(entry)
            continue
        try:
            res = http("/api/parse", {"text": raw}, port=port, timeout=args.parse_timeout)
        except Exception as e:
            report["ok"] = False
            report["results"].append({"input": raw, "ok": False, "error": f"解析请求失败：{e}"})
            continue

        if not res.get("ok"):
            report["ok"] = False
            report["results"].append({"input": raw, "ok": False,
                                      "error": res.get("error") or "解析失败",
                                      "hint": res.get("hint") or ""})
            continue

        videos = [it for it in (res.get("items") or []) if (it.get("kind") or "video") == "video"
                  and (it.get("url") or it.get("download_url"))]
        total_found = len(videos)
        if args.limit and len(videos) > args.limit:
            videos = videos[:args.limit]

        entry = {
            "input": raw,
            "ok": True,
            "site": res.get("site") or "",
            "title": res.get("title") or "",
            "author": res.get("author") or "",
            "videos_found": total_found,
            "images_found": len(res.get("images") or []),
            "text": (res.get("text") or "")[:600],
            "files": [],
        }

        if args.dry_run:
            entry["files"] = [{"title": it.get("title"), "duration": it.get("duration"),
                               "qualities": it.get("qualities")} for it in videos]
            report["results"].append(entry)
            continue

        n = len(videos)
        for i, it in enumerate(videos, 1):
            tag = f"[{i}/{n}]"
            log(f"  下载 {tag} {str(it.get('title'))[:40]}")
            r = download_one(it, res, args, port, tag)
            entry["files"].append(r)
            if not r["ok"]:
                entry["ok"] = False

        if args.images and res.get("images"):
            imgs = res["images"] if not args.image_limit else res["images"][:args.image_limit]
            base = os.path.splitext(str(res.get("title") or "image"))[0][:40]
            for i, u in enumerate(imgs, 1):
                if not str(u).startswith("http"):
                    continue
                tag = f"[图{i}/{len(imgs)}]"
                body = {"url": u, "kind": "image", "mode": "direct",
                        "title": f"{base}-{i:02d}", "referer": res.get("url") or raw,
                        "site": res.get("site") or ""}
                try:
                    tid = submit(body, port)
                    t = wait_task(tid, port, timeout=args.timeout, tag=tag)
                    ok = t.get("status") == "done" and bool(t.get("file"))
                    entry["files"].append({"ok": ok, "kind": "image", "title": t.get("title") or base,
                                           "file": t.get("file") or "", "size": file_size(t.get("file") or ""),
                                           "status": t.get("status"), "error": "" if ok else (t.get("error") or "")})
                    if not ok:
                        entry["ok"] = False
                except Exception as e:
                    entry["ok"] = False
                    entry["files"].append({"ok": False, "kind": "image", "error": str(e)})

        if not entry["ok"]:
            report["ok"] = False

        # 可选：搬到指定目录
        if args.out:
            try:
                os.makedirs(args.out, exist_ok=True)
                for f in entry["files"]:
                    src = f.get("file")
                    if src and os.path.isfile(src):
                        dst = os.path.join(args.out, os.path.basename(src))
                        shutil.copy2(src, dst)
                        f["copied_to"] = dst
                entry["copied_dir"] = os.path.abspath(args.out)
            except Exception as e:
                entry["copy_error"] = str(e)

        report["results"].append(entry)

    done = sum(1 for r in report["results"] for f in r.get("files", []) if f.get("ok"))
    report["downloaded"] = done
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] and done >= 0 else 1


def main():
    ap = argparse.ArgumentParser(prog="vd.py", description="视频下载工具 CLI")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("status", help="查看本地服务状态")
    s.set_defaults(func=cmd_status)

    s = sub.add_parser("serve", help="确保服务在跑（后台静默启动）")
    s.set_defaults(func=cmd_serve)

    s = sub.add_parser("parse", help="只解析，不下载")
    s.add_argument("target", help="链接或整段分享文字")
    s.add_argument("--parse-timeout", type=int, default=240)
    s.set_defaults(func=cmd_parse)

    s = sub.add_parser("sph-login", help="登录元宝，用于解析视频号（凭证过期时重跑）")
    s.set_defaults(func=cmd_sph_login)

    s = sub.add_parser("get", help="解析并逐条下载到本地")
    s.add_argument("targets", nargs="+", help="一个或多个链接 / 分享文字")
    s.add_argument("--quality", default="1080p",
                   help="best / 1080p / 720p / 480p / audio，默认 1080p")
    s.add_argument("--images", action="store_true", help="图文帖顺带下载图片")
    s.add_argument("--image-limit", type=int, default=0, help="最多下几张图，0=不限")
    s.add_argument("--limit", type=int, default=0, help="合集中最多下几条，0=全部（上限 20）")
    s.add_argument("--out", default="", help="下载完成后另存一份到这个目录")
    s.add_argument("--timeout", type=int, default=1800, help="单条最长等待秒数，默认 1800")
    s.add_argument("--parse-timeout", type=int, default=240)
    s.add_argument("--dry-run", action="store_true", help="只解析看清单，不下载")
    s.set_defaults(func=cmd_get)

    args = ap.parse_args()
    if not getattr(args, "func", None):
        ap.print_help()
        return 2
    try:
        return args.func(args)
    except KeyboardInterrupt:
        return 130
    except Exception as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False, indent=2))
        return 1


if __name__ == "__main__":
    sys.exit(main())
