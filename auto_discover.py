#!/usr/bin/env python3
"""自动搜索B站淘宝运营课程并分析。每小时由cron调用。"""
import json, time, sys, glob
from pathlib import Path
import task_queue

PROJECT = Path(__file__).parent
MAX_ANALYZE = 5  # 每轮最多分析5个课程


def get_analyzed_bvids():
    """获取已分析的所有BV号（扫描所有output目录 + SQLite数据库）。"""
    done = set()

    # 1. 扫描所有 output* 目录的 .info.json 文件
    for f in glob.glob(str(PROJECT / "output*" / "*.info.json")):
        try:
            d = json.loads(Path(f).read_text(encoding="utf-8"))
            bv = d.get("bvid", "") or d.get("id", "").split("_")[0]
            if bv:
                done.add(bv)
        except Exception:
            pass

    # 2. 扫描所有 output* 目录的 .md 文件名（提取BV号）
    for f in glob.glob(str(PROJECT / "output*" / "*.md")):
        try:
            name = Path(f).stem
            import re
            match = re.search(r'(BV[0-9A-Za-z]+)', name)
            if match:
                done.add(match.group(1))
        except Exception:
            pass

    # 3. 从 SQLite 数据库读取已分析的任务
    try:
        import sqlite3
        db_path = PROJECT / "tasks.db"
        if db_path.exists():
            conn = sqlite3.connect(str(db_path), timeout=5)
            rows = conn.execute("SELECT source FROM tasks WHERE stage='completed'").fetchall()
            conn.close()
            import re
            for row in rows:
                match = re.search(r'(BV[0-9A-Za-z]+)', row[0] or "")
                if match:
                    done.add(match.group(1))
    except Exception:
        pass

    return done


def search():
    """搜索B站淘宝运营课程。"""
    import urllib.request, urllib.parse
    results = []
    # 多关键词轮换，避免限流（大幅扩展覆盖面）
    keywords = [
        # 核心运营
        "淘宝运营", "电商运营", "淘宝开店", "电商新手", "淘宝教程",
        # 进阶技能
        "淘宝推广", "直通车教程", "淘宝SEO", "淘宝选品", "电商选品",
        "淘宝直播", "网店运营", "淘宝美工", "电商摄影", "淘宝主图",
        # 流量与排名
        "淘宝权重", "淘宝排名", "搜索优化", "淘宝流量", "免费流量",
        # 工具与实操
        "千牛教程", "生意参谋", "淘宝客", "1688货源", "一件代发",
        # 细分品类
        "电商创业", "拼多多运营", "抖音电商", "无货源电商", "跨境电商",
        # 新手向
        "新手开网店", "淘宝新手", "零基础电商", "开店教程", "电商入门",
        # 供应链
        "电商供应链", "选品技巧", "爆款打造", "淘宝测款", "电商定价",
        # 2026新趋势
        "2026电商", "AI电商", "淘宝新规", "电商趋势",
    ]
    for kw in keywords:
        url = f"https://api.bilibili.com/x/web-interface/search/all/v2?keyword={urllib.parse.quote(kw)}"
        try:
            resp = urllib.request.urlopen(
                urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}),
                timeout=10
            )
            data = json.loads(resp.read().decode("utf-8"))
            for item in data.get("data", {}).get("result", []):
                if item.get("result_type") == "video":
                    for v in item.get("data", []):
                        dur = v.get("duration", "0:0").split(":")
                        if len(dur) == 3:
                            mins = int(dur[0]) * 60 + int(dur[1])
                        elif len(dur) == 2:
                            mins = int(dur[0])
                        else:
                            mins = 0
                        bv = v.get("bvid", "")
                        title = v.get("title", "").replace('<em class="keyword">', '').replace('</em>', '')
                        play = v.get("play", 0)
                        if 5 <= mins <= 30 and bv:
                            results.append((bv, mins, title, play))
                # 合集/播放列表支持
                elif item.get("result_type") == "playlist":
                    for pl in item.get("data", []):
                        pl_title = pl.get("title", "").replace('<em class="keyword">', '').replace('</em>', '')
                        pl_bv = pl.get("bvid", "")
                        pl_count = pl.get("video_count", 0) or len(pl.get("videos", []))
                        if pl_bv and pl_count > 1:
                            results.append((pl_bv, 0, f"[合集]{pl_title}({pl_count}集)", pl.get("play", 0)))
        except Exception as e:
            print(f"⚠️ 搜索'{kw}'失败: {e}")
        time.sleep(2)  # 间隔2秒避免限流

    # 去重
    seen = set()
    unique = []
    for item in results:
        if item[0] not in seen:
            seen.add(item[0])
            unique.append(item)

    # 过滤：标题必须包含电商相关关键词
    ecom_keywords = [
        "淘宝", "电商", "网店", "开店", "运营", "选品", "推广", "直播",
        "货源", "1688", "拼多多", "千牛", "直通车", "SEO", "美工",
        "主图", "详情", "权重", "排名", "流量", "爆款", "测款",
        "定价", "供应链", "创业", "上架", "标题优化", "转化",
        "客单价", "退款", "售后", "快递", "发货", "代发",
        "摄影", "拍摄", "剪辑", "视频制作",  # 内容创作相关
        "跨境", "速卖通", "亚马逊", "独立站",
    ]
    filtered = []
    for item in unique:
        title_lower = item[2].lower()
        if any(kw in title_lower for kw in ecom_keywords):
            filtered.append(item)
    
    print(f"🔍 过滤前: {len(unique)}个 → 过滤后: {len(filtered)}个")
    filtered.sort(key=lambda x: -x[3])
    return filtered


