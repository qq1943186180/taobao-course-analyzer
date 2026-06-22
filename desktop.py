#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""桌面应用启动器。

打包成单文件 exe 后的入口：
  1. 把可写数据（config.json / .env / tasks.db / 输出）放到用户数据目录，
     而不是只读、每次启动都会清空的 PyInstaller 解压临时目录。
  2. 把随程序打包的 ffmpeg / ffprobe / yt-dlp 注入 PATH，别的电脑无需另装。
  3. 后台线程跑 Flask，主线程用 pywebview 开原生窗口；窗口后端不可用时回退系统浏览器。
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

# 流处理：解决两类打包后才出现的崩溃，否则会打挂后台 worker 线程。
#   1. 有控制台(GBK)：emoji print 触发 UnicodeEncodeError → 切 UTF-8。
#   2. windowed(console=False)：sys.stdout/stderr 为 None，print 触发
#      AttributeError → 先用空设备兜底，待数据目录就绪后重定向到 app.log。
class _NullWriter:
    def write(self, *_a, **_k):
        return 0

    def flush(self):
        pass


if sys.stdout is None:
    sys.stdout = _NullWriter()
if sys.stderr is None:
    sys.stderr = _NullWriter()

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def _redirect_logs(log_path: Path) -> None:
    """打包(windowed)态把 stdout/stderr 落到日志文件，便于在用户机器上排查。
    开发态(非 frozen)保持控制台输出不变。"""
    if not getattr(sys, "frozen", False):
        return
    try:
        # 控制日志体积：超过 2MB 就清空重写
        if log_path.exists() and log_path.stat().st_size > 2 * 1024 * 1024:
            log_path.unlink()
        fh = open(log_path, "a", encoding="utf-8", errors="replace", buffering=1)
        sys.stdout = fh
        sys.stderr = fh
    except Exception:
        pass


# ── 路径解析 ──────────────────────────────────────────────

def _is_frozen() -> bool:
    return getattr(sys, "frozen", False)


def resource_path(rel: str) -> Path:
    """打包资源（HTML、bin/）的只读路径。"""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return Path(base) / rel
    return Path(__file__).resolve().parent / rel


def _default_data_root() -> Path:
    override = os.environ.get("COURSE_ANALYZER_DATA_DIR") or os.environ.get("COURSE_DATA_DIR")
    if override:
        return Path(override).expanduser()
    if not _is_frozen():
        return Path(__file__).resolve().parent / "data"

    local = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
    if local:
        return Path(local) / "TaobaoCourseAnalyzer"
    return Path.home() / ".taobao-course-analyzer"


def _legacy_sidecar_data_dir() -> Path | None:
    if not _is_frozen():
        return None
    legacy = Path(sys.executable).resolve().parent / "data"
    return legacy if legacy.exists() else None


def _copy_if_missing(src: Path, dst: Path) -> None:
    if not src.exists() or dst.exists():
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src.is_dir():
        shutil.copytree(src, dst)
    else:
        shutil.copy2(src, dst)


def _migrate_legacy_sidecar_data(target: Path) -> None:
    legacy = _legacy_sidecar_data_dir()
    if not legacy:
        return
    try:
        if legacy.resolve() == target.resolve():
            return
    except OSError:
        return

    for name in (".env", "config.json", "tasks.db", "tasks.db-wal", "tasks.db-shm"):
        _copy_if_missing(legacy / name, target / name)
    _copy_if_missing(legacy / "output", target / "output")


def data_dir() -> Path:
    """Persistent writable data directory.

    Frozen builds keep data outside dist/ so rebuilding or replacing the app
    cannot delete the user's database and .env. Existing sidecar dist/data is
    copied on first launch for backward compatibility.
    """
    d = _default_data_root()
    d.mkdir(parents=True, exist_ok=True)
    _migrate_legacy_sidecar_data(d)
    return d


# ── 默认配置（首次运行写入；不含任何 key，输出目录交给 OUTPUT_DIR 环境变量）──

DEFAULT_CONFIG = {
    "asr": {
        "provider": "dual",
        "providers": {
            "siliconflow": {
                "api_url": "https://api.siliconflow.cn/v1",
                "api_keys": [],
                "model": "FunAudioLLM/SenseVoiceSmall",
                "chunk_duration": 1800,
            },
            "mimo": {
                "api_url": "https://token-plan-cn.xiaomimimo.com/v1",
                "api_keys": [],
                "model": "mimo-v2.5-asr",
                "chunk_duration": 120,
            },
        },
    },
    "llm": {
        "provider": "openai_compatible",
        "api_url": "https://token-plan-cn.xiaomimimo.com/v1",
        "api_key": "",
        "model": "mimo-v2.5-pro",
        "chunk_target_chars": 2200,
    },
    "language": "zh",
    "max_concurrent": 2,
}


