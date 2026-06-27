#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""视频下载模块：支持本地文件、B站、YouTube、抖音。"""

import os
import re
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlparse

import settings

# 把项目 bin/ 目录和 Python Scripts 加到 PATH
_bin_dir = str(Path(__file__).parent / "bin")
_py_scripts = str(Path.home() / "AppData/Local/Programs/Python/Python311/Scripts")
for _d in [_bin_dir, _py_scripts]:
    if _d not in os.environ.get("PATH", ""):
        os.environ["PATH"] = _d + os.pathsep + os.environ.get("PATH", "")
def is_local_file(path: str) -> bool:
    """判断是否为本地文件路径。"""
    p = Path(path)
    return p.exists() and p.is_file()


def extract_bvid(url: str) -> str | None:
    """从URL中提取BV号。"""
    match = re.search(r"(BV[0-9A-Za-z]+)", url, re.IGNORECASE)
    return match.group(1) if match else None


def extract_youtube_id(url: str) -> str | None:
    """从URL中提取YouTube视频ID。"""
    try:
        parsed = urlparse(url)
        host = parsed.netloc.lower()
        path = parsed.path or ""
        if "youtu.be" in host:
            return path.strip("/").split("/")[0] or None
        if "youtube.com" in host:
            from urllib.parse import parse_qs
            if path == "/watch":
                return parse_qs(parsed.query).get("v", [None])[0]
            if path.startswith("/shorts/"):
                return path.split("/")[2] if len(path.split("/")) > 2 else None
    except Exception:
        pass
    return None


def extract_douyin_id(url: str) -> str | None:
    """从抖音URL中提取视频ID。"""
    try:
        parsed = urlparse(url)
        host = parsed.netloc.lower()
        path = parsed.path or ""
        # 抖音域名列表
        douyin_hosts = ["douyin.com", "www.douyin.com", "v.douyin.com", 
                        "iesdouyin.com", "www.iesdouyin.com"]
        if any(h in host for h in douyin_hosts):
            # /video/7xxxxxx 格式
            m = re.search(r'/video/(\d+)', path)
            if m:
                return m.group(1)
            # /note/7xxxxxx 格式（图文笔记）
            m = re.search(r'/note/(\d+)', path)
            if m:
                return f"note_{m.group(1)}"
            # 短链接 /ixxxxxxx/ 格式 — 用路径最后一段
            parts = [p for p in path.strip("/").split("/") if p]
            if parts:
                return parts[-1]
    except Exception:
        pass
    return None


def detect_source(url: str) -> str:
    """检测视频来源平台。"""
    if is_local_file(url):
        return "local"
    if extract_bvid(url):
        return "bilibili"
    if extract_youtube_id(url):
        return "youtube"
    if extract_douyin_id(url):
        return "douyin"
    return "unknown"


def download_video(source: str, output_dir: str = "output") -> dict:
    """
    下载视频并提取音频。
    返回 {"video_path", "audio_path", "title", "duration", "source"}
    """
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)

    platform = detect_source(source)

    if platform == "local":
        _validate_local_file(source)
        return _handle_local(source, output_path)
    elif platform in ("bilibili", "youtube", "douyin"):
        return _handle_online(source, platform, output_path)
    else:
        raise ValueError(f"不支持的视频来源: {source}")


def _validate_local_file(source: str):
    if not settings.allow_local_files():
        raise ValueError("本地视频路径默认关闭。需要设置 ALLOW_LOCAL_FILES=1 并配置 LOCAL_VIDEO_DIRS。")
    path = Path(source).expanduser().resolve()
    roots = settings.local_video_dirs()
    if not roots:
        raise ValueError("请先配置 LOCAL_VIDEO_DIRS 白名单目录")
    for root in roots:
        try:
            path.relative_to(root)
            return
        except ValueError:
            continue
    raise ValueError("本地视频文件不在 LOCAL_VIDEO_DIRS 白名单目录内")


def _handle_local(source: str, output_path: Path) -> dict:
    """处理本地视频文件。"""
    src = Path(source)
    # 复制到output目录（软链接或直接引用）
    video_path = src
    # 提取音频
    audio_path = output_path / f"{src.stem}.wav"
    if not audio_path.exists():
        _extract_audio(str(video_path), str(audio_path))
    # 获取时长
    duration = _get_duration(str(video_path))
    return {
        "video_path": str(video_path),
        "audio_path": str(audio_path),
        "title": src.stem,
        "duration": duration,
        "source": "local",
    }


