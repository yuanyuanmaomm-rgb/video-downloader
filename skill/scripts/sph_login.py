"""登录腾讯元宝并把凭证存到 .state/sph_cookie.json（视频号解析用）。

用法：python scripts/sph_login.py
会弹出一个专用浏览器窗口打开元宝；多数情况下检测到微信 PC 端登录态会自动完成，
必要时用手机微信扫页面上的二维码。
"""
from __future__ import annotations

import asyncio
import json
import os
import time

from playwright.async_api import async_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(os.path.dirname(HERE), ".state")
PROFILE = os.path.join(STATE, "yb_profile")
OUT = os.path.join(STATE, "sph_cookie.json")


async def main() -> None:
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            user_data_dir=PROFILE, channel="msedge", headless=False,
            viewport={"width": 1100, "height": 820},
            args=["--no-first-run", "--no-default-browser-check",
                  "--window-position=120,80"])
        pg = ctx.pages[0] if ctx.pages else await ctx.new_page()
        await pg.goto("https://yuanbao.tencent.com/", wait_until="domcontentloaded",
                      timeout=60000)
        print("窗口已打开，等待登录态…（如需，请用微信扫码）", flush=True)

        got: dict[str, str] = {}
        deadline = time.time() + 240
        while time.time() < deadline:
            for c in await ctx.cookies():
                if "tencent" in c.get("domain", "") and c["name"] in (
                        "hy_user", "hy_token", "hy_source"):
                    got[c["name"]] = c["value"]
            if len(got.get("hy_token", "")) > 100:
                break
            await pg.wait_for_timeout(3000)

        if len(got.get("hy_token", "")) > 100:
            json.dump(got, open(OUT, "w", encoding="utf-8"))
            print(f"登录成功，凭证已保存到 {OUT}（hy_token {len(got['hy_token'])} 字符）",
                  flush=True)
        else:
            print("超时未检测到登录态，请重试", flush=True)
        await ctx.close()


if __name__ == "__main__":
    asyncio.run(main())
