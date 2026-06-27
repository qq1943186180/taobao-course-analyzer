#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""淘宝课程分析器 - Web服务（SQLite任务队列版）。"""

import json
import os
import re
import shutil
import time
import uuid
from pathlib import Path
from urllib.parse import urlparse

from flask import Flask, jsonify, request, send_file, send_from_directory
from flask_cors import CORS

# 导入核心模块
from downloader import download_video, extract_bvid, extract_douyin_id, extract_youtube_id
from transcriber import transcribe
from summarizer import summarize
import task_queue
import settings

BASE_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = settings.output_dir()
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
TEMP_ROOT = OUTPUT_DIR / "_tmp"
TEMP_ROOT.mkdir(parents=True, exist_ok=True)

app = Flask(__name__)
CORS(app, origins=settings.allowed_origins())


def load_config() -> dict:
    return settings.load_config()


def _extract_video_id(source: str) -> str:
    """从URL或文件路径提取视频ID（BV号/YouTube ID/抖音ID等），失败则用UUID。
    B站分P视频会追加 _pN 后缀以区分每一集。"""
    bv = extract_bvid(source)
    if bv:
        # 检测B站分P参数 (?p=N 或 &p=N)
        page_match = re.search(r'[?&]p=(\d+)', source)
        if page_match:
            return f"{bv}_p{page_match.group(1)}"
        return bv
    yt = extract_youtube_id(source)
    if yt:
        return yt
    dy = extract_douyin_id(source)
    if dy:
        return f"dy_{dy}"
    bv2 = re.search(r'(BV[0-9A-Za-z]+)', source)
    if bv2:
        bv_id = bv2.group(1)
        page_match = re.search(r'[?&]p=(\d+)', source)
        if page_match:
            return f"{bv_id}_p{page_match.group(1)}"
        return bv_id
    return uuid.uuid4().hex[:12]


def _safe_name(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|]', '_', name).strip()[:80] or "output"


