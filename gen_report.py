#!/usr/bin/env python
# -*- coding: utf-8 -*-
import json

with open(r'C:\Users\19431\workspace\taobao-course-analyzer\all_summaries_27.json', 'r', encoding='utf-8') as f:
    data = json.load(f)

groups = {
    '店铺布局与开店基础': [1, 2, 3, 10, 20],
    '爆款打造与排名': [6, 7, 8],
    '店铺标签与层级': [14, 15, 16, 21, 22, 52, 55],
    '标题优化': [17, 23],
    '产品上架与细节': [19, 25, 26, 74],
    '关键词与定价': [47, 48],
    '平台规则': [51, 70],
    '供应链管理': [66],
    '新手进阶': [73],
}

report = []
report.append('# 108集淘宝运营实操 — 学习笔记（已完成27/81集）')
report.append('')
report.append('> ⚠️ **进度说明**：当前27/81集已完成。剩余54集因ASR服务API Key失效（MiMo和SiliconFlow均返回HTTP 401）无法转写。需更新 .env 中的 ASR_MIMO_KEYS 和 ASR_SILICONFLOW_KEYS 后重试。')
report.append('')
report.append('---')
report.append('')

for group_name, episodes in groups.items():
    available = [ep for ep in episodes if str(ep) in data]
    if not available:
        continue
    report.append(f'## {group_name}')
    report.append('')

    for ep in available:
        d = data[str(ep)]
        summary = d.get('summary', {})
        title = d.get('title', f'P{ep}')

        report.append(f'### 第{ep}集：{title}')
        report.append('')

        if isinstance(summary, dict):
            bp = summary.get('bulletPoints', [])
            if bp:
                report.append('**核心要点：**')
                for b in bp:
                    report.append(f'- {b}')
                report.append('')

            chapters = summary.get('chapters', [])
            if chapters:
                report.append('**章节概览：**')
                for ch in chapters:
                    ch_title = ch.get('title', '')
                    ch_summary = ch.get('summary', '')
                    if ch_summary:
                        report.append(f'- **{ch_title}**：{ch_summary[:200]}')
                    else:
                        report.append(f'- {ch_title}')
                report.append('')

            actions = summary.get('actionItems', [])
            if actions:
                report.append('**行动建议：**')
                for a in actions:
                    report.append(f'- [ ] {a}')
                report.append('')

            terms = summary.get('keyTerms', [])
            if terms:
                report.append('**关键术语：**')
                for t in terms:
                    term = t.get('term', '')
                    defn = t.get('definition', '')
                    report.append(f'- **{term}**：{defn}')
                report.append('')

        report.append('---')
        report.append('')

report.append('')
report.append('## 未完成集数（54集）')
report.append('')
report.append('以下集数因ASR API Key失效未能处理，需更新密钥后重试：')
report.append('')

missing = []
for i in range(1, 82):
    if str(i) not in data:
        missing.append(i)

ranges = []
start = missing[0]
end = start
for m in missing[1:]:
    if m == end + 1:
        end = m
    else:
        ranges.append((start, end))
        start = m
        end = m
ranges.append((start, end))

range_strs = []
for s, e in ranges:
    if s == e:
        range_strs.append(f'第{s}集')
    else:
        range_strs.append(f'第{s}-{e}集')
report.append('、'.join(range_strs))
report.append('')

report.append('---')
report.append('')
report.append('## 文件位置')
report.append('')
report.append('- 每集详细MD和JSON文件：`F:\\taobao-course-output\\` 目录')
report.append('- 已完成集数的输出文件位于：`C:\\Users\\19431\\workspace\\taobao-course-analyzer\\data\\output\\`')
report.append('- 汇总JSON：`C:\\Users\\19431\\workspace\\taobao-course-analyzer\\all_summaries_27.json`')

output = '\n'.join(report)

with open(r'C:\Users\19431\workspace\taobao-course-analyzer\learning_notes_27.md', 'w', encoding='utf-8') as f:
    f.write(output)

print(f'Report: {len(output)} chars, {len(report)} lines')