def _handle_online(url: str, platform: str, output_path: Path) -> dict:
    """处理在线视频（B站/YouTube），带实时进度上报。"""
    from progress import update_progress
    
    bvid = extract_bvid(url)
    vid_id = bvid or extract_youtube_id(url) or "video"
    task_id = vid_id  # 用视频ID作为任务ID

    video_path = output_path / f"{vid_id}.mp4"
    audio_path = output_path / f"{vid_id}.wav"
    info_path = output_path / f"{vid_id}.info.json"

    # 用yt-dlp下载（带进度解析）
    if not video_path.exists():
        print(f"⬇️  正在下载视频: {url}")
        update_progress(task_id, "downloading", 5, "正在连接视频源...")
        # 查找 yt-dlp 完整路径
        yt_dlp_cmd = "yt-dlp"
        import shutil
        yt_dlp_path = shutil.which("yt-dlp")
        if yt_dlp_path:
            yt_dlp_cmd = yt_dlp_path
        
        cmd = [
            yt_dlp_cmd,
            "--no-warnings",
            "--retries", "3",
            "--socket-timeout", "30",
            "--newline",  # 每行输出一个进度
            "-f", "bestvideo[height<=720]+bestaudio/best[height<=720]/best",
            "--merge-output-format", "mp4",
            "-o", str(video_path),
            "--write-info-json",
        ]
        # B站需要特殊header
        if platform == "bilibili":
            cmd.extend([
                "--add-header", "Referer:https://www.bilibili.com/",
                "--add-header", "User-Agent:Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            ])
            cookies_file = Path(__file__).parent / "cookies.txt"
            if cookies_file.exists() and cookies_file.stat().st_size > 100:
                cmd.extend(["--cookies", str(cookies_file)])
                print("   🔑 使用cookies.txt登录态")
            else:
                for browser in ["edge", "chrome"]:
                    cmd.extend(["--cookies-from-browser", browser])
                    break
        # 抖音需要特殊header
        if platform == "douyin":
            cmd.extend([
                "--add-header", "Referer:https://www.douyin.com/",
                "--add-header", "User-Agent:Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            ])
            # 不用--cookies-from-browser（浏览器运行时会锁DB导致失败）
            # 公开视频无需登录即可下载
        cmd.append(url)
        
        # 实时解析yt-dlp输出获取下载进度
        import re as _re
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
        last_pct = 5
        for line in proc.stdout:
            line = line.strip()
            # yt-dlp输出格式: [download]  45.2% of ~50.00MiB ...
            pct_match = _re.search(r'\[download\]\s+(\d+\.?\d*)%', line)
            if pct_match:
                pct = float(pct_match.group(1))
                # 映射到 5%~25% 范围
                mapped = int(5 + pct * 0.20)
                if mapped > last_pct:
                    last_pct = mapped
                    update_progress(task_id, "downloading", mapped, f"下载中 {pct:.1f}%")
            # 合并阶段
            if "Merging" in line or "合并" in line:
                update_progress(task_id, "downloading", 24, "正在合并视频...")
        proc.wait()
        if proc.returncode != 0:
            # yt-dlp失败时，B站尝试直接API下载
            if platform == "bilibili":
                print("⚠️ yt-dlp失败，尝试B站API直接下载...")
                try:
                    _download_bilibili_api(bvid, video_path, info_path, task_id, update_progress)
                except Exception as e:
                    from progress import mark_failed
                    mark_failed(task_id, f"B站API下载失败: {e}")
                    raise RuntimeError(f"yt-dlp和B站API均失败: {e}")
            else:
                from progress import mark_failed
                mark_failed(task_id, "yt-dlp下载失败")
                raise RuntimeError(f"yt-dlp下载失败 (code={proc.returncode})")
        update_progress(task_id, "downloading", 25, "下载完成")
    else:
        print(f"✅ 视频已存在: {video_path}")
        update_progress(task_id, "downloading", 25, "视频已存在，跳过下载")

    # 提取音频
    if not audio_path.exists():
        print("🎵 正在提取音频...")
        update_progress(task_id, "extracting_audio", 26, "正在提取音频...")
        _extract_audio(str(video_path), str(audio_path))
        update_progress(task_id, "extracting_audio", 30, "音频提取完成")

    # 读取视频信息
    title = vid_id
    duration = _get_duration(str(video_path))
    if info_path.exists():
        import json
        try:
            info = json.loads(info_path.read_text(encoding="utf-8"))
            title = info.get("title", vid_id)
            duration = info.get("duration") or duration
        except Exception:
            pass

    return {
        "video_path": str(video_path),
        "audio_path": str(audio_path),
        "title": title,
        "duration": duration,
        "source": platform,
    }


def _download_bilibili_api(bvid: str, video_path: Path, info_path: Path, task_id, update_progress):
    """直接用B站API下载视频（绕过yt-dlp的412问题）。"""
    import json, hashlib, time, functools
    import urllib.request, urllib.parse

    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
        'Referer': 'https://www.bilibili.com/',
        'Origin': 'https://www.bilibili.com',
    }

    # WBI签名
    _mixinKeyEncTab = [
        46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35, 27, 43, 5, 49,
        33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13, 37, 48, 7, 16, 24, 55, 40,
        61, 26, 17, 0, 1, 60, 51, 30, 4, 22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11,
        36, 20, 34, 44, 52
    ]

    def _getMixinKey(orig):
        return functools.reduce(lambda s, i: s + orig[i], _mixinKeyEncTab, '')[:32]

    def _encWbi(params, img_key, sub_key):
        mixin_key = _getMixinKey(img_key + sub_key)
        params['wts'] = round(time.time())
        params = dict(sorted(params.items()))
        params = {k: ''.join(c for c in str(v) if c not in "!*'();:@&=+/?#%") for k, v in params.items()}
        query = urllib.parse.urlencode(params)
        params['w_rid'] = hashlib.md5((query + mixin_key).encode()).hexdigest()
        return params

    def _api_get(url):
        req = urllib.request.Request(url, headers=headers)
        resp = urllib.request.urlopen(req, timeout=15)
        return json.loads(resp.read().decode('utf-8'))

    # Step 1: 获取Wbi密钥
    print("   🔑 获取Wbi签名密钥...")
    nav = _api_get('https://api.bilibili.com/x/web-interface/nav')
    wbi = nav['data']['wbi_img']
    img_key = wbi['img_url'].rsplit('/', 1)[1].split('.')[0]
    sub_key = wbi['sub_url'].rsplit('/', 1)[1].split('.')[0]

    # Step 2: 获取视频信息
    print("   📋 获取视频信息...")
    vid = _api_get(f'https://api.bilibili.com/x/web-interface/view?bvid={bvid}')
    if vid.get('code') != 0:
        raise RuntimeError(f"获取视频信息失败: {vid.get('message')}")
    data = vid['data']
    cid = data['cid']
    title = data['title']
    duration = data['duration']

    # 保存info.json
    info_path.write_text(json.dumps({
        'id': bvid, 'bvid': bvid, 'title': title,
        'duration': duration, 'uploader': data.get('owner', {}).get('name', ''),
        'webpage_url': f'https://www.bilibili.com/video/{bvid}',
    }, ensure_ascii=False, indent=2), encoding='utf-8')

    # Step 3: 获取播放地址（DASH格式）
    print("   🎬 获取播放地址...")
    update_progress(task_id, "downloading", 10, "获取播放地址...")
    params = _encWbi({'bvid': bvid, 'cid': cid, 'fnval': 16, 'qn': 64}, img_key, sub_key)
    play_url = f"https://api.bilibili.com/x/player/wbi/playurl?{urllib.parse.urlencode(params)}"
    play = _api_get(play_url)
    if play.get('code') != 0:
        raise RuntimeError(f"获取播放地址失败: {play.get('message')}")

    dash = play['data'].get('dash', {})
    if not dash:
        raise RuntimeError("无DASH流，可能是付费视频")

    # 选最佳流
    video_streams = sorted(dash.get('video', []), key=lambda s: s.get('bandwidth', 0), reverse=True)
    audio_streams = sorted(dash.get('audio', []), key=lambda s: s.get('bandwidth', 0), reverse=True)
    if not video_streams:
        raise RuntimeError("无可用视频流")

    vid_url = video_streams[0]['baseUrl']
    aud_url = audio_streams[0]['baseUrl'] if audio_streams else None

    # Step 4: 下载视频流
    tmp_video = video_path.with_suffix('.video.m4s')
    tmp_audio = video_path.with_suffix('.audio.m4s') if aud_url else None

    def _download_stream(url, dest, label):
        print(f"   ⬇️  下载{label}...")
        req = urllib.request.Request(url, headers={
            **headers,
            'Range': 'bytes=0-',
        })
        resp = urllib.request.urlopen(req, timeout=60)
        total = int(resp.headers.get('Content-Length', 0))
        downloaded = 0
        with open(dest, 'wb') as f:
            while True:
                chunk = resp.read(1024 * 1024)  # 1MB chunks
                if not chunk:
                    break
                f.write(chunk)
                downloaded += len(chunk)
                if total > 0:
                    pct = downloaded / total * 100
                    update_progress(task_id, "downloading", int(10 + pct * 0.12), f"下载{label} {pct:.0f}%")
        print(f"   ✅ {label}下载完成 ({downloaded / 1024 / 1024:.1f}MB)")

    _download_stream(vid_url, tmp_video, "视频流")
    if aud_url and tmp_audio:
        _download_stream(aud_url, tmp_audio, "音频流")

    # Step 5: 合并
    print("   🔀 合并视频和音频...")
    update_progress(task_id, "downloading", 23, "正在合并...")
    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
    if tmp_audio and tmp_audio.exists():
        cmd = [ffmpeg, "-y", "-i", str(tmp_video), "-i", str(tmp_audio),
               "-c", "copy", "-movflags", "+faststart", str(video_path)]
    else:
        cmd = [ffmpeg, "-y", "-i", str(tmp_video),
               "-c", "copy", "-movflags", "+faststart", str(video_path)]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg合并失败: {result.stderr[:200]}")

    # 清理临时文件
    tmp_video.unlink(missing_ok=True)
    if tmp_audio:
        tmp_audio.unlink(missing_ok=True)

    print(f"   ✅ 下载完成: {title}")


def _find_ffmpeg():
    """查找或下载 ffmpeg。"""
    import shutil
    
    # 1. 先找系统 PATH 里的
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        return ffmpeg
    
    # 2. 找项目目录的 bin/
    local_ffmpeg = Path(__file__).parent / "bin" / "ffmpeg.exe"
    if local_ffmpeg.exists():
        return str(local_ffmpeg)
    
    # 3. 找常见安装位置
    common_paths = [
        Path("C:/ffmpeg/bin/ffmpeg.exe"),
        Path("C:/Program Files/ffmpeg/bin/ffmpeg.exe"),
        Path.home() / "ffmpeg/bin/ffmpeg.exe",
    ]
    for p in common_paths:
        if p.exists():
            return str(p)
    
    # 4. 都找不到，尝试下载
    print("⚠️ ffmpeg 未找到，正在自动下载...")
    _download_ffmpeg()
    if local_ffmpeg.exists():
        return str(local_ffmpeg)
    
    raise RuntimeError("ffmpeg 未安装且自动下载失败。请手动安装 ffmpeg 并加到 PATH")


def _download_ffmpeg():
    """下载 ffmpeg 到项目目录的 bin/。"""
    import zipfile
    bin_dir = Path(__file__).parent / "bin"
    bin_dir.mkdir(exist_ok=True)
    
    ffmpeg_zip = bin_dir / "ffmpeg.zip"
    
    # 下载（通过代理）
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY")
    proxies = {"http": proxy, "https": proxy} if proxy else {}
    
    url = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
    print(f"   📥 下载 ffmpeg from {url}...")
    
    try:
        import urllib.request
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        if proxy:
            proxy_handler = urllib.request.ProxyHandler(proxies)
            opener = urllib.request.build_opener(proxy_handler)
            urllib.request.install_opener(opener)
        
        with urllib.request.urlopen(req, timeout=60) as response:
            ffmpeg_zip.write_bytes(response.read())
        
        # 解压
        print("   📦 解压 ffmpeg...")
        with zipfile.ZipFile(ffmpeg_zip, 'r') as zip_ref:
            # 找到 ffmpeg.exe
            for name in zip_ref.namelist():
                if name.endswith("ffmpeg.exe"):
                    zip_ref.extract(name, bin_dir)
                    # 移动到 bin/ 根目录
                    extracted = bin_dir / name
                    target = bin_dir / "ffmpeg.exe"
                    if extracted.exists() and not target.exists():
                        shutil.move(str(extracted), str(target))
                    break
        
        ffmpeg_zip.unlink()
        print("   ✅ ffmpeg 下载并安装完成")
        
    except Exception as e:
        raise RuntimeError(f"自动下载 ffmpeg 失败: {e}\n请手动安装: https://www.gyan.dev/ffmpeg/builds/")


def _extract_audio(video_path: str, audio_path: str):
    """用ffmpeg提取音频为WAV格式。"""
    ffmpeg = _find_ffmpeg()
    cmd = [
        ffmpeg, "-y", "-i", video_path,
        "-vn",  # 不要视频
        "-acodec", "pcm_s16le",  # 16bit PCM
        "-ar", "16000",  # 16kHz采样率
        "-ac", "1",  # 单声道
        audio_path,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg提取音频失败: {result.stderr[:300]}")


def _get_duration(video_path: str) -> float:
    """获取视频时长（秒）。"""
    ffprobe = shutil.which("ffprobe") or "ffprobe"
    cmd = [
        ffprobe, "-v", "quiet",
        "-show_entries", "format=duration",
        "-of", "csv=p=0",
        video_path,
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        return float(result.stdout.strip())
    except Exception:
        return 0.0


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 2:
        print("用法: python downloader.py <视频URL或本地路径>")
        print("支持: B站(bilibili.com)、YouTube(youtube.com)、抖音(douyin.com)、本地文件")
        sys.exit(1)
    info = download_video(sys.argv[1])
    print(f"✅ 标题: {info['title']}")
    print(f"   时长: {info['duration']:.0f}秒")
    print(f"   音频: {info['audio_path']}")
