#!/usr/bin/env python
"""生成两组合集的学习报告"""
import json, time, sqlite3, os
from pathlib import Path

OUTPUT_DIR = Path(__file__).parent / "output"
conn = sqlite3.connect(Path(__file__).parent / "tasks.db")

rows = conn.execute(
    "SELECT DISTINCT SUBSTR(task_id, 1, INSTR(task_id||'_', '_') - 1) as bv FROM tasks"
).fetchall()

for (bv,) in rows:
    if not bv or len(bv) < 5:
        continue
    report_path = OUTPUT_DIR / f"学习报告_{bv}.md"
    
    # 获取该合集所有已完成任务
    cur = conn.execute(
        "SELECT * FROM tasks WHERE task_id LIKE ? AND stage='completed' ORDER BY task_id",
        (bv + "_p%",)
    )
    tasks = [dict(zip([d[0] for d in cur.description], row)) for row in cur.fetchall()]
    
    if not tasks:
        print(f"⏭️ {bv}: 无有效任务")
        continue
    
    lines = []
    lines.append(f"# 课程学习报告 ({bv})\n")
    lines.append(f"生成时间: {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
    lines.append(f"总课程数: {len(tasks)}\n")
    lines.append("\n---\n")
    
    total_duration = sum(t.get("duration", 0) or 0 for t in tasks)
    total_chars = sum(t.get("transcript_chars", 0) or 0 for t in tasks)
    lines.append("\n## 📊 学习统计\n")
    lines.append(f'- 总时长: {int(total_duration // 3600)}小时{int((total_duration % 3600) // 60)}分钟\n')
    lines.append(f'- 总转写字数: {total_chars:,} 字\n')
    if tasks:
        lines.append(f'- 平均时长: {int(total_duration // len(tasks) // 60)} 分钟/集\n')
    lines.append("\n---\n")
    
    lines.append("\n## 📚 课程目录\n")
    for i, task in enumerate(tasks, 1):
        title = task.get("title", "未知标题")
        duration = task.get("duration", 0) or 0
        d_str = f"{int(duration // 60)}分{int(duration % 60)}秒" if duration else "未知"
        lines.append(f"{i}. **{title}** ({d_str})\n")
        md_path = task.get("md_path", "")
        if md_path and Path(md_path).exists():
            lines.append(f"   - 📄 `{Path(md_path).name}`\n")
        lines.append("\n")
    
    lines.append("---\n")
    
    # 核心要点
    lines.append("\n## 🎯 核心要点汇总\n")
    all_points = []
    for task in tasks:
        sj = task.get("summary_json", "")
        if sj:
            try:
                s = json.loads(sj)
                for bp in s.get("bulletPoints", []):
                    all_points.append(bp)
            except:
                pass
    
    seen = set()
    unique = []
    for bp in all_points:
        if bp and bp not in seen:
            seen.add(bp)
            unique.append(bp)
    
    if unique:
        for i, pt in enumerate(unique[:50], 1):
            lines.append(f"{i}. {pt}\n")
    else:
        lines.append("(暂无要点数据)\n")
    
    lines.append("\n---\n")
    
    # 关键术语
    lines.append("\n## 📚 关键术语汇总\n")
    all_terms = {}
    for task in tasks:
        sj = task.get("summary_json", "")
        if sj:
            try:
                s = json.loads(sj)
                for kt in s.get("keyTerms", []):
                    term = kt.get("term", "")
                    expl = kt.get("explanation", "")
                    if term and term not in all_terms:
                        all_terms[term] = expl
            except:
                pass
    
    if all_terms:
        for i, (term, expl) in enumerate(list(all_terms.items())[:30], 1):
            lines.append(f"{i}. **{term}**: {expl}\n")
    else:
        lines.append("(暂无术语数据)\n")
    
    with open(report_path, "w", encoding="utf-8") as f:
        f.write("".join(lines))
    
    size_kb = os.path.getsize(report_path) / 1024
    print(f"✅ 报告已生成: {report_path.name} | {len(tasks)}集 | {size_kb:.0f}KB")

conn.close()
print("\n🎉 全部完成！")
