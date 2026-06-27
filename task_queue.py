#!/usr/bin/env python
import logging
logger = logging.getLogger(__name__)
# -*- coding: utf-8 -*-
"""SQLite任务队列：持久化、串行执行、自动重试、重启恢复。"""

import json
import os
import sqlite3
import threading
import time
import traceback
from pathlib import Path
from typing import Iterable

import settings

DB_PATH = Path(os.environ.get("COURSE_ANALYZER_DB", str(Path(__file__).parent / "tasks.db")))
MAX_CONCURRENT = settings.max_concurrent()
MAX_RETRIES = 3
RETRY_DELAYS = [30, 120, 300]  # 指数退避：30秒、2分钟、5分钟
TERMINAL_STAGES = {"completed", "failed", "irrelevant"}
ACTIVE_STAGES = {"running", "downloading", "extracting_audio", "transcribing", "summarizing", "saving"}
ALL_STAGES = [
    "queued", "running", "downloading", "extracting_audio", "transcribing",
    "summarizing", "saving", "retrying", "completed", "failed", "irrelevant",
]

_lock = threading.Lock()
_worker_thread: threading.Thread | None = None
_semaphore: threading.Semaphore | None = None


def _get_conn() -> sqlite3.Connection:
    """获取SQLite连接（每个线程一个）。"""
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def init_db():
    """初始化数据库表。"""
    conn = _get_conn()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS tasks (
            task_id TEXT PRIMARY KEY,
            source TEXT NOT NULL,
            title TEXT DEFAULT '',
            stage TEXT DEFAULT 'queued',
            message TEXT DEFAULT '',
            progress INTEGER DEFAULT 0,
            error TEXT DEFAULT '',
            error_tag TEXT DEFAULT '',
            retries INTEGER DEFAULT 0,
            max_retries INTEGER DEFAULT 3,
            created_at TEXT DEFAULT '',
            updated_at REAL DEFAULT 0,
            completed_at TEXT DEFAULT '',
            video_path TEXT DEFAULT '',
            audio_path TEXT DEFAULT '',
            duration REAL DEFAULT 0,
            transcript TEXT DEFAULT '',
            transcript_chars INTEGER DEFAULT 0,
            summary_json TEXT DEFAULT '',
            md_path TEXT DEFAULT '',
            json_path TEXT DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS knowledge_points (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id TEXT NOT NULL,
            point TEXT NOT NULL,
            source_file TEXT DEFAULT '',
            tags TEXT DEFAULT '',
            created_at REAL DEFAULT 0,
            FOREIGN KEY (task_id) REFERENCES tasks(task_id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_tasks_stage ON tasks(stage);
        CREATE INDEX IF NOT EXISTS idx_tasks_updated ON tasks(updated_at);
        CREATE INDEX IF NOT EXISTS idx_kp_task ON knowledge_points(task_id);
        CREATE INDEX IF NOT EXISTS idx_kp_tags ON knowledge_points(tags);
    """)
    conn.close()


def recover_tasks():
    """启动时恢复：处理中状态→queued，重启未完成的任务。"""
    conn = _get_conn()
    count = conn.execute(
        "UPDATE tasks SET stage='queued', message='服务器重启，自动恢复排队', updated_at=? "
        f"WHERE stage NOT IN ({','.join('?' for _ in TERMINAL_STAGES)}) AND stage!='queued'",
        (time.time(), *sorted(TERMINAL_STAGES)),
    ).rowcount
    conn.commit()
    conn.close()
    if count > 0:
        print(f"🔄 恢复了 {count} 个未完成的任务到队列")
    return count


def add_task(task_id: str, source: str, title: str = "") -> dict:
    """添加任务到队列。如果已存在且已完成/失败，允许重新排队。"""
    conn = _get_conn()
    now = time.time()
    now_str = time.strftime("%Y-%m-%d %H:%M:%S")

    existing = conn.execute("SELECT stage, retries FROM tasks WHERE task_id=?", (task_id,)).fetchone()
    if existing:
        if existing["stage"] in ("queued", *ACTIVE_STAGES, "retrying", "completed", "irrelevant"):
            conn.close()
            return {"task_id": task_id, "status": "already_done", "stage": existing["stage"]}
        # 仅失败的任务允许重新排队
        conn.execute(
            "UPDATE tasks SET stage='queued', message='重新排队', progress=0, error='', error_tag='', updated_at=? WHERE task_id=?",
            (now, task_id)
        )
    else:
        conn.execute(
            "INSERT INTO tasks (task_id, source, title, stage, message, created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
            (task_id, source, title or "分析中...", "queued", "排队中...", now_str, now)
        )
    conn.commit()
    conn.close()

    # 通知worker
    _notify_worker()
    return {"task_id": task_id, "status": "queued"}


def get_task(task_id: str) -> dict | None:
    """获取单个任务状态。"""
    conn = _get_conn()
    row = conn.execute("SELECT * FROM tasks WHERE task_id=?", (task_id,)).fetchone()
    conn.close()
    if not row:
        return None
    return dict(row)


LIGHT_COLUMNS = [
    "task_id", "source", "title", "stage", "message", "progress", "error",
    "error_tag", "retries", "max_retries", "created_at", "updated_at",
    "completed_at", "duration", "transcript_chars", "md_path", "json_path",
]


def get_all_tasks(stage: str | None = None, *, include_large: bool = True) -> list[dict]:
    """获取任务列表。include_large=False 避免读取 transcript/summary_json 大字段。"""
    conn = _get_conn()
    cols = "*" if include_large else ", ".join(LIGHT_COLUMNS)
    if stage:
        rows = conn.execute(f"SELECT {cols} FROM tasks WHERE stage=? ORDER BY updated_at DESC", (stage,)).fetchall()
    else:
        rows = conn.execute(f"SELECT {cols} FROM tasks ORDER BY updated_at DESC").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def update_task(task_id: str, **kwargs):
    """更新任务字段。如果任务不存在则插入。带重试防锁冲突。"""
    if not kwargs:
        return
    kwargs["updated_at"] = time.time()
    for attempt in range(3):
        try:
            conn = _get_conn()
            exists = conn.execute("SELECT 1 FROM tasks WHERE task_id=?", (task_id,)).fetchone()
            if exists:
                sets = ", ".join(f"{k}=?" for k in kwargs)
                vals = list(kwargs.values()) + [task_id]
                conn.execute(f"UPDATE tasks SET {sets} WHERE task_id=?", vals)
            else:
                kwargs["task_id"] = task_id
                kwargs.setdefault("source", "")
                kwargs.setdefault("title", "")
                kwargs.setdefault("stage", "queued")
                kwargs.setdefault("message", "")
                kwargs.setdefault("progress", 0)
                kwargs.setdefault("retries", 0)
                kwargs.setdefault("max_retries", 3)
                kwargs.setdefault("created_at", time.strftime("%Y-%m-%d %H:%M:%S"))
                cols = ", ".join(kwargs.keys())
                placeholders = ", ".join(["?"] * len(kwargs))
                conn.execute(f"INSERT INTO tasks ({cols}) VALUES ({placeholders})", list(kwargs.values()))
            conn.commit()
            conn.close()
            return
        except Exception as e:
            try:
                conn.close()
            except:
                pass
            if attempt < 2:
                time.sleep(0.5 * (attempt + 1))
            else:
                logger.warning("update_task failed after 3 retries: %s", e)


def mark_failed(task_id: str, error: str, error_tag: str = ""):
    """标记任务失败。"""
    update_task(task_id, stage="failed", error=error, error_tag=error_tag,
                message=f"失败: {error[:80]}", progress=0)


def mark_completed(task_id: str, **kwargs):
    """标记任务完成。"""
    kwargs.update(stage="completed", message="分析完成！", progress=100,
                  completed_at=time.strftime("%Y-%m-%d %H:%M:%S"))
    update_task(task_id, **kwargs)


def save_knowledge_points(task_id: str, bullet_points: list[str], key_terms: list[dict],
                           source_file: str = ""):
    """保存知识点到知识库表。"""
    conn = _get_conn()
    now = time.time()
    # 先删除旧的
    conn.execute("DELETE FROM knowledge_points WHERE task_id=?", (task_id,))
    for bp in bullet_points:
        conn.execute(
            "INSERT INTO knowledge_points (task_id, point, source_file, tags, created_at) VALUES (?,?,?,?,?)",
            (task_id, bp, source_file, "", now)
        )
    for kt in key_terms:
        term = kt.get("term", "")
        explanation = kt.get("explanation", "")
        conn.execute(
            "INSERT INTO knowledge_points (task_id, point, source_file, tags, created_at) VALUES (?,?,?,?,?)",
            (task_id, f"[术语] {term}: {explanation}", source_file, "术语", now)
        )
    conn.commit()
    conn.close()


def search_knowledge(query: str = "", tag: str = "", limit: int = 100) -> list[dict]:
    """搜索知识点。"""
    conn = _get_conn()
    sql = "SELECT kp.*, t.title as task_title FROM knowledge_points kp LEFT JOIN tasks t ON kp.task_id=t.task_id WHERE 1=1"
    params = []
    if query:
        sql += " AND kp.point LIKE ?"
        params.append(f"%{query}%")
    if tag:
        sql += " AND kp.tags LIKE ?"
        params.append(f"%{tag}%")
    sql += " ORDER BY kp.created_at DESC LIMIT ?"
    params.append(limit)
    rows = conn.execute(sql, params).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_knowledge_stats() -> dict:
    """知识点统计。"""
    conn = _get_conn()
    total = conn.execute("SELECT COUNT(*) FROM knowledge_points").fetchone()[0]
    sources = conn.execute("SELECT COUNT(DISTINCT task_id) FROM knowledge_points").fetchone()[0]
    tags = conn.execute("SELECT tags, COUNT(*) as cnt FROM knowledge_points WHERE tags!='' GROUP BY tags ORDER BY cnt DESC LIMIT 20").fetchall()
    conn.close()
    return {
        "total_points": total,
        "total_sources": sources,
        "tags": [{"tag": r["tags"], "count": r["cnt"]} for r in tags]
    }


def get_queue_stats() -> dict:
    """队列统计：包含所有已知和数据库中实际存在的stage。"""
    conn = _get_conn()
    rows = conn.execute("SELECT stage, COUNT(*) AS count FROM tasks GROUP BY stage").fetchall()
    conn.close()
    stats = {stage: 0 for stage in ALL_STAGES}
    for row in rows:
        stats[row["stage"] or "queued"] = row["count"]
    stats["active"] = sum(stats.get(stage, 0) for stage in ACTIVE_STAGES | {"retrying"})
    stats["total"] = sum(count for key, count in stats.items() if key not in {"active", "total"})
    return stats

get_stats = get_queue_stats  # alias for backward compatibility


def _claim_queued_tasks(limit: int) -> list[dict]:
    """Atomically move queued tasks to running and return claimed rows."""
    conn = _get_conn()
    now = time.time()
    try:
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute(
            "SELECT task_id, source, title FROM tasks WHERE stage='queued' ORDER BY updated_at ASC LIMIT ?",
            (limit,),
        ).fetchall()
        task_ids = [row["task_id"] for row in rows]
        for task_id in task_ids:
            conn.execute(
                "UPDATE tasks SET stage='running', message='正在处理...', updated_at=? "
                "WHERE task_id=? AND stage='queued'",
                (now, task_id),
            )
        conn.commit()
        return [dict(row) for row in rows]
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def can_retry(task_id: str) -> bool:
    """检查是否可以重试。"""
    task = get_task(task_id)
    if not task:
        return False
    return task["retries"] < task["max_retries"]


def retry_task(task_id: str) -> dict:
    """重试任务。"""
    task = get_task(task_id)
    if not task:
        return {"error": "任务不存在"}
    if task["retries"] >= task["max_retries"]:
        return {"error": f"已达最大重试次数({task['max_retries']}次)"}

    conn = _get_conn()
    conn.execute(
        "UPDATE tasks SET stage='queued', message=?, retries=retries+1, progress=0, error='', error_tag='', updated_at=? WHERE task_id=?",
        (f"第{task['retries']+1}次重试中...", time.time(), task_id)
    )
    conn.commit()
    conn.close()
    _notify_worker()
    return {"task_id": task_id, "retry_num": task["retries"] + 1, "max_retries": task["max_retries"]}


def retry_all_failed() -> dict:
    """重试所有失败任务。"""
    conn = _get_conn()
    rows = conn.execute(
        "SELECT task_id FROM tasks WHERE stage='failed' AND retries < max_retries"
    ).fetchall()
    count = 0
    for row in rows:
        conn.execute(
            "UPDATE tasks SET stage='queued', message='批量重试排队', progress=0, error='', error_tag='', retries=retries+1, updated_at=? WHERE task_id=?",
            (time.time(), row["task_id"])
        )
        count += 1
    conn.commit()
    conn.close()
    if count > 0:
        _notify_worker()
    return {"retried": count}


def export_all(format: str = "csv") -> str:
    """导出所有已完成任务的分析结果。"""
    import csv
    import io

    conn = _get_conn()
    rows = conn.execute(
        "SELECT task_id, title, source, duration, transcript_chars, summary_json, completed_at FROM tasks WHERE stage='completed' ORDER BY completed_at DESC"
    ).fetchall()
    conn.close()

    if format == "csv":
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["任务ID", "标题", "来源", "时长(秒)", "转写字数", "完成时间", "概览", "要点数", "章节数"])
        for row in rows:
            summary = {}
            try:
                summary = json.loads(row["summary_json"]) if row["summary_json"] else {}
            except Exception:
                pass
            writer.writerow([
                row["task_id"], row["title"], row["source"], row["duration"],
                row["transcript_chars"], row["completed_at"],
                summary.get("overview", "")[:200],
                len(summary.get("bulletPoints", [])),
                len(summary.get("chapters", [])),
            ])
        return output.getvalue()
    else:
        # JSON格式
        results = []
        for row in rows:
            summary = {}
            try:
                summary = json.loads(row["summary_json"]) if row["summary_json"] else {}
            except Exception:
                pass
            results.append({
                "task_id": row["task_id"], "title": row["title"], "source": row["source"],
                "duration": row["duration"], "transcript_chars": row["transcript_chars"],
                "completed_at": row["completed_at"], "summary": summary,
            })
        return json.dumps(results, ensure_ascii=False, indent=2)


# ── Worker 管理 ──

_worker_event = threading.Event()


def _notify_worker():
    """唤醒worker线程。"""
    _worker_event.set()


def start_worker(task_runner):
    """启动worker线程。task_runner(task_id, source, title) 是实际执行函数。"""
    global _worker_thread, _semaphore, MAX_CONCURRENT
    MAX_CONCURRENT = max(1, settings.max_concurrent())
    _semaphore = threading.Semaphore(MAX_CONCURRENT)

    def _worker_loop():
        print("🔄 任务队列Worker已启动")
        while True:
            _worker_event.wait(timeout=5)
            _worker_event.clear()

            slots = 0
            for _ in range(MAX_CONCURRENT):
                if _semaphore.acquire(blocking=False):
                    slots += 1
                else:
                    break
            if slots == 0:
                time.sleep(1)
                continue

            # 按可用槽位原子领取排队任务
            try:
                rows = _claim_queued_tasks(slots)
            except Exception as e:
                for _ in range(slots):
                    _semaphore.release()
                logger.warning("claim queued tasks failed: %s", e)
                time.sleep(1)
                continue
            for _ in range(slots - len(rows)):
                _semaphore.release()

            for row in rows:
                task_id = row["task_id"]
                source = row["source"]
                title = row["title"]

                def _run(t_id=task_id, src=source, ttl=title):
                    try:
                        task_runner(t_id, src, ttl)
                    except Exception as e:
                        tb = traceback.format_exc()
                        print(f"❌ 任务 {t_id} 异常: {e}\n{tb}")
                        _handle_failure(t_id, str(e))
                    finally:
                        _semaphore.release()

                t = threading.Thread(target=_run, daemon=True)
                t.start()

            # 如果没有任务，继续等待
            if not rows:
                time.sleep(1)

    _worker_thread = threading.Thread(target=_worker_loop, daemon=True)
    _worker_thread.start()


def _handle_failure(task_id: str, error: str):
    """处理失败：自动重试或标记失败。"""
    task = get_task(task_id)
    if not task:
        return

    # 错误分类
    error_lower = error.lower()
    if any(kw in error_lower for kw in ["timeout", "timed out", "超时"]):
        error_tag = "timeout"
    elif any(kw in error_lower for kw in ["network", "connection", "dns", "resolve", "http", "ssl"]):
        error_tag = "network_error"
    elif any(kw in error_lower for kw in ["api", "key", "token", "auth", "rate limit", "429", "500", "502", "503"]):
        error_tag = "api_error"
    elif any(kw in error_lower for kw in ["format", "decode", "codec", "parse"]):
        error_tag = "format_error"
    else:
        error_tag = "unknown_error"

    retries = task["retries"]
    if retries < MAX_RETRIES:
        # 自动重试，指数退避
        delay = RETRY_DELAYS[min(retries, len(RETRY_DELAYS) - 1)]
        print(f"⚠️  任务 {task_id} 失败（{error_tag}），{delay}秒后自动重试 ({retries+1}/{MAX_RETRIES})")
        update_task(task_id, stage="retrying", error=error, error_tag=error_tag,
                    message=f"失败，{delay}秒后自动重试 ({retries+1}/{MAX_RETRIES})")
        # 延迟后重新入队
        def _delayed_retry():
            time.sleep(delay)
            conn = _get_conn()
            conn.execute(
                "UPDATE tasks SET stage='queued', message=?, retries=retries+1, progress=0, error='', updated_at=? WHERE task_id=? AND stage='retrying'",
                (f"第{retries+2}次重试中...", time.time(), task_id)
            )
            conn.commit()
            conn.close()
            _notify_worker()
        threading.Thread(target=_delayed_retry, daemon=True).start()
    else:
        mark_failed(task_id, error, error_tag)
        print(f"❌ 任务 {task_id} 最终失败（已重试{MAX_RETRIES}次）: {error[:100]}")


# 初始化
init_db()
