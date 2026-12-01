#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""后台启动「视频下载工具」的 Flask 服务。

刻意不走 app.main()：main() 会自动弹浏览器、还会打印横幅。
这里只 import app，然后用同一个 app 实例监听回环地址。

工具目录不写死：由同目录的 paths.py 定位（环境变量 VD_TOOL_DIR 可覆盖）。
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paths  # noqa: E402

TOOL_DIR = paths.tool_dir(required=True)


def main():
    sys.path.insert(0, TOOL_DIR)
    os.chdir(TOOL_DIR)
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 18080

    import app  # noqa: E402

    app.app.run(host="127.0.0.1", port=port, debug=False, threaded=True,
                use_reloader=False)


if __name__ == "__main__":
    main()
