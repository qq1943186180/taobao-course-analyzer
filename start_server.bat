@echo off
chcp 65001 >nul 2>&1
title 淘宝课程分析器
cd /d "%~dp0"

echo ========================================
echo    淘宝课程分析器 - 正在启动...
echo ========================================
echo.

:: 默认只监听本机
if not defined HOST set HOST=127.0.0.1
if not defined PORT set PORT=5001

:: 检查端口是否已被占用（已在运行则直接打开浏览器）
netstat -ano | findstr ":%PORT%.*LISTENING" >nul 2>&1
if %errorlevel%==0 (
    echo [i] 服务已在运行，直接打开浏览器。
    start "" "http://127.0.0.1:%PORT%/dashboard"
    echo.
    echo 按任意键关闭此窗口...
    pause >nul
    exit /b
)

:: 设置编码环境变量，防止 emoji 等字符报错
set PYTHONIOENCODING=utf-8

:: 启动浏览器（延迟 2 秒等服务就绪）
start "" cmd /c "timeout /t 2 /nobreak >nul && start "" http://127.0.0.1:%PORT%/dashboard"

:: 启动 Flask 服务（阻塞当前窗口）
echo [i] 正在启动 Web 服务: http://%HOST%:%PORT%
echo [i] 如需配置 API key，请复制 .env.example 为 .env 后填写。
echo [i] 关闭此窗口即可停止服务。
echo.
python app.py

pause
