#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""进度追踪模块：SQLite持久化，支持重启恢复。"""

import time
from task_queue import update_task, get_task


def update_progress(task_id: str, stage: str, progress: int, message: str = "",
                    error: str = "", source: str = "", title: str = ""):
    """更新任务进度（写入SQLite）。"""
    kwargs = {"stage": stage, "progress": min(progress, 100), "message": message}
    if error:
        kwargs["error"] = error
    if source:
        kwargs["source"] = source
    if title:
        kwargs["title"] = title
    update_task(task_id, **kwargs)


def mark_failed(task_id: str, error: str, source: str = "", title: str = ""):
    """标记任务失败。"""
    from task_queue import mark_failed as _mark_failed
    _mark_failed(task_id, error)


def can_retry(task_id: str) -> bool:
    """检查是否可以重试。"""
    from task_queue import can_retry as _can_retry
    return _can_retry(task_id)


def increment_retry(task_id: str) -> int:
    """增加重试计数。"""
    task = get_task(task_id)
    if not task:
        return 0
    new_count = task["retries"] + 1
    update_task(task_id, retries=new_count, stage="retrying",
                message=f"第{new_count}次重试中...", progress=0, error="")
    return new_count


def get_progress(task_id: str) -> dict | None:
    """获取任务进度。"""
    return get_task(task_id)


def get_all_progress(cleanup: bool = False) -> dict:
    """获取所有任务进度（兼容旧接口）。"""
    from task_queue import get_all_tasks
    if cleanup:
        cleanup_old_tasks()
    tasks = get_all_tasks()
    return {t["task_id"]: t for t in tasks}


def atomic_update(task_id: str, updates: dict):
    """原子更新任务字段。"""
    update_task(task_id, **updates)


def cleanup_old_tasks(hours: int = 24):
    """删除超过指定小时数的已完成/失败任务。"""
    import sqlite3
    from task_queue import DB_PATH
    cutoff = time.time() - hours * 3600
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    task_ids = [
        row[0] for row in conn.execute(
            "SELECT task_id FROM tasks WHERE stage IN ('completed','failed') AND updated_at < ?",
            (cutoff,),
        ).fetchall()
    ]
    if task_ids:
        placeholders = ",".join("?" for _ in task_ids)
        conn.execute(f"DELETE FROM knowledge_points WHERE task_id IN ({placeholders})", task_ids)
        conn.execute(f"DELETE FROM tasks WHERE task_id IN ({placeholders})", task_ids)
    conn.commit()
    conn.close()


def clear_progress(task_id: str):
    """删除指定任务。"""
    import sqlite3
    from task_queue import DB_PATH
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    conn.execute("DELETE FROM tasks WHERE task_id=?", (task_id,))
    conn.execute("DELETE FROM knowledge_points WHERE task_id=?", (task_id,))
    conn.commit()
    conn.close()
