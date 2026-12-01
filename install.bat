@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ============================================
echo   视频下载工具 - 依赖安装
echo ============================================
echo.

where python >nul 2>nul
if errorlevel 1 (
    echo [错误] 没找到 python 命令。
    echo 请先安装 Python 3.9+ 并在安装时勾选 "Add python.exe to PATH"。
    echo 下载地址：https://www.python.org/downloads/windows/
    pause
    exit /b 1
)

echo [1/2] 安装 Python 依赖...
python -m pip install -U pip
python -m pip install -r requirements.txt
if errorlevel 1 (
    echo [错误] 依赖安装失败，请检查网络或用国内镜像：
    echo   python -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
    pause
    exit /b 1
)

echo.
echo [2/2] 检查外部引擎...
where yt-dlp >nul 2>nul
if errorlevel 1 (
    echo   [缺失] yt-dlp 不在 PATH 里
    echo          下载：https://github.com/yt-dlp/yt-dlp/releases/latest
    echo          取 yt-dlp.exe 放到任意目录，再把该目录加进系统 PATH
) else (
    for /f "delims=" %%v in ('yt-dlp --version') do echo   [OK] yt-dlp %%v
)

where ffmpeg >nul 2>nul
if errorlevel 1 (
    echo   [缺失] ffmpeg 不在 PATH 里
    echo          下载：https://www.gyan.dev/ffmpeg/builds/  ^(essentials 版即可^)
    echo          解压后把 bin 目录加进系统 PATH
) else (
    echo   [OK] ffmpeg 已就绪
)

echo.
echo 安装结束。装完 yt-dlp / ffmpeg 后需要【重开一个命令行窗口】才生效。
echo 启动网页界面：双击 tool\启动.bat
pause
