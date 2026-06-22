# 淘宝课程分析器

把 B站、YouTube、抖音或白名单本地视频转成课程转写、结构化笔记和知识点。

## ⚡ 一键部署（推荐）

Windows 双击 `setup.bat`，自动完成：
- ✅ 检测/安装 Python 3.10
- ✅ 检测/安装 ffmpeg
- ✅ 安装依赖
- ⚙️ 引导填写 API Key
- 🚀 启动服务

```
git clone https://github.com/qq1943186180/taobao-course-analyzer.git
cd taobao-course-analyzer
setup.bat
```

## 手动启动

1. 安装 Python 依赖：
   ```powershell
   pip install -r requirements.txt
   ```
2. 安装并确保命令行可用：`ffmpeg`、`ffprobe`。
3. 复制 `.env.example` 为 `.env`，填入 `ASR_*` 和 `LLM_*` 密钥。
4. 启动：
   ```powershell
   python app.py
   ```
5. 打开 `http://127.0.0.1:5001/dashboard`。

## 配置

环境变量优先于 `config.json`。建议真实密钥只放在 `.env` 或系统环境变量里，不要写入仓库。

- `HOST` 默认 `127.0.0.1`（云服务器设为 `0.0.0.0`）
- `PORT` 默认 `5001`
- `OUTPUT_DIR` 默认使用 `config.json` 或本目录 `output`
- `MAX_CONCURRENT` 默认 `3`
- `ALLOW_LOCAL_FILES` 默认 `0`
- `LOCAL_VIDEO_DIRS` 本地视频白名单目录，多个目录用逗号分隔
- `ASR_SILICONFLOW_KEYS`、`ASR_MIMO_KEYS` 多个 key 用逗号分隔
- `LLM_API_URL`、`LLM_API_KEY`、`LLM_MODEL`

## 入口

- Web 服务：`python app.py`
- 单个视频 CLI：`python main.py <视频URL或本地路径>`
- 维护检查：`python maintenance.py cleanup --dry-run`
- 执行维护清理：`python maintenance.py cleanup --apply`

## 安全默认值

服务默认只监听 `127.0.0.1`。如果要开放到局域网或云服务器，设置 `HOST=0.0.0.0`。

本地文件输入默认关闭。需要分析本机视频时，设置：

```powershell
$env:ALLOW_LOCAL_FILES="1"
$env:LOCAL_VIDEO_DIRS="D:/Videos,F:/Courses"
```

## 验证

```powershell
python -m py_compile app.py task_queue.py transcriber.py summarizer.py downloader.py progress.py main.py maintenance.py settings.py
python -m pytest
```
