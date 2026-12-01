@echo off
cd /d "%~dp0"
title Video Extractor - Local Server

echo.
echo   ==========================================
echo      Video Extractor  -  Starting
echo   ==========================================
echo.

set "PYEXE="

rem ---- 1) known working interpreter on this machine ----
if exist "C:\Users\Administrator\AppData\Local\Python\pythoncore-3.14-64\python.exe" (
    set "PYEXE=C:\Users\Administrator\AppData\Local\Python\pythoncore-3.14-64\python.exe"
    goto run
)

rem ---- 2) look for a python that already has Flask ----
py -3.14 -c "import flask" >nul 2>nul
if %errorlevel%==0 (
    set "PYEXE=py -3.14"
    goto run
)
py -3 -c "import flask" >nul 2>nul
if %errorlevel%==0 (
    set "PYEXE=py -3"
    goto run
)

rem ---- 3) fall back to global python ----
python -c "import flask" >nul 2>nul
if %errorlevel%==0 (
    set "PYEXE=python"
    goto run
)

echo   Flask not found, installing dependencies (one time only)...
python -m pip install flask requests -i https://pypi.tuna.tsinghua.edu.cn/simple
if errorlevel 1 (
    echo.
    echo   [ERROR] Failed to install dependencies. Check your network.
    pause
    exit /b 1
)
set "PYEXE=python"

:run
echo   Starting, browser will open automatically...
echo.
%PYEXE% app.py

echo.
echo   Server stopped. Press any key to close this window.
pause >nul
