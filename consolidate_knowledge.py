#!/usr/bin/env python3
"""知识点合集整理：将所有分析结果合并为统一的知识库。"""
import json
import glob
import os
from pathlib import Path
from datetime import datetime

PROJECT = Path(__file__).parent
OUTPUT_DIR = PROJECT / "output_auto"
KNOWLEDGE_FILE = PROJECT / "knowledge_base.md"
KNOWLEDGE_JSON = PROJECT / "knowledge_base.json"


def load_all_summaries():
    """加载所有分析结果。"""
    summaries = []
    for f in sorted(glob.glob(str(OUTPUT_DIR / "*.json"))):
        try:
            data = json.loads(Path(f).read_text(encoding="utf-8"))
            if data.get("parse_failed"):
                continue
            data["_source_file"] = Path(f).name
            summaries.append(data)
        except Exception:
            pass
    return summaries


def categorize(summary):
    """根据内容自动分类。"""
    title = summary.get("title", "") + " " + summary.get("overview", "")
    categories = {
        "选品与货源": ["选品", "货源", "1688", "一件代发", "供应链", "进货", "拿货"],
        "标题与SEO": ["标题", "SEO", "搜索优化", "关键词", "排名", "权重"],
        "流量与推广": ["流量", "推广", "直通车", "免费流量", "付费推广", "引力魔方"],
        "主图与视觉": ["主图", "详情页", "美工", "设计", "图片", "摄影", "拍摄"],
        "店铺运营": ["运营", "店铺", "管理", "客服", "售后", "评分", "体验分"],
        "直播与内容": ["直播", "短视频", "内容", "种草", "视频制作"],
        "开店基础": ["开店", "注册", "新手", "入门", "基础", "设置"],
        "数据与工具": ["数据", "生意参谋", "千牛", "工具", "分析"],
        "规则与风控": ["规则", "违规", "处罚", "风控", "安全"],
        "跨境与多平台": ["跨境", "拼多多", "抖音", "速卖通", "亚马逊"],
    }
    scores = {}
    for cat, keywords in categories.items():
        score = sum(1 for kw in keywords if kw in title)
        if score > 0:
            scores[cat] = score
    return max(scores, key=scores.get) if scores else "其他"


def build_knowledge_base():
    """构建知识库。"""
    summaries = load_all_summaries()
    print(f"📚 加载了 {len(summaries)} 个分析结果")
    
    # 按分类组织
    by_category = {}
    all_points = []
    
    for s in summaries:
        cat = categorize(s)
        if cat not in by_category:
            by_category[cat] = []
        by_category[cat].append(s)
        
        for bp in s.get("bulletPoints", []):
            all_points.append({
                "text": bp,
                "category": cat,
                "source": s.get("title", ""),
            })
    
    # 生成Markdown知识库
    lines = [
        "# 🎓 淘宝运营知识库",
        f"\n> 自动生成于 {datetime.now().strftime('%Y-%m-%d %H:%M')} | 共 {len(summaries)} 个课程 | {len(all_points)} 条知识点\n",
    ]
    
    for cat, items in sorted(by_category.items(), key=lambda x: -len(x[1])):
        lines.append(f"\n## 📁 {cat}（{len(items)}个课程）\n")
        
        # 合并该分类下的所有要点
        seen_points = set()
        for s in items:
            title = s.get("title", "未知")
            lines.append(f"\n### {title}\n")
            
            if s.get("overview"):
                lines.append(f"> {s['overview']}\n")
            
            for bp in s.get("bulletPoints", []):
                if bp not in seen_points:
                    seen_points.add(bp)
                    lines.append(f"- {bp}")
            
            for action in s.get("actionItems", []):
                if action not in seen_points:
                    seen_points.add(action)
                    lines.append(f"- 🔧 {action}")
            
            lines.append("")
    
    # 写入
    KNOWLEDGE_FILE.write_text("\n".join(lines), encoding="utf-8")
    print(f"✅ 知识库已生成: {KNOWLEDGE_FILE}")
    
    # JSON版本
    knowledge_json = {
        "generated_at": datetime.now().isoformat(),
        "total_courses": len(summaries),
        "total_points": len(all_points),
        "categories": {},
    }
    for cat, items in by_category.items():
        knowledge_json["categories"][cat] = {
            "course_count": len(items),
            "courses": [
                {
                    "title": s.get("title", ""),
                    "points": s.get("bulletPoints", []),
                    "actions": s.get("actionItems", []),
                    "overview": s.get("overview", ""),
                }
                for s in items
            ],
        }
    
    KNOWLEDGE_JSON.write_text(json.dumps(knowledge_json, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"✅ JSON版已生成: {KNOWLEDGE_JSON}")
    
    # 打印统计
    print(f"\n📊 分类统计:")
    for cat, items in sorted(by_category.items(), key=lambda x: -len(x[1])):
        print(f"  {cat}: {len(items)}个课程")
    
    return len(summaries), len(all_points)


if __name__ == "__main__":
    build_knowledge_base()
