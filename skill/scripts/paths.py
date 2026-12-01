#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""定位「视频下载工具」本体目录，让技能可以换机器/换路径直接用。

查找顺序（命中即返回）：
  1. 环境变量 VD_TOOL_DIR（最高优先级，手动指定）
  2. 本技能目录的兄弟目录 ../tool           —— 分发包布局
  3. 本技能目录的兄弟目录 ../视频下载工具     —— 平铺布局
  4. H:\\视频下载工具                       —— 原始开发机布局
  5. 用户目录下的 视频下载工具                —— 兜底
判定标准：目录里同时存在 app.py 与 templates/。
"""

import os

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(HERE)


def _valid(d):
    return bool(d) and os.path.isfile(os.path.join(d, "app.py"))


def candidates():
    env = os.environ.get("VD_TOOL_DIR", "").strip().strip('"')
    yield env
    yield os.path.join(os.path.dirname(SKILL_DIR), "tool")
    yield os.path.join(os.path.dirname(SKILL_DIR), "视频下载工具")
    yield r"H:\视频下载工具"
    yield os.path.join(os.path.expanduser("~"), "视频下载工具")


def tool_dir(required=True):
    for d in candidates():
        if _valid(d):
            return os.path.abspath(d)
    if not required:
        return ""
    tried = "\n".join(f"  - {c}" for c in candidates() if c)
    raise RuntimeError(
        "找不到「视频下载工具」本体目录（需要包含 app.py）。\n"
        "已尝试：\n" + tried +
        "\n请设置环境变量 VD_TOOL_DIR 指向工具目录后重试。")