def _preload_env(env_path: Path) -> None:
    """在 import settings 之前，先把用户保存的 .env 读进环境变量，
    保证用户填过的 OUTPUT_DIR / key 优先于下面的默认值。"""
    if not env_path.exists():
        return
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _setup_environment() -> Path:
    """落地数据目录、PATH、环境变量。返回 data 目录。"""
    data = data_dir()

    # windowed 模式无控制台 → 把输出落到日志文件，避免 print 崩溃且可排查
    _redirect_logs(data / "app.log")

    # 1. 把 ffmpeg / ffprobe / yt-dlp 所在目录加入 PATH。
    #    优先级：exe 同级 bin/（随发行版分发）> 打包内 bin/（若有）> 系统 PATH。
    path_prefixes = []
    if _is_frozen():
        side_bin = Path(sys.executable).resolve().parent / "bin"
        if side_bin.exists():
            path_prefixes.append(str(side_bin))
    bundled_bin = resource_path("bin")
    if bundled_bin.exists():
        path_prefixes.append(str(bundled_bin))
    if path_prefixes:
        os.environ["PATH"] = os.pathsep.join(path_prefixes) + os.pathsep + os.environ.get("PATH", "")

    # 2. 数据目录定位（settings.py 读取 COURSE_DATA_DIR）
    os.environ["COURSE_DATA_DIR"] = str(data)

    # 3. 先加载用户 .env，再补默认值（setdefault 不会覆盖已有项）
    _preload_env(data / ".env")
    os.environ.setdefault("COURSE_ANALYZER_DB", str(data / "tasks.db"))
    os.environ.setdefault("OUTPUT_DIR", str(data / "output"))
    os.environ.setdefault("HOST", "127.0.0.1")

    # 4. 首次运行写入默认 config.json
    cfg_path = data / "config.json"
    if not cfg_path.exists():
        cfg_path.write_text(
            json.dumps(DEFAULT_CONFIG, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    return data


def _suppress_child_consoles() -> None:
    """Windows + windowed 模式下，子进程(yt-dlp/ffmpeg/ffprobe)默认会各弹一个
    控制台黑框。全局给 subprocess.Popen 注入 CREATE_NO_WINDOW，一次覆盖所有调用。"""
    if sys.platform != "win32":
        return
    import subprocess
    flag = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    _orig_init = subprocess.Popen.__init__

    def _init(self, *args, **kwargs):
        kwargs["creationflags"] = kwargs.get("creationflags", 0) | flag
        _orig_init(self, *args, **kwargs)

    subprocess.Popen.__init__ = _init


def _pick_port(preferred: int) -> int:
    """优先用配置端口，被占用则让系统分配一个空闲端口。"""
    for candidate in (preferred,):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("127.0.0.1", candidate))
                return candidate
            except OSError:
                pass
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_until_up(host: str, port: int, timeout: float = 25.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.5)
            if s.connect_ex((host, port)) == 0:
                return True
        time.sleep(0.2)
    return False


def main() -> None:
    _suppress_child_consoles()  # 隐藏 yt-dlp/ffmpeg 子进程黑框
    _setup_environment()

    host = "127.0.0.1"
    preferred = int(os.environ.get("PORT", "5001") or "5001")
    port = _pick_port(preferred)
    os.environ["PORT"] = str(port)  # 让 settings.port()/CORS 与实际端口一致

    # 必须在环境变量就绪后再导入，settings 在导入时即解析数据目录
    import app as webapp
    import task_queue

    # 恢复中断任务 + 启动 worker
    task_queue.recover_tasks()
    task_queue.start_worker(webapp.run_task)

    # 启动自动学习大脑（已禁用）
    # try:
    #     from auto_learner import start_auto_learner
    #     start_auto_learner()
    #     print("🧠 自动学习已启动")
    # except Exception as exc:
    #     print(f"⚠️ 自动学习启动失败: {exc}")
    print("🧠 自动学习已关闭（手动模式）")

    def _serve() -> None:
        webapp.app.run(host=host, port=port, threaded=True, use_reloader=False)

    threading.Thread(target=_serve, daemon=True, name="flask").start()

    url = f"http://{host}:{port}/"
    if not _wait_until_up(host, port):
        print(f"⚠️ 服务未能在预期时间内就绪，仍尝试打开: {url}")

    title = "淘宝课程分析器"
    try:
        import webview  # pywebview
        webview.create_window(title, url, width=1280, height=860, min_size=(960, 640))
        webview.start()  # 阻塞在主线程，窗口关闭后返回
    except Exception as exc:  # WebView2 缺失 / 后端不可用 → 回退系统浏览器
        print(f"⚠️ 原生窗口不可用（{exc}），改用系统浏览器打开: {url}")
        webbrowser.open(url)
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