def _is_http_url(source: str) -> bool:
    parsed = urlparse(source)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _is_under(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def validate_source(source: str) -> tuple[bool, str]:
    """Validate user-provided source before it reaches downloader."""
    if _is_http_url(source):
        return True, ""

    if not settings.allow_local_files():
        return False, "本地视频路径默认关闭。需要时设置 ALLOW_LOCAL_FILES=1 并配置 LOCAL_VIDEO_DIRS。"

    local_path = Path(source).expanduser()
    if not local_path.exists() or not local_path.is_file():
        return False, "本地视频文件不存在"

    allowed_roots = settings.local_video_dirs()
    if not allowed_roots:
        return False, "请先配置 LOCAL_VIDEO_DIRS 白名单目录"

    resolved = local_path.resolve()
    if not any(_is_under(resolved, root) for root in allowed_roots):
        return False, "本地视频文件不在 LOCAL_VIDEO_DIRS 白名单目录内"

    return True, ""


def _task_temp_dir(task_id: str) -> Path:
    temp_dir = TEMP_ROOT / _safe_name(task_id)
    temp_dir.mkdir(parents=True, exist_ok=True)
    return temp_dir


def _cleanup_task_temp(temp_dir: Path):
    if _is_under(temp_dir.resolve(), TEMP_ROOT.resolve()):
        shutil.rmtree(temp_dir, ignore_errors=True)


def _attach_summary(task: dict) -> dict:
    if not task:
        return task
    raw = task.get("summary_json")
    if raw and "summary" not in task:
        try:
            task["summary"] = json.loads(raw)
        except Exception:
            task["summary"] = {}
    return task


def _mask_secret(value: str) -> str:
    if not value:
        return ""
    if len(value) <= 10:
        return "*" * len(value)
    return f"{value[:4]}...{value[-4:]}"


def _update_env_file(updates: dict[str, str]) -> None:
    env_path = settings.DATA_DIR / ".env"
    existing: list[str] = []
    if env_path.exists():
        existing = env_path.read_text(encoding="utf-8").splitlines()

    seen: set[str] = set()
    new_lines: list[str] = []
    for line in existing:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in line:
            new_lines.append(line)
            continue
        key = line.split("=", 1)[0].strip()
        if key in updates:
            new_lines.append(f"{key}={updates[key]}")
            os.environ[key] = updates[key]
            seen.add(key)
        else:
            new_lines.append(line)

    for key, value in updates.items():
        if key not in seen:
            new_lines.append(f"{key}={value}")
            os.environ[key] = value

    env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")


def _valid_file_stem(name: str) -> bool:
    if not name or name in {".", ".."}:
        return False
    if Path(name).name != name:
        return False
    return re.search(r'[\\/:*?"<>|]', name) is None


def _resolve_output_base(dir_name: str) -> Path | None:
    if dir_name == "output":
        return OUTPUT_DIR
    if not re.fullmatch(r"output[\w.-]*", dir_name or ""):
        return None
    root = OUTPUT_DIR.parent.resolve()
    base = (root / dir_name).resolve()
    if not _is_under(base, root) or not base.is_dir():
        return None
    return base


def _config_payload() -> dict:
    cfg = load_config()
    llm = cfg.get("llm", {})
    asr_providers = cfg.get("asr", {}).get("providers", {})
    silicon_keys = asr_providers.get("siliconflow", {}).get("api_keys", [])
    mimo_keys = asr_providers.get("mimo", {}).get("api_keys", [])
    llm_key = llm.get("api_key", "")
    return {
        "server": {
            "host": cfg.get("host", "127.0.0.1"),
            "port": cfg.get("port", 5001),
            "output_dir": cfg.get("output_dir", str(OUTPUT_DIR)),
            "max_concurrent": cfg.get("max_concurrent", 2),
        },
        "llm": {
            "api_url": llm.get("api_url", ""),
            "model": llm.get("model", ""),
            "key_configured": bool(llm_key),
            "api_key_masked": _mask_secret(llm_key),
        },
        "asr": {
            "siliconflow_key_count": len([k for k in silicon_keys if k]),
            "mimo_key_count": len([k for k in mimo_keys if k]),
            "siliconflow_model": asr_providers.get("siliconflow", {}).get("model", ""),
            "mimo_model": asr_providers.get("mimo", {}).get("model", ""),
        },
    }


# ── 任务执行器（被 task_queue 调用）──

def run_task(task_id: str, source: str, title: str | None):
    """执行分析任务（由task_queue worker调用）。"""
    config = load_config()
    temp_dir = _task_temp_dir(task_id)

    try:
        task_queue.update_task(task_id, stage="downloading", progress=5, message="开始下载...")
        video_info = download_video(source, str(temp_dir))
        task_queue.update_task(task_id,
            title=title or video_info["title"],
            duration=video_info.get("duration", 0),
            video_path=video_info.get("video_path", ""),
            audio_path=video_info.get("audio_path", ""),
        )

        task_queue.update_task(task_id, stage="extracting_audio", progress=26, message="提取音频...")
        task_queue.update_task(task_id, stage="extracting_audio", progress=30, message="音频提取完成")

        task_queue.update_task(task_id, stage="transcribing", progress=35, message="开始转写...")
        asr_config = config.get("asr", {})
        transcribe_result = transcribe(video_info["audio_path"], asr_config)
        transcript_text = transcribe_result["text"]
        if not transcript_text.strip():
            raise RuntimeError("ASR returned empty transcript")

        # 保存转写
        safe_name = _safe_name(title or video_info.get("title", task_id))
        transcript_path = OUTPUT_DIR / f"{safe_name}_转写.txt"
        transcript_path.write_text(transcript_text, encoding="utf-8")
        task_queue.update_task(task_id, transcript=transcript_text, transcript_chars=len(transcript_text))

        task_queue.update_task(task_id, stage="summarizing", progress=70, message="AI总结...")
        llm_config = config.get("llm", {})
        summary = summarize(transcript_text, title or video_info.get("title", task_id), config, task_id=task_id)
        if summary.get("parse_failed"):
            raise RuntimeError("LLM summary JSON parse failed")

        task_queue.update_task(task_id, stage="saving", progress=95, message="保存结果...")

        # 保存Markdown
        md_content = _build_markdown(summary, transcript_text, title or video_info.get("title", task_id))
        md_path = OUTPUT_DIR / f"{safe_name}.md"
        md_path.write_text(md_content, encoding="utf-8")

        # 保存JSON
        json_path = OUTPUT_DIR / f"{safe_name}.json"
        json_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

        # 保存知识点到知识库
        task_queue.save_knowledge_points(
            task_id,
            bullet_points=summary.get("bulletPoints", []),
            key_terms=summary.get("keyTerms", []),
            source_file=safe_name,
        )

        # 标记完成
        task_queue.mark_completed(task_id,
            summary_json=json.dumps(summary, ensure_ascii=False),
            md_path=str(md_path),
            json_path=str(json_path),
        )

        # 发送完成通知（方案A：每完成一个就通知）
        _notify_task_completed(task_id, title, summary)
        
        # 如果所有任务都完成了，生成学习报告
        _check_and_send_report()
    finally:
        _cleanup_task_temp(temp_dir)


def _build_markdown(summary: dict, transcript: str, title: str) -> str:
    lines = []
    lines.append(f"# {summary.get('title', title)}\n")
    if summary.get("overview"):
        lines.append("## 📋 概览\n")
        lines.append(f"{summary['overview']}\n")
    if summary.get("bulletPoints"):
        lines.append("## 🎯 核心要点\n")
        for i, p in enumerate(summary["bulletPoints"], 1):
            lines.append(f"{i}. {p}")
        lines.append("")
    if summary.get("chapters"):
        lines.append("## 📖 章节详情\n")
        for ch in summary["chapters"]:
            s = int(ch.get("start", 0))
            lines.append(f"### {ch.get('title', '?')} [{s//60:02d}:{s%60:02d}]\n")
            lines.append(f"{ch.get('summary', '')}\n")
    if summary.get("actionItems"):
        lines.append("## ✅ 操作建议\n")
        for item in summary["actionItems"]:
            lines.append(f"- {item}")
        lines.append("")
    if summary.get("keyTerms"):
        lines.append("## 📚 关键术语\n")
        lines.append("| 术语 | 解释 |")
        lines.append("|------|------|")
        for t in summary["keyTerms"]:
            lines.append(f"| {t.get('term', '')} | {t.get('explanation', '')} |")
        lines.append("")
    if transcript:
        lines.append("---\n## 📝 转写全文\n")
        lines.append(f"<details><summary>展开（{len(transcript)}字）</summary>\n")
        lines.append(transcript)
        lines.append("\n</details>\n")
    return "\n".join(lines)


def _check_and_send_report():
    """检查是否所有任务都完成了，如果是则按合集分别生成学习报告。"""
    import os
    from pathlib import Path
    
    stats = task_queue.get_stats()
    total = stats.get("total", 0)
    completed = stats.get("completed", 0)
    active = stats.get("active", 0)
    queued = stats.get("queued", 0)
    
    # 如果所有任务都完成了
    if total > 0 and active == 0 and queued == 0 and completed == total:
        # 按 BV 前缀分组，每个合集单独生成报告
        import sqlite3
        conn = sqlite3.connect(Path(__file__).parent / "tasks.db")
        rows = conn.execute(
            "SELECT DISTINCT SUBSTR(task_id, 1, INSTR(task_id||'_', '_') - 1) as bv FROM tasks"
        ).fetchall()
        conn.close()
        
        for (bv,) in rows:
            if not bv or len(bv) < 5:
                continue
            report_path = OUTPUT_DIR / f"学习报告_{bv}.md"
            if report_path.exists():
                continue
            print(f"🎉 合集 {bv} 完成，生成报告...")
            _generate_learning_report(report_path, bv_prefix=bv)
            print(f"📊 报告已生成: {report_path}")


def _generate_learning_report(report_path: Path, bv_prefix: str = None):
    """生成学习报告（Markdown格式）。可指定 bv_prefix 只包含某个合集的任务。"""
    import json
    
    all_tasks = task_queue.get_all_tasks(stage="completed")
    
    if bv_prefix:
        tasks = [t for t in all_tasks if t.get("task_id", "").startswith(bv_prefix)]
        title_suffix = f" ({bv_prefix})"
    else:
        tasks = all_tasks
        title_suffix = ""
    
    lines = []
    lines.append(f"# 课程学习报告{title_suffix}\n")
    lines.append(f"生成时间: {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
    lines.append(f"总课程数: {len(tasks)}\n")
    lines.append("\n---\n")
    
    # 统计信息
    total_duration = sum(t.get("duration", 0) for t in tasks if t.get("duration"))
    total_chars = sum(t.get("transcript_chars", 0) for t in tasks if t.get("transcript_chars"))
    lines.append(f"\n## 📊 学习统计\n")
    lines.append(f"- 总时长: {total_duration // 3600}小时{(total_duration % 3600) // 60}分钟\n")
    lines.append(f"- 总转写字数: {total_chars:,} 字\n")
    lines.append(f"- 平均时长: {total_duration // len(tasks) // 60} 分钟/集\n")
    lines.append("\n---\n")
    
    # 课程列表
    lines.append("\n## 📚 课程目录\n")
    for i, task in enumerate(tasks, 1):
        title = task.get("title", "未知标题")
        duration = task.get("duration", 0)
        duration_str = f"{duration // 60}分{duration % 60}秒" if duration else "未知"
        completed_at = task.get("completed_at", "")
        md_path = task.get("md_path", "")
        
        lines.append(f"{i}. **{title}** ({duration_str})\n")
        if md_path and Path(md_path).exists():
            lines.append(f"   - 笔记: `{Path(md_path).name}`\n")
        lines.append("\n")
    
    lines.append("---\n")
    
    # 提取所有课程的核心要点
    lines.append("\n## 🎯 核心要点汇总\n")
    all_bullet_points = []
    for task in tasks:
        summary_json = task.get("summary_json", "")
        if summary_json:
            try:
                summary = json.loads(summary_json)
                for bp in summary.get("bulletPoints", []):
                    all_bullet_points.append(bp)
            except:
                pass
    
    # 去重并输出（最多50条）
    seen = set()
    unique_points = []
    for bp in all_bullet_points:
        if bp not in seen:
            seen.add(bp)
            unique_points.append(bp)
    
    for i, point in enumerate(unique_points[:50], 1):
        lines.append(f"{i}. {point}\n")
    
    lines.append("\n---\n")
    
    # 提取所有关键术语
    lines.append("\n## 📚 关键术语汇总\n")
    all_terms = {}
    for task in tasks:
        summary_json = task.get("summary_json", "")
        if summary_json:
            try:
                summary = json.loads(summary_json)
                for kt in summary.get("keyTerms", []):
                    term = kt.get("term", "")
                    explanation = kt.get("explanation", "")
                    if term and term not in all_terms:
                        all_terms[term] = explanation
            except:
                pass
    
    if all_terms:
        lines.append("| 术语 | 解释 |\n")
        lines.append("|------|------|\n")
        for term, explanation in list(all_terms.items())[:30]:
            lines.append(f"| {term} | {explanation} |\n")
    
    # 写入文件
    with open(report_path, "w", encoding="utf-8") as f:
        f.write("".join(lines))
    
    print(f"✅ 学习报告生成完成: {report_path}")
    
    # 发送学习报告到 WorkBuddy 对话
    _notify_report_completed(report_path)


def _notify_task_completed(task_id: str, title: str, summary: dict):
    """每完成一个任务，发送通知（写入日志，可被 WorkBuddy 读取）。"""
    import os
    
    notification_file = OUTPUT_DIR / "_notifications" / f"{task_id}.txt"
    notification_file.parent.mkdir(parents=True, exist_ok=True)
    
    bullet_points = summary.get("bulletPoints", [])
    bullet_text = "\n".join([f"  • {bp}" for bp in bullet_points[:3]])
    
    notification = f"""✅ 视频分析完成

标题: {title}
任务ID: {task_id}

核心要点（前3条）:
{bullet_text}

查看完整笔记: {OUTPUT_DIR / task_id}.md
"""
    
    with open(notification_file, "w", encoding="utf-8") as f:
        f.write(notification)
    
    print(f"📢 任务完成通知已写入: {notification_file}")


def _notify_report_completed(report_path: Path):
    """学习报告完成后，发送通知。"""
    notification_file = OUTPUT_DIR / "_notifications" / "学习报告完成.txt"
    notification_file.parent.mkdir(parents=True, exist_ok=True)
    
    notification = f"""🎉 所有课程分析完成！

学习报告已生成: {report_path}

你可以：
1. 打开报告查看: {report_path}
2. 查看所有笔记: {OUTPUT_DIR}
3. 核心要点已汇总在报告中

---
生成时间: {time.strftime('%Y-%m-%d %H:%M:%S')}
"""
    
    with open(notification_file, "w", encoding="utf-8") as f:
        f.write(notification)
    
    print(f"📊 学习报告通知已写入: {notification_file}")


def _send_to_feishu(file_path: Path):
    """发送文件到飞书（保留，但默认不启用）。"""
    import requests
    
    # 从配置文件读取飞书 webhook URL
    config = load_config()
    feishu_webhook = config.get("feishu_webhook", "")
    
    if not feishu_webhook:
        print("⚠️ 未配置飞书 webhook，跳过发送")
        return
    
    try:
        # 读取报告内容
        with open(file_path, "r", encoding="utf-8") as f:
            content = f.read()
        
        # 飞书自定义机器人 webhook
        # 如果内容太长，只发送前 2000 字 + 下载链接
        if len(content) > 2000:
            content = content[:2000] + "\n\n...（内容过长，已截断）\n\n完整报告请查看附件或访问服务器下载。"
        
        payload = {
            "msg_type": "text",
            "content": {
                "text": f"📊 课程学习报告已生成\n\n{content}"
            }
        }
        
        resp = requests.post(feishu_webhook, json=payload, timeout=10)
        if resp.status_code == 200:
            print("✅ 已发送到飞书")
        else:
            print(f"⚠️ 飞书发送失败: {resp.status_code} {resp.text}")
    
    except Exception as e:
        print(f"⚠️ 飞书发送异常: {e}")


# ── 路由 ──

@app.route("/")
def index():
    # 统一入口：主页面即 dashboard（tab 式应用）。旧 index.html 已废弃。
    return send_file(BASE_DIR / "dashboard.html")


@app.route("/dashboard")
def dashboard():
    return send_file(BASE_DIR / "dashboard.html")


@app.route("/settings")
def settings_page():
    return send_file(BASE_DIR / "settings.html")


@app.route("/api/analyze", methods=["POST"])
def analyze():
    data = request.get_json(silent=True) or {}
    source = (data.get("source") or "").strip()
    title = (data.get("title") or "").strip() or None
    if not source:
        return jsonify({"error": "请输入视频链接或文件路径"}), 400
    ok, error = validate_source(source)
    if not ok:
        return jsonify({"error": error}), 400

    task_id = _extract_video_id(source)
    result = task_queue.add_task(task_id, source, title or "")
    return jsonify(result)


@app.route("/api/submit_collection", methods=["POST"])
def submit_collection():
    """提交B站合集/分P视频，自动展开所有集数并批量创建任务。"""
    import urllib.request

    data = request.get_json(silent=True) or {}
    source = (data.get("source") or "").strip()
    if not source:
        return jsonify({"error": "请输入合集链接或视频BV号"}), 400

    bv = extract_bvid(source)
    if not bv:
        # 尝试直接从文本提取BV号
        m = re.search(r'(BV[0-9A-Za-z]+)', source)
        if m:
            bv = m.group(1)
    if not bv:
        return jsonify({"error": "无法识别BV号，请输入B站视频链接"}), 400

    # 调B站API获取视频信息
    try:
        import os
        proxy_url = os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY") or ""
        if proxy_url:
            from urllib.request import ProxyHandler, build_opener, install_opener
            proxy_url = proxy_url.rstrip("/")
            install_opener(build_opener(ProxyHandler({"http": proxy_url, "https": proxy_url})))

        url = f"https://api.bilibili.com/x/web-interface/view?bvid={bv}"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        resp = urllib.request.urlopen(req, timeout=15)
        info = json.loads(resp.read().decode("utf-8")).get("data", {})
    except Exception as e:
        return jsonify({"error": f"获取视频信息失败: {e}"}), 500

    if not info:
        return jsonify({"error": "视频不存在或已被删除"}), 404

    results = []

    # 优先检查合集（ugc_season）
    ugc_season = info.get("ugc_season", {})
    if ugc_season:
        episodes = ugc_season.get("sections", [{}])[0].get("episodes", [])
        season_title = ugc_season.get("title", "未知合集")
        for ep in episodes:
            ep_bv = ep.get("bvid", "")
            ep_title = ep.get("title", "")
            if ep_bv:
                task_id = ep_bv
                source_url = f"https://www.bilibili.com/video/{ep_bv}"
                result = task_queue.add_task(task_id, source_url, ep_title)
                results.append({"bvid": ep_bv, "title": ep_title, **result})
        return jsonify({
            "type": "collection",
            "title": season_title,
            "total": len(results),
            "tasks": results
        })

    # 检查分P视频（ugc_season没有，但有pages）
    pages = info.get("pages", [])
    if len(pages) > 1:
        for page in pages:
            p_num = page.get("part", "")
            p_cid = page.get("page", 1)
            task_id = f"{bv}_p{p_cid}"
            source_url = f"https://www.bilibili.com/video/{bv}?p={p_cid}"
            result = task_queue.add_task(task_id, source_url, p_num)
            results.append({"bvid": bv, "page": p_cid, "title": p_num, **result})
        return jsonify({
            "type": "multi_page",
            "title": info.get("title", ""),
            "total": len(results),
            "tasks": results
        })

    # 单集视频，直接提交
    task_id = bv
    source_url = f"https://www.bilibili.com/video/{bv}"
    result = task_queue.add_task(task_id, source_url, info.get("title", ""))
    return jsonify({
        "type": "single",
        "title": info.get("title", ""),
        "total": 1,
        "tasks": [result]
    })


@app.route("/api/task/<task_id>")
def get_task(task_id: str):
    task = task_queue.get_task(task_id)
    if not task:
        return jsonify({"error": "任务不存在"}), 404
    return jsonify(_attach_summary(task))


@app.route("/api/tasks")
def list_tasks():
    """返回所有活跃任务。"""
    tasks = task_queue.get_all_tasks(include_large=False)
    results = []
    for t in tasks:
        results.append({
            "task_id": t["task_id"],
            "source": t["source"],
            "title": t["title"],
            "stage": t["stage"],
            "message": t["message"],
            "progress": t["progress"],
            "error": t["error"],
            "error_tag": t["error_tag"],
            "retries": t["retries"],
            "max_retries": t["max_retries"],
            "created_at": t["created_at"],
            "completed_at": t["completed_at"],
            "duration": t.get("duration", 0),
            "transcript_chars": t.get("transcript_chars", 0),
            "md_path": t.get("md_path", ""),
            "json_path": t.get("json_path", ""),
        })
    return jsonify(results)


@app.route("/api/queue/stats")
def queue_stats():
    """队列统计。"""
    return jsonify(task_queue.get_queue_stats())


@app.route("/api/config")
def get_config():
    """Return safe, non-secret runtime configuration."""
    return jsonify(_config_payload())


@app.route("/api/config", methods=["POST"])
def update_config():
    """Update local .env settings. Secrets are write-only."""
    data = request.get_json(silent=True) or {}
    updates: dict[str, str] = {}

    llm_api_url = (data.get("llm_api_url") or "").strip()
    llm_model = (data.get("llm_model") or "").strip()
    llm_api_key = (data.get("llm_api_key") or "").strip()
    clear_llm_key = bool(data.get("clear_llm_api_key"))
    max_concurrent_raw = data.get("max_concurrent")

    if llm_api_url:
        if not _is_http_url(llm_api_url):
            return jsonify({"error": "LLM API URL 必须是 http/https 地址"}), 400
        updates["LLM_API_URL"] = llm_api_url
    if llm_model:
        updates["LLM_MODEL"] = llm_model
    if clear_llm_key:
        updates["LLM_API_KEY"] = ""
    elif llm_api_key:
        updates["LLM_API_KEY"] = llm_api_key

    if max_concurrent_raw is not None and str(max_concurrent_raw).strip() != "":
        try:
            max_concurrent = int(max_concurrent_raw)
        except (TypeError, ValueError):
            return jsonify({"error": "并发数必须是整数"}), 400
        if not 1 <= max_concurrent <= 10:
            return jsonify({"error": "并发数范围必须在 1 到 10 之间"}), 400
        updates["MAX_CONCURRENT"] = str(max_concurrent)

    # ASR keys（多个 key 以逗号或换行分隔；空字段=保持不变，clear_*=清空）
    def _norm_keys(raw: str) -> str:
        parts = re.split(r"[,\n\r]+", raw or "")
        return ",".join(p.strip() for p in parts if p.strip())

    for field, env_name in (("siliconflow", "ASR_SILICONFLOW_KEYS"), ("mimo", "ASR_MIMO_KEYS")):
        if data.get(f"clear_asr_{field}_keys"):
            updates[env_name] = ""
        else:
            raw = data.get(f"asr_{field}_keys")
            if raw is not None and str(raw).strip() != "":
                updates[env_name] = _norm_keys(str(raw))

    # 输出目录
    output_dir = (data.get("output_dir") or "").strip()
    if output_dir:
        updates["OUTPUT_DIR"] = output_dir

    if not updates:
        return jsonify({"error": "没有可保存的配置项"}), 400

    _update_env_file(updates)
    payload = _config_payload()
    payload["saved"] = True
    payload["restart_required"] = bool(
        {"MAX_CONCURRENT", "OUTPUT_DIR"} & set(updates)
    )
    return jsonify(payload)


# ────────────────────────────────────────────
# LLM 多配置管理（ChatBox 风格）
# ────────────────────────────────────────────

import time as _time

LLM_PROFILES_FILE = BASE_DIR / "llm_profiles.json"


def _load_llm_profiles() -> dict:
    if not LLM_PROFILES_FILE.exists():
        return {"profiles": [], "active": None}
    try:
        data = json.loads(LLM_PROFILES_FILE.read_text(encoding="utf-8"))
        if "profiles" not in data:
            data = {"profiles": [data] if isinstance(data, dict) and "url" in data else [], "active": None}
        return data
    except Exception:
        return {"profiles": [], "active": None}


def _save_llm_profiles(data: dict):
    LLM_PROFILES_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _get_active_llm_profile() -> dict | None:
    data = _load_llm_profiles()
    active_id = data.get("active")
    for p in data.get("profiles", []):
        if p.get("id") == active_id:
            return p
    # 自动选第一个
    if data.get("profiles"):
        data["active"] = data["profiles"][0]["id"]
        _save_llm_profiles(data)
        return data["profiles"][0]
    return None


@app.route("/api/llm-profiles")
def get_llm_profiles():
    """返回所有 LLM 配置及当前激活的 ID"""
    data = _load_llm_profiles()
    return jsonify({"profiles": data.get("profiles", []), "active_id": data.get("active")})


@app.route("/api/llm-profiles", methods=["POST"])
def save_llm_profile():
    """添加或更新一个 LLM 配置"""
    body = request.get_json(silent=True) or {}
    name = (body.get("name") or "").strip()
    url = (body.get("url") or "").strip()
    key = (body.get("key") or "").strip()
    model = (body.get("model") or "").strip()
    provider = (body.get("provider") or "custom").strip()
    pid = (body.get("id") or "").strip()

    if not name or not url or not key:
        return jsonify({"error": "名称、URL、Key 都不能为空"}), 400

    data = _load_llm_profiles()

    if pid:
        # 更新
        for i, p in enumerate(data["profiles"]):
            if p.get("id") == pid:
                data["profiles"][i].update({
                    "name": name, "url": url, "key": key, "model": model,
                    "provider": provider, "updated_at": _time.time(),
                })
                break
        else:
            return jsonify({"error": "找不到要更新的配置"}), 404
    else:
        # 新增
        new_p = {
            "id": f"{_time.time():.0f}_{os.urandom(3).hex()}",
            "name": name, "url": url, "key": key, "model": model,
            "provider": provider,
            "created_at": _time.time(), "updated_at": _time.time(),
        }
        data["profiles"].append(new_p)
        if not data.get("active"):
            data["active"] = new_p["id"]

    _save_llm_profiles(data)
    return jsonify({"saved": True, "profile_id": pid or new_p["id"]})


@app.route("/api/llm-profiles/<pid>", methods=["DELETE"])
def delete_llm_profile(pid: str):
    """删除指定配置"""
    data = _load_llm_profiles()
    before = len(data.get("profiles", []))
    data["profiles"] = [p for p in data.get("profiles", []) if p.get("id") != pid]
    if len(data["profiles"]) == before:
        return jsonify({"error": "找不到该配置"}), 404
    if data.get("active") == pid:
        data["active"] = data["profiles"][0]["id"] if data["profiles"] else None
    _save_llm_profiles(data)
    return jsonify({"deleted": True})


@app.route("/api/llm-profiles/activate/<pid>", methods=["POST"])
def activate_llm_profile(pid: str):
    """切换当前使用的 LLM 配置"""
    data = _load_llm_profiles()
    found = any(p.get("id") == pid for p in data.get("profiles", []))
    if not found:
        return jsonify({"error": "找不到该配置"}), 404
    data["active"] = pid
    _save_llm_profiles(data)

    # 同步写入 .env（供 summarizer 使用）
    active = next((p for p in data["profiles"] if p.get("id") == pid), None)
    if active:
        updates = {
            "LLM_API_URL": active["url"],
            "LLM_MODEL": active.get("model", ""),
            "LLM_API_KEY": active["key"],
        }
        _update_env_file(updates)

    return jsonify({"activated": True})


@app.route("/api/llm-profiles/fetch-models", methods=["POST"])
def fetch_llm_models():
    """用给定的 URL 和 Key 获取可用模型列表"""
    import urllib.request
    import urllib.error

    body = request.get_json(silent=True) or {}
    url = (body.get("api_url") or "").strip().rstrip("/")
    key = (body.get("api_key") or "").strip()

    if not url or not key:
        return jsonify({"error": "需要提供 api_url 和 api_key"}), 400

    models_url = f"{url}/models"
    req = urllib.request.Request(models_url, headers={
        "Authorization": f"Bearer {key}",
        "User-Agent": "CourseAnalyzer/2.0",
    })

    start = _time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            code = resp.getcode()
            raw = json.loads(resp.read())
            ms = raw.get("data", [])
            models = []
            for m in ms:
                mid = m.get("id") if isinstance(m, dict) else m
                if mid and isinstance(mid, str):
                    models.append(mid)
            models.sort(key=str.lower)
            elapsed_ms = round((_time.monotonic() - start) * 1000)
            return jsonify({
                "models": models,
                "count": len(models),
                "ms": elapsed_ms,
            })
    except urllib.error.HTTPError as e:
        return jsonify({"error": f"HTTP {e.code}：{e.reason}"}), e.code
    except Exception as e:
        return jsonify({"error": str(e)}), 502


@app.route("/api/download/<path:filename>")
def download(filename: str):
    if Path(filename).name != filename:
        return jsonify({"error": "非法文件名"}), 400
    return send_from_directory(str(OUTPUT_DIR), filename)


@app.route("/api/all_points")
def all_points():
    """返回所有课程的核心要点汇总（从SQLite读取）。"""
    # 先从SQLite读
    points = task_queue.search_knowledge(limit=1000)
    if points:
        return jsonify([{
            "point": p["point"],
            "source": p["source_file"] or p["task_id"],
            "task_title": p.get("task_title", ""),
        } for p in points])

    # 回退：从文件系统扫描（兼容旧数据）
    results = []
    for d in sorted(OUTPUT_DIR.parent.glob("output*")):
        if not d.exists():
            continue
        for f in sorted(d.glob("*.md")):
            if "摘要解析失败" in f.stem:
                continue
            json_path = f.with_suffix(".json")
            summary = {}
            if json_path.exists():
                try:
                    summary = json.loads(json_path.read_text(encoding="utf-8"))
                except Exception:
                    pass
            if not summary.get("bulletPoints"):
                summary = _parse_markdown(f.read_text(encoding="utf-8", errors="replace"), summary)
            for bp in summary.get("bulletPoints", []):
                results.append({"point": bp, "source": f.stem, "dir": d.name})
    return jsonify(results)


@app.route("/api/detail/<name>")
def get_detail(name: str):
    """读取课程分析详情。"""
    d = request.args.get("dir", "output")
    if not _valid_file_stem(name):
        return jsonify({"error": "非法文件名"}), 400
    base = _resolve_output_base(d)
    if base is None:
        return jsonify({"error": "非法目录"}), 400
    md_path = base / f"{name}.md"
    json_path = base / f"{name}.json"
    transcript_path = base / f"{name}_转写.txt"

    if not md_path.exists():
        return jsonify({"error": "文件不存在"}), 404

    summary = {}
    if json_path.exists():
        try:
            summary = json.loads(json_path.read_text(encoding="utf-8"))
        except Exception:
            pass

    transcript = ""
    transcript_chars = 0
    if transcript_path.exists():
        transcript = transcript_path.read_text(encoding="utf-8", errors="replace")
        transcript_chars = len(transcript)

    md_content = md_path.read_text(encoding="utf-8", errors="replace")
    if not summary.get("overview"):
        summary = _parse_markdown(md_content, summary)

    return jsonify({
        "title": name,
        "size": f"{md_path.stat().st_size // 1024}K",
        "dir": d,
        "overview": summary.get("overview", ""),
        "bulletPoints": summary.get("bulletPoints", []),
        "chapters": summary.get("chapters", []),
        "actionItems": summary.get("actionItems", []),
        "keyTerms": summary.get("keyTerms", []),
        "transcript": transcript,
        "transcript_chars": transcript_chars,
    })


def _parse_markdown(md: str, fallback: dict) -> dict:
    """从Markdown中提取结构化数据（当JSON不可用时）。"""
    result = dict(fallback)
    lines = md.split("\n")
    section = None
    bullets = []
    chapters = []
    actions = []

    for line in lines:
        line = line.strip()
        if line.startswith("## 📋 概览"):
            section = "overview"
            continue
        elif line.startswith("## 🎯"):
            section = "points"
            continue
        elif line.startswith("## 📖"):
            section = "chapters"
            continue
        elif line.startswith("## ✅"):
            section = "actions"
            continue
        elif line.startswith("## 📚"):
            section = "terms"
            continue
        elif line.startswith("## 📝"):
            section = "transcript"
            continue
        elif line.startswith("## ") or line.startswith("# "):
            section = None
            continue

        if section == "overview" and line and not line.startswith("#"):
            result["overview"] = result.get("overview", "") + line + " "
        elif section == "points" and re.match(r"^\d+\.", line):
            bullets.append(re.sub(r"^\d+\.\s*", "", line))
        elif section == "chapters" and line.startswith("### "):
            chapters.append({"title": line.replace("### ", "").strip(), "summary": ""})
        elif section == "chapters" and chapters and line:
            chapters[-1]["summary"] += line + " "
        elif section == "actions" and line.startswith("- "):
            actions.append(line[2:])

    if bullets:
        result["bulletPoints"] = bullets
    if chapters:
        result["chapters"] = chapters
    if actions:
        result["actionItems"] = actions
    result["overview"] = result.get("overview", "").strip()
    return result


@app.route("/api/files")
def list_files():
    """扫描output目录返回已完成的分析文件（带缓存）。"""
    cache_key = "_files_cache"
    cache_mtime = "_files_mtime"

    # 扫描OUTPUT_DIR本身 + 其下的output*子目录
    dirs = [OUTPUT_DIR] + list(sorted(OUTPUT_DIR.parent.glob("output*")))
    dirs = [d for d in dirs if d.exists() and d.is_dir()]
    current_mtime = max((d.stat().st_mtime for d in dirs), default=0)
    if hasattr(app, cache_mtime) and getattr(app, cache_mtime) == current_mtime and hasattr(app, cache_key):
        return jsonify(getattr(app, cache_key))

    import datetime
    results = []
    seen_stems = set()
    for d in dirs:
        if not d.exists():
            continue
        # 预收集所有info.json（每个目录只扫一次）
        info_files = []
        for info_f in d.glob("*.info.json"):
            try:
                info_files.append((info_f, info_f.stat().st_mtime))
            except Exception:
                pass
        for f in sorted(d.glob("*.md")):
            if "摘要解析失败" in f.name:
                continue
            name = f.stem
            if name in seen_stems:
                continue
            seen_stems.add(name)
            try:
                st = f.stat()
            except Exception:
                continue
            size = f"{st.st_size // 1024}K"
            extract_time = datetime.datetime.fromtimestamp(st.st_mtime).strftime("%m-%d %H:%M")
            upload_date = ""
            md_mtime = st.st_mtime
            best_info = None
            best_diff = float('inf')
            for info_f, info_mtime in info_files:
                diff = abs(md_mtime - info_mtime)
                if diff < best_diff:
                    best_diff = diff
                    best_info = info_f
            if best_info and best_diff < 1800:
                try:
                    info_data = json.loads(best_info.read_text(encoding="utf-8"))
                    ud = info_data.get("upload_date", "")
                    if ud and len(ud) == 8:
                        upload_date = f"{ud[:4]}-{ud[4:6]}-{ud[6:]}"
                except Exception:
                    pass
            try:
                head = f.read_text(encoding="utf-8", errors="replace")[:2048]
                points = len(re.findall(r"^\d+\. ", head, re.MULTILINE))
            except Exception:
                points = 0
            results.append({"name": name, "size": size, "points": points, "dir": d.name,
                          "extract_time": extract_time, "upload_date": upload_date})

    setattr(app, cache_key, results)
    setattr(app, cache_mtime, current_mtime)
    return jsonify(results)


@app.route("/health")
def health():
    stats = task_queue.get_queue_stats()
    return jsonify({"status": "ok", **stats})


@app.route("/api/retry/<task_id>", methods=["POST"])
def retry_task(task_id: str):
    """重试失败的任务。"""
    result = task_queue.retry_task(task_id)
    if "error" in result:
        return jsonify(result), 429
    return jsonify(result)


@app.route("/api/retry_all", methods=["POST"])
def retry_all():
    """重试所有失败的任务。"""
    result = task_queue.retry_all_failed()
    return jsonify(result)


# ── 知识库 API ──

@app.route("/api/knowledge/search")
def knowledge_search():
    """搜索知识点。"""
    query = request.args.get("q", "")
    tag = request.args.get("tag", "")
    limit = int(request.args.get("limit", 100))
    results = task_queue.search_knowledge(query=query, tag=tag, limit=limit)
    return jsonify(results)


@app.route("/api/knowledge/stats")
def knowledge_stats():
    """知识点统计。"""
    return jsonify(task_queue.get_knowledge_stats())


# ── 导出 API ──

@app.route("/api/export")
def export_data():
    """导出分析结果。"""
    fmt = request.args.get("format", "csv")
    content = task_queue.export_all(format=fmt)

    if fmt == "csv":
        from io import BytesIO
        # 加BOM让Excel正确识别中文
        buf = BytesIO()
        buf.write(b'\xef\xbb\xbf')
        buf.write(content.encode("utf-8"))
        buf.seek(0)
        return send_file(buf, mimetype="text/csv",
                        as_attachment=True,
                        download_name=f"课程分析_{time.strftime('%Y%m%d')}.csv")
    else:
        return jsonify(json.loads(content))


@app.route("/api/import_old_data", methods=["POST"])
def import_old_data():
    """导入旧的文件系统数据到SQLite（一次性迁移）。"""
    imported = 0
    for d in sorted(OUTPUT_DIR.parent.glob("output*")):
        if not d.exists():
            continue
        for f in sorted(d.glob("*.json")):
            if ".info.json" in f.name or f.name == "settings":
                continue
            try:
                summary = json.loads(f.read_text(encoding="utf-8"))
                task_id = f.stem
                # 检查是否已存在
                existing = task_queue.get_task(task_id)
                if existing:
                    continue
                # 读取转写
                transcript_path = d / f"{f.stem}_转写.txt"
                transcript = ""
                if transcript_path.exists():
                    transcript = transcript_path.read_text(encoding="utf-8", errors="replace")

                # 创建任务记录
                task_queue.update_task(task_id,  # 会触发INSERT OR IGNORE
                    source=f"file:{f.name}",
                    title=summary.get("title", task_id),
                    stage="completed",
                    message="从旧数据导入",
                    progress=100,
                    transcript=transcript,
                    transcript_chars=len(transcript),
                    summary_json=json.dumps(summary, ensure_ascii=False),
                    md_path=str(d / f"{f.stem}.md"),
                    json_path=str(f),
                    completed_at=time.strftime("%Y-%m-%d %H:%M:%S"),
                )
                # 保存知识点
                task_queue.save_knowledge_points(
                    task_id,
                    bullet_points=summary.get("bulletPoints", []),
                    key_terms=summary.get("keyTerms", []),
                    source_file=f.stem,
                )
                imported += 1
            except Exception as e:
                print(f"⚠️ 导入 {f.name} 失败: {e}")
    return jsonify({"imported": imported})


@app.route("/api/auto_learner/status")
def auto_learner_status():
    """获取自动学习大脑状态。"""
    from auto_learner import get_learner_status
    return jsonify(get_learner_status())


@app.route("/api/auto_learner/toggle", methods=["POST"])
def auto_learner_toggle():
    """开关自动学习。"""
    from auto_learner import learner
    if learner.running:
        learner.stop()
        return jsonify({"status": "stopped"})
    else:
        learner.start()
        return jsonify({"status": "started"})


if __name__ == "__main__":
    host = settings.host()
    port = settings.port()
    print(f"🎓 淘宝课程分析器 Web服务")
    print(f"   地址: http://{host}:{port}")

    # 恢复未完成的任务
    task_queue.recover_tasks()

    # 启动worker
    task_queue.start_worker(run_task)

    # 🧠 自动学习大脑（已禁用）
    # from auto_learner import start_auto_learner
    # start_auto_learner()
    print(f"🧠 自动学习大脑已关闭（手动模式）")

    app.run(host=host, port=port, debug=False)
