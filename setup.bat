@echo off
chcp 65001 >nul 2>&1
title 课程分析器 - 一键部署
cd /d "%~dp0"

echo.
echo  ============================================
echo    课程分析器 - 一键部署脚本
echo  ============================================
echo.

:: ========== 检查 Python ==========
echo [1/5] 检查 Python...
python --version >nul 2>&1
if %errorlevel% neq 0 (
    echo [!] 未检测到 Python，正在自动安装...
    
    :: 下载 Python 3.10.11
    echo [i] 正在下载 Python 3.10.11...
    curl -L -o python-installer.exe "https://www.python.org/ftp/python/3.10.11/python-3.10.11-amd64.exe"
    if not exist python-installer.exe (
        echo [X] 下载失败！请手动安装 Python 3.10+：https://www.python.org/downloads/
        pause
        exit /b 1
    )
    
    echo [i] 正在静默安装 Python（需1-2分钟）...
    python-installer.exe /quiet InstallAllUsers=1 PrependPath=1 Include_test=0
    del python-installer.exe
    
    :: 刷新 PATH
    set "PATH=%PATH%;C:\Program Files\Python310;C:\Program Files\Python310\Scripts"
    
    python --version >nul 2>&1
    if %errorlevel% neq 0 (
        echo [X] Python 安装失败，请手动安装后重新运行此脚本
        pause
        exit /b 1
    )
)
for /f "tokens=*" %%i in ('python --version 2^>^&1') do echo [√] %%i

:: ========== 检查 ffmpeg ==========
echo.
echo [2/5] 检查 ffmpeg...
ffmpeg -version >nul 2>&1
if %errorlevel% neq 0 (
    echo [!] 未检测到 ffmpeg，正在自动安装...
    
    :: 下载 ffmpeg
    echo [i] 正在下载 ffmpeg...
    curl -L -o ffmpeg.zip "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
    if not exist ffmpeg.zip (
        echo [X] ffmpeg 下载失败！请手动安装：https://www.gyan.dev/ffmpeg/builds/
        echo [i] 下载后解压，将 bin 目录加入 PATH 即可
        pause
        exit /b 1
    )
    
    echo [i] 正在解压 ffmpeg...
    mkdir C:\ffmpeg >nul 2>&1
    tar -xf ffmpeg.zip -C C:\ffmpeg
    del ffmpeg.zip
    
    :: 找到 bin 目录并加入 PATH
    for /d %%d in (C:\ffmpeg\ffmpeg-*-essentials_build) do set "FFMPEG_BIN=%%d\bin"
    if not defined FFMPEG_BIN (
        echo [X] 解压失败，请手动安装 ffmpeg
        pause
        exit /b 1
    )
    
    setx PATH "%PATH%;%FFMPEG_BIN%" >nul 2>&1
    set "PATH=%PATH%;%FFMPEG_BIN%"
    echo [√] ffmpeg 已安装
) else (
    for /f "tokens=*" %%i in ('ffmpeg -version 2^>^&1 ^| findstr "ffmpeg version"') do echo [√] %%i
)

:: ========== 安装依赖 ==========
echo.
echo [3/5] 安装 Python 依赖...
pip install -r requirements.txt --quiet
if %errorlevel% neq 0 (
    echo [X] 依赖安装失败！
    pause
    exit /b 1
)
echo [√] 依赖安装完成

:: ========== 配置 ==========
echo.
echo [4/5] 检查配置...

if not exist .env (
    if exist .env.example (
        copy .env.example .env >nul
        echo [i] 已创建 .env 配置文件
        echo.
        echo  ============================================
        echo    请编辑 .env 文件，填入你的 API Key：
        echo    文件位置：%~dp0.env
        echo  ============================================
        echo.
        echo  需要填写的配置：
        echo    ASR_MIMO_KEYS  = MiMo ASR密钥
        echo    LLM_API_KEY    = MiMo LLM密钥（通常与ASR相同）
        echo  ============================================
        echo.
        
        :: 直接打开编辑
        notepad .env
        echo.
        echo [i] 填写完成后保存关闭记事本，按任意键继续...
        pause >nul
    )
) else (
    echo [√] .env 已存在
)

:: 确保 config.json 存在
if not exist config.json (
    echo [i] 创建默认 config.json...
    (
    echo {
    echo   "asr": {
    echo     "provider": "mimo",
    echo     "providers": {
    echo       "mimo": {
    echo         "api_url": "https://token-plan-cn.xiaomimimo.com/v1",
    echo         "api_keys": [],
    echo         "model": "mimo-v2.5-asr",
    echo         "chunk_duration": 120
    echo       }
    echo     }
    echo   },
    echo   "llm": {
    echo     "provider": "openai_compatible",
    echo     "api_url": "https://token-plan-cn.xiaomimimo.com/v1",
    echo     "api_key": "",
    echo     "model": "mimo-v2.5-pro",
    echo     "chunk_target_chars": 2200
    echo   },
    echo   "output_dir": "./output",
    echo   "language": "zh",
    echo   "chunk_target_chars": 2200,
    echo   "max_concurrent": 3
    echo }
    ) > config.json
    echo [√] config.json 已创建
) else (
    echo [√] config.json 已存在
)

:: ========== 启动 ==========
echo.
echo [5/5] 启动服务...
echo.
echo  ============================================
echo    课程分析器启动中...
echo    访问地址: http://localhost:5001
echo  ============================================
echo.

set PYTHONIOENCODING=utf-8
set HOST=0.0.0.0
set PORT=5001

:: 后台打开浏览器
start "" cmd /c "timeout /t 3 /nobreak >nul && start "" http://localhost:5001"

:: 启动服务
python app.py

pause
