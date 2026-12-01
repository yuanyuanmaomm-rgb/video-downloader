# 第三方开源组件声明

本项目在实现中复用、依赖了以下开源项目，特此声明。原始声明见 `tool/NOTICE.md`。

---

## 1. Jackjnz/videodowload（Jack叔叔视频下载器）— MIT

- 项目：https://github.com/Jackjnz/videodowload
- 许可：MIT
- 复用的文件（未修改逻辑）：`tool/url_converter.py`、`tool/douyin_helper.py`、
  `tool/xiaohongshu_helper.py`、`tool/base_helper.py`；
  另参考其「按成功率依次尝试 chrome / edge / firefox / 无 cookie」的策略思路。

MIT 许可要求保留原始版权与许可声明，以下为许可全文：

```
MIT License

Copyright (c) Jackjnz

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

---

## 2. yt-dlp — Unlicense（公共领域）

- 项目：https://github.com/yt-dlp/yt-dlp
- 用途：视频解析与下载引擎，通过子进程调用命令行（`-J` 取元信息、`-f` 下载并合轨）。
- **本项目不打包 yt-dlp**，需用户自行安装。

## 3. FFmpeg — LGPL / GPL（视编译选项）

- 项目：https://ffmpeg.org
- 用途：DASH 音视频合轨、格式转换。
- **本项目不打包 FFmpeg**，需用户自行安装。

## 4. Flask / Requests / Playwright

- Flask（BSD-3-Clause）https://flask.palletsprojects.com
- Requests（Apache-2.0）https://requests.readthedocs.io
- Playwright（Apache-2.0）https://playwright.dev
