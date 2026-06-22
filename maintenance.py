#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Maintenance utilities for the course analyzer."""

from __future__ import annotations

import argparse
import shutil
import sqlite3
from pathlib import Path

import settings
from task_queue import DB_PATH


MEDIA_EXTS = {".wav", ".mp4", ".m4s", ".m4a", ".part"}


def _size(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    total = 0
    for item in path.rglob("*"):
        if item.is_file():
            total += item.stat().st_size
    return total


def _fmt_bytes(value: int) -> str:
    units = ["B", "KB", "MB", "GB", "TB"]
    size = float(value)
    for unit in units:
        if size < 1024 or unit == units[-1]:
            return f"{size:.1f}{unit}"
        size /= 1024
    return f"{value}B"


def find_orphan_knowledge_points() -> int:
    if not DB_PATH.exists():
        return 0
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    try:
        return conn.execute(
            "SELECT COUNT(*) FROM knowledge_points kp "
            "LEFT JOIN tasks t ON kp.task_id=t.task_id "
            "WHERE t.task_id IS NULL"
        ).fetchone()[0]
    finally:
        conn.close()


def delete_orphan_knowledge_points() -> int:
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    try:
        count = conn.execute(
            "SELECT COUNT(*) FROM knowledge_points kp "
            "LEFT JOIN tasks t ON kp.task_id=t.task_id "
            "WHERE t.task_id IS NULL"
        ).fetchone()[0]
        conn.execute(
            "DELETE FROM knowledge_points WHERE id IN ("
            "SELECT kp.id FROM knowledge_points kp "
            "LEFT JOIN tasks t ON kp.task_id=t.task_id "
            "WHERE t.task_id IS NULL)"
        )
        conn.commit()
        return count
    finally:
        conn.close()


def find_temp_paths(output_dir: Path) -> list[Path]:
    paths: list[Path] = []
    if not output_dir.exists():
        return paths
    for item in output_dir.iterdir():
        if item.is_dir() and (item.name.startswith("chunks_") or item.name == "_tmp"):
            paths.append(item)
        elif item.is_file() and item.suffix.lower() in MEDIA_EXTS:
            paths.append(item)
    return paths


def cleanup(apply: bool) -> int:
    output_dir = settings.output_dir()
    temp_paths = find_temp_paths(output_dir)
    orphan_count = find_orphan_knowledge_points()
    temp_bytes = sum(_size(path) for path in temp_paths)

    mode = "APPLY" if apply else "DRY-RUN"
    print(f"[{mode}] database: {DB_PATH}")
    print(f"[{mode}] output_dir: {output_dir}")
    print(f"[{mode}] orphan knowledge_points: {orphan_count}")
    print(f"[{mode}] temp/media paths: {len(temp_paths)} ({_fmt_bytes(temp_bytes)})")

    for path in sorted(temp_paths, key=lambda p: str(p))[:20]:
        print(f"  - {path} ({_fmt_bytes(_size(path))})")
    if len(temp_paths) > 20:
        print(f"  ... {len(temp_paths) - 20} more")

    if not apply:
        print("No changes made. Re-run with --apply to delete these items.")
        return 0

    deleted_orphans = delete_orphan_knowledge_points() if orphan_count else 0
    for path in temp_paths:
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        else:
            path.unlink(missing_ok=True)
    print(f"Deleted {deleted_orphans} orphan knowledge points and {len(temp_paths)} temp/media paths.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Maintenance tools for taobao-course-analyzer")
    sub = parser.add_subparsers(dest="command", required=True)
    cleanup_parser = sub.add_parser("cleanup", help="Report or remove orphan DB rows and temporary media")
    mode = cleanup_parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Only report what would be removed")
    mode.add_argument("--apply", action="store_true", help="Delete reported items")
    args = parser.parse_args()

    if args.command == "cleanup":
        return cleanup(apply=bool(args.apply))
    parser.error("unknown command")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
