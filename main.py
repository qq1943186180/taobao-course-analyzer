#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
淘宝课程视频分析器 - CLI工具

用法:
  python main.py <视频URL或本地路径> [--config config.json] [--output output/]
  python main.py video.mp4
  python main.py https://www.bilibili.com/video/BV1xx...
  python main.py video.mp4 --transcript-only   # 只转写不总结
  python main.py video.mp4 --from-transcript transcript.txt  # 从已有转写开始
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path

from downloader import download_video, extract_bvid
from transcriber import transcribe
from summarizer import summarize
from progress import update_progress, clear_progress
import settings


def load_config(config_path: str = "config.json") -> dict:
    """加载配置文件。"""
    if config_path == "config.json":
        return settings.load_config()
    p = Path(config_path)
    if not p.exists():
        print(f"⚠️  配置文件不存在: {config_path}，使用默认配置")
        return {}
    return json.loads(p.read_text(encoding="utf-8"))


def save_markdown(summary: dict, transcript: str, output_path: Path, title: str):
    """将摘要和转写保存为Markdown文件。"""
    lines = []
    lines.append(f"# {summary.get('title', title)}\n")

    # 概览
    if summary.get("overview"):
        lines.append("## 📋 概览\n")
        lines.append(f"{summary['overview']}\n")

    # 要点
    if summary.get("bulletPoints"):
        lines.append("## 🎯 核心要点\n")
        for i, point in enumerate(summary["bulletPoints"], 1):
            lines.append(f"{i}. {point}")
        lines.append("")

    # 章节
    if summary.get("chapters"):
        lines.append("## 📖 章节详情\n")
        for ch in summary["chapters"]:
            start = ch.get("start", 0)
            mins = int(start) // 60
            secs = int(start) % 60
            lines.append(f"### {ch.get('title', '?')} [{mins:02d}:{secs:02d}]\n")
            lines.append(f"{ch.get('summary', '')}\n")

    # 操作建议
    if summary.get("actionItems"):
        lines.append("## ✅ 操作建议\n")
        for item in summary["actionItems"]:
            lines.append(f"- {item}")
        lines.append("")

    # 术语
    if summary.get("keyTerms"):
        lines.append("## 📚 关键术语\n")
        lines.append("| 术语 | 解释 |")
        lines.append("|------|------|")
        for term in summary["keyTerms"]:
            lines.append(f"| {term.get('term', '')} | {term.get('explanation', '')} |")
        lines.append("")

    # 转写全文
    if transcript:
        lines.append("---\n")
        lines.append("## 📝 转写全文\n")
        lines.append(f"<details>\n<summary>点击展开转写文本（{len(transcript)}字）</summary>\n")
        lines.append(transcript)
        lines.append("\n</details>\n")

    output_path.write_text("\n".join(lines), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(
        description="淘宝课程视频分析器 - 将视频转为结构化知识笔记",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("source", help="视频URL（B站/YouTube）或本地文件路径")
    parser.add_argument("--config", default="config.json", help="配置文件路径")
    parser.add_argument("--output", "-o", default=None, help="输出目录")
    parser.add_argument("--transcript-only", action="store_true", help="只转写，不生成摘要")
    parser.add_argument("--from-transcript", default=None, help="从已有转写文件开始")
    parser.add_argument("--title", default=None, help="自定义标题")
    parser.add_argument("--db", default=None, help="独立数据库路径（并行运行时使用）")
    args = parser.parse_args()

    # 并行模式：设置独立DB路径
    if args.db:
        os.environ["COURSE_ANALYZER_DB"] = args.db
        import task_queue as _tq
        _tq.DB_PATH = Path(args.db)
        _tq.init_db()

    # 加载配置
    config = load_config(args.config)
    output_dir = args.output or config.get("output_dir", "output")
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)

    start_time = time.time()
    title = args.title or "课程视频"
    bvid = extract_bvid(args.source)
    task_id = bvid if bvid else _safe_filename(args.source)

    print("=" * 60)
    print("🎓 淘宝课程视频分析器")
    print("=" * 60)

    # Step 1: 获取视频
    if args.from_transcript:
        print(f"📄 从已有转写文件开始: {args.from_transcript}")
        update_progress(task_id, "transcribing", 50, "从已有转写开始")
        transcript_text = Path(args.from_transcript).read_text(encoding="utf-8")
        title = args.title or Path(args.from_transcript).stem
        segments = []
    else:
        print(f"\n📥 Step 1: 获取视频...")
        print(f"   来源: {args.source}")
        update_progress(task_id, "downloading", 5, "正在下载视频...")
        video_info = download_video(args.source, output_dir)
        title = args.title or video_info["title"]
        # 用视频文件名作为统一task_id（与downloader/transcriber一致）
        video_stem = Path(video_info["video_path"]).stem
        task_id = video_stem
        print(f"   ✅ 标题: {title}")
        print(f"   ✅ 时长: {video_info['duration']:.0f}秒 ({video_info['duration']/60:.1f}分钟)")

        # Step 2: 语音转文字（transcriber内部会自己上报进度）
        print(f"\n🎤 Step 2: 语音转文字...")
        asr_config = config.get("asr", {})
        transcribe_result = transcribe(video_info["audio_path"], asr_config)
        transcript_text = transcribe_result["text"]
        segments = transcribe_result.get("segments", [])
        print(f"   ✅ 转写完成: {len(transcript_text)}字")

        # 保存转写结果
        transcript_path = output_path / f"{_safe_filename(title)}_转写.txt"
        transcript_path.write_text(transcript_text, encoding="utf-8")
        print(f"   ✅ 转写已保存: {transcript_path}")

    if args.transcript_only:
        update_progress(task_id, "completed", 100, "转写完成")
        print(f"\n⏱️  总耗时: {time.time() - start_time:.1f}秒")
        return

    # Step 3: LLM总结
    print(f"\n📝 Step 3: AI总结...")
    update_progress(task_id, "summarizing", 70, "正在AI总结...")
    llm_config = config.get("llm", {})
    summary = summarize(transcript_text, title, llm_config, task_id=task_id)
    update_progress(task_id, "summarizing", 85, "摘要生成完成")
    print(f"   ✅ 摘要生成完成")

    # Step 4: 保存结果
    print(f"\n💾 Step 4: 保存结果...")
    update_progress(task_id, "saving", 90, "正在保存结果...")
    safe_name = _safe_filename(summary.get("title", title))

    # 保存Markdown笔记
    md_path = output_path / f"{safe_name}.md"
    save_markdown(summary, transcript_text, md_path, title)
    print(f"   ✅ 笔记: {md_path}")

    # 保存JSON
    json_path = output_path / f"{safe_name}.json"
    json_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"   ✅ JSON: {json_path}")

    update_progress(task_id, "completed", 100, f"完成！{len(summary.get('bulletPoints', []))}条要点")

    elapsed = time.time() - start_time
    print(f"\n{'=' * 60}")
    print(f"🎉 完成！总耗时: {elapsed:.1f}秒")
    print(f"   标题: {summary.get('title', title)}")
    print(f"   要点: {len(summary.get('bulletPoints', []))}条")
    print(f"   章节: {len(summary.get('chapters', []))}节")
    print(f"   操作建议: {len(summary.get('actionItems', []))}条")
    print(f"{'=' * 60}")


def _safe_filename(name: str) -> str:
    """生成安全的文件名。"""
    import re
    safe = re.sub(r'[\\/:*?"<>|]', '_', name).strip()
    return safe[:80] or "output"


if __name__ == "__main__":
    main()