def expand_series(bvid: str) -> list:
    """展开B站合集，返回合集内所有视频的BV号列表。"""
    import urllib.request
    try:
        # 先获取视频信息看是否属于合集
        url = f"https://api.bilibili.com/x/web-interface/view?bvid={bvid}"
        resp = urllib.request.urlopen(
            urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}),
            timeout=10
        )
        data = json.loads(resp.read().decode("utf-8"))
        info = data.get("data", {})
        ugc_season = info.get("ugc_season", {})
        if not ugc_season:
            return []  # 不属于合集
        
        episodes = ugc_season.get("sections", [{}])[0].get("episodes", [])
        bvids = []
        for ep in episodes:
            ep_bv = ep.get("bvid", "")
            if ep_bv:
                bvids.append(ep_bv)
        print(f"📂 合集「{ugc_season.get('title', '')}」共{len(bvids)}集")
        return bvids
    except Exception as e:
        print(f"⚠️ 展开合集失败: {e}")
        return []


def main():
    print("🔍 搜索B站课程...")
    done = get_analyzed_bvids()
    print(f"📚 已分析: {len(done)}个")
    courses = search()
    new = [c for c in courses if c[0] not in done]
    print(f"🆕 新课程: {len(new)}个")
    if not new:
        print("✅ 没有新课程")
        return
    analyzed = 0
    for bv, mins, title, play in new[:MAX_ANALYZE * 3]:  # 多取一些以防合集展开
        if analyzed >= MAX_ANALYZE:
            break
        
        # 合集展开：如果是合集标题，先展开获取所有子视频
        if title.startswith("[合集]"):
            sub_bvids = expand_series(bv)
            if sub_bvids:
                # 全部提交，不限制集数
                for sub_bv in sub_bvids:
                    if sub_bv in done or analyzed >= MAX_ANALYZE:
                        continue
                    print(f"📥 [合集] {sub_bv}")
                    result = task_queue.add_task(sub_bv, f"https://www.bilibili.com/video/{sub_bv}", f"[合集]{sub_bv}")
                    if result.get("status") == "queued":
                        analyzed += 1
                        done.add(sub_bv)
                        print(f"✅ {sub_bv} 已提交队列")
                    time.sleep(5)
                continue
        
        print(f"📥 {title[:30]} ({mins}分钟)")
        result = task_queue.add_task(bv, f"https://www.bilibili.com/video/{bv}", title)
        if result.get("status") == "queued":
            analyzed += 1
            done.add(bv)
            print(f"✅ {bv} 已提交队列")
        time.sleep(5)
    print(f"🎉 本轮提交: {analyzed}/{MAX_ANALYZE}")


if __name__ == "__main__":
    main()
