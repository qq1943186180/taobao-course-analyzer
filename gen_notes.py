#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Generate structured learning notes from all 81 episode summaries."""

import json
import os
import sys

out_path = os.path.join(os.environ.get("TEMP", "C:/Users/19431/AppData/Local/Temp"), "all_summaries.json")
with open(out_path, "r", encoding="utf-8") as f:
    summaries = json.load(f)

# Parse all summaries
parsed = []
for s in summaries:
    raw = s.get("summary", "")
    try:
        obj = json.loads(raw) if isinstance(raw, str) else raw
    except:
        obj = {}
    parsed.append({
        "p": s["p"],
        "title": s["title"],
        "overview": obj.get("overview", ""),
        "bulletPoints": obj.get("bulletPoints", []),
        "chapters": obj.get("chapters", []),
        "actionItems": obj.get("actionItems", []),
        "keyTerms": obj.get("keyTerms", []),
    })

# Build the notes
notes = []
notes.append("# 淘宝运营全链路 - 81集系统学习笔记")
notes.append("")
notes.append("> 来源: B站【全108集】零基础全套保姆级淘宝运营实操教程")
notes.append("> 分析时间: 2026年6月22日 - 由课程分析器自动生成")
notes.append("> 每集均有详细MD和JSON文件: F:\\taobao-course-output\\")
notes.append("")
notes.append("---")
notes.append("")

# Generate each episode
for ep in parsed:
    notes.append(f"## 第{ep['p']}集 - {ep['title']}")
    notes.append("")

    if ep["overview"]:
        notes.append(f"**概要:** {ep['overview']}")
        notes.append("")

    if ep["bulletPoints"]:
        notes.append("**要点:**")
        for bp in ep["bulletPoints"]:
            if isinstance(bp, str):
                notes.append(f"- {bp}")
            elif isinstance(bp, dict):
                notes.append(f"- {bp.get('text', bp.get('point', str(bp)))}")
        notes.append("")

    if ep["chapters"]:
        notes.append("**章节内容:**")
        for ch in ep["chapters"]:
            if isinstance(ch, dict):
                heading = ch.get("title", ch.get("heading", ""))
                content = ch.get("content", ch.get("text", ""))
                if heading:
                    notes.append(f"- *{heading}*: {content[:200]}")
                else:
                    notes.append(f"- {str(ch)[:200]}")
        notes.append("")

    if ep["keyTerms"]:
        terms_str = ", ".join([t if isinstance(t, str) else t.get("term", "") for t in ep["keyTerms"]])
        notes.append(f"**关键术语:** {terms_str}")
        notes.append("")

    if ep["actionItems"]:
        notes.append("**行动建议:**")
        for ai in ep["actionItems"]:
            if isinstance(ai, str):
                notes.append(f"  - [x] {ai}")
            elif isinstance(ai, dict):
                notes.append(f"  - [x] {ai.get('action', ai.get('text', str(ai)))}")
        notes.append("")

    notes.append("---")
    notes.append("")

# Final summary
notes.append("## 学习路径总结")
notes.append("")
notes.append("### 新手必看 (前10集)")
notes.append("- 开店流程、基础设置、店铺定位")
notes.append("- 理解淘宝流量分配逻辑")
notes.append("")
notes.append("### 核心技能 (11-40集)")
notes.append("- 选品策略与市场分析")
notes.append("- 标题优化与关键词布局")
notes.append("- 主图制作与点击率优化")
notes.append("- 付费推广入门 (直通车/万相台)")
notes.append("")
notes.append("### 进阶运营 (41-65集)")
notes.append("- 数据分析驱动决策")
notes.append("- 推广计划精细化运营")
notes.append("- 人群标签与精准投放")
notes.append("")
notes.append("### 高阶策略 (66-81集)")
notes.append("- 爆款打造全流程")
notes.append("- 新店快速起量策略")
notes.append("- 盈利模型与长期运营")
notes.append("")
notes.append("---")
notes.append("")
notes.append("**详细资料:** F:\\taobao-course-output\\ 下有每集的详细.md和.json文件，包含完整转写文本和结构化总结。")
notes.append("")

# Write to file
output = "\n".join(notes)
out_file = os.path.join(os.environ.get("TEMP", "C:/Users/19431/AppData/Local/Temp"), "taobao_course_notes.md")
with open(out_file, "w", encoding="utf-8") as f:
    f.write(output)

print(f"Generated notes: {len(output)} chars, {len(notes)} lines")
print(f"Saved to: {out_file}")
