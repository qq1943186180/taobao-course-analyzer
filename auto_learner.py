#!/usr/bin/env python3
"""
🧠 自动学习大脑 — 后台持续发现新课程并自动提交分析
功能：
  1. 定期搜索B站淘宝/电商运营课程
  2. 从已学课程标题中提取关键词，智能扩展搜索范围
  3. 自动去重（已学/已排队的不重复提交）
  4. 队列空闲时自动补充新课程
  5. 每轮搜索间隔自适应（有新课30min，无新课60min）
"""

import json
import time
import re
import sqlite3
import urllib.request
import urllib.parse
import threading
import logging
from pathlib import Path
from collections import Counter

logger = logging.getLogger("auto_learner")

PROJECT = Path(__file__).parent

# ─── 基础搜索关键词（严格限定电商范围）───
BASE_KEYWORDS = [
    "淘宝运营教程", "淘宝开店教程", "电商运营新手",
    "淘宝标题优化", "直通车教程", "淘宝选品",
    "淘宝爆款打造", "电商推广教程", "淘宝SEO",
    "淘宝详情页优化", "电商视觉营销", "淘宝客服技巧",
    "淘宝数据分析", "1688货源选择", "电商创业",
    "淘宝活动报名", "淘宝评价管理", "电商转化率",
    "淘宝主图优化", "电商直播运营", "拼多多运营",
    "淘宝新店运营", "电商付费推广", "引力魔方教程",
    # 2026 时效性关键词：优先发现最新玩法
    "2026淘宝运营", "2026电商运营", "2026淘宝开店",
    "2026直通车", "2026淘宝爆款", "淘宝运营2026最新",
    # 抖音电商博主关键词（2026）
    "2026抖音电商运营", "抖音电商教程2026", "抖音博主淘宝运营",
    "抖音电商选品", "抖音直播带货教程", "抖音小店运营2026",
    "抖音短视频电商", "抖音橱窗带货", "抖音电商新手",
    "抖音博主分享电商", "抖音运营干货", "抖音电商实操",
    "抖音直播间运营", "抖音涨粉变现", "抖音无货源电商",
    "2026抖音带货", "抖音选品技巧", "抖音爆款打造",
    "抖音小店怎么开", "抖音电商起号", "抖音自然流量",
    "抖音千川投放", "抖音电商roi", "抖音商品卡",
]

# ─── 相关性白名单：标题必须包含以下至少一个词才算相关 ───
RELEVANCE_KEYWORDS = {
    "淘宝", "电商", "运营", "开店", "直通车", "选品", "爆款", "标题优化",
    "主图", "详情页", "转化率", "流量", "推广", "SEO", "1688", "拼多多",
    "千牛", "卖家", "店铺", "上架", "发货", "客服", "售后", "评价",
    "访客", "权重", "搜索", "排名", "类目", "属性", "SKU", "定价",
    "测图", "测款", "ROI", "PPC", "人群", "溢价", "关键词", "长尾词",
    "动销", "复购", "私域", "老客", "新客", "优惠券", "满减", "促销",
    "美工", "视觉", "主图视频", "买家秀", "晒图", "竞品", "数据",
    "生意参谋", "活动", "618", "双11", "年货节", "聚划算",
    "一件代发", "无货源", "铺货", "供应链", "货源",
}

DYNAMIC_KEYWORDS_MAX = 10  # 降低动态关键词上限

# ─── 抖音特定创作者（需要持续抓取）───
DOUYIN_CREATORS = [
    {
        "name": "威sir",
        "sec_uid": "",  # 需要从分享链接获取
        "keywords": ["威sir 淘宝运营", "威sir 运营实战", "威sir 2026", "威sir 电商"],
        "douyin_ids": [],  # 已知的抖音视频ID
    },
]


def get_all_known_bvids():
    """获取所有已知BV号（已完成 + 排队中 + 进行中），避免重复提交。"""
    known = set()
    try:
        db_path = PROJECT / "tasks.db"
        if db_path.exists():
            conn = sqlite3.connect(str(db_path), timeout=5)
            rows = conn.execute("SELECT source FROM tasks").fetchall()
            conn.close()
            for row in rows:
                match = re.search(r'(BV[0-9A-Za-z]+)', row[0] or "")
                if match:
                    known.add(match.group(1))
    except Exception as e:
        logger.warning(f"读取已知BV号失败: {e}")

    # 也扫描output目录
    import glob
    for f in glob.glob(str(PROJECT / "output*" / "*.info.json")):
        try:
            d = json.loads(Path(f).read_text(encoding="utf-8"))
            bv = d.get("bvid", "") or d.get("id", "").split("_")[0]
            if bv:
                known.add(bv)
        except Exception:
            pass

    return known


def extract_keywords_from_completed():
    """从已完成课程的标题中提取电商相关的高频关键词，扩展搜索范围。"""
    try:
        db_path = PROJECT / "tasks.db"
        if not db_path.exists():
            return []
        conn = sqlite3.connect(str(db_path), timeout=5)
        rows = conn.execute(
            "SELECT title FROM tasks WHERE stage='completed' AND title IS NOT NULL"
        ).fetchall()
        conn.close()

        # 只提取与电商相关的词组
        word_counts = Counter()
        for row in rows:
            title = row[0] or ""
            # 先检查标题本身是否与电商相关
            if not any(kw in title for kw in ["淘宝", "电商", "运营", "店铺", "卖家"]):
                continue
            title = re.sub(r'[0-9]+|[第集课节部]', '', title)
            words = re.findall(r'[\u4e00-\u9fff]{2,4}', title)
            for w in words:
                # 只保留在白名单中的词
                if w in RELEVANCE_KEYWORDS and len(w) >= 2:
                    word_counts[w] += 1

        # 取出现3次以上的词作为新关键词
        dynamic = [w for w, c in word_counts.most_common(DYNAMIC_KEYWORDS_MAX) if c >= 3]
        logger.info(f"📚 从{len(rows)}个已学课程提取到{len(dynamic)}个电商关键词: {dynamic[:10]}")
        return dynamic
    except Exception as e:
        logger.warning(f"提取扩展关键词失败: {e}")
        return []


def is_relevant(title: str) -> bool:
    """检查视频标题是否与电商运营相关。"""
    if not title:
        return False
    return any(kw in title for kw in RELEVANCE_KEYWORDS)


def search_bilibili(keywords, max_per_keyword=5):
    """搜索B站视频，返回去重后的课程列表。"""
    results = []
    seen = set()

    for kw in keywords:
        url = f"https://api.bilibili.com/x/web-interface/search/all/v2?keyword={urllib.parse.quote(kw)}"
        try:
            resp = urllib.request.urlopen(
                urllib.request.Request(url, headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                    "Referer": "https://www.bilibili.com",
                }),
                timeout=10
            )
            data = json.loads(resp.read().decode("utf-8"))
            count = 0
            for item in data.get("data", {}).get("result", []):
                if item.get("result_type") == "video":
                    for v in item.get("data", []):
                        if count >= max_per_keyword:
                            break
                        bv = v.get("bvid", "")
                        if not bv or bv in seen:
                            continue
                        seen.add(bv)

                        title = v.get("title", "").replace('<em class="keyword">', '').replace('</em>', '')
                        dur = v.get("duration", "0:0").split(":")
                        try:
                            if len(dur) == 3:
                                mins = int(dur[0]) * 60 + int(dur[1])
                            elif len(dur) == 2:
                                mins = int(dur[0])
                            else:
                                mins = 0
                        except ValueError:
                            mins = 0

                        play = v.get("play", 0)
                        if isinstance(play, str):
                            play = int(play) if play.isdigit() else 0

                        # 只要5-45分钟的视频（课程质量更高）
                        if 5 <= mins <= 45 and is_relevant(title):
                            results.append({
                                "bvid": bv,
                                "title": title,
                                "duration_min": mins,
                                "play": play,
                                "keyword": kw,
                            })
                            count += 1
        except Exception as e:
            logger.warning(f"搜索'{kw}'失败: {e}")
        time.sleep(2)  # 防限流

    # 按播放量排序
    results.sort(key=lambda x: -x["play"])
    return results


def search_douyin_creator(creator, known_ids, max_videos=10):
    """搜索抖音创作者的视频（通过B站关键词交叉搜索 + 抖音搜索尝试）。
    
    由于抖音反爬严格，采用两步策略：
    1. 先用创作者名字在B站搜（很多人会搬运/同步）
    2. 尝试抖音web搜索（可能被拦截，降级处理）
    """
    results = []
    seen = set()
    
    # 策略1：在B站搜创作者名字 + 电商关键词
    for kw in creator["keywords"]:
        url = f"https://api.bilibili.com/x/web-interface/search/all/v2?keyword={urllib.parse.quote(kw)}"
        try:
            resp = urllib.request.urlopen(
                urllib.request.Request(url, headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                    "Referer": "https://www.bilibili.com",
                }),
                timeout=10
            )
            data = json.loads(resp.read().decode("utf-8"))
            for item in data.get("data", {}).get("result", []):
                if item.get("result_type") == "video":
                    for v in item.get("data", []):
                        bv = v.get("bvid", "")
                        if not bv or bv in seen:
                            continue
                        seen.add(bv)
                        title = v.get("title", "").replace('<em class="keyword">', "").replace("</em>", "")
                        # 检查标题是否真的与创作者相关
                        if creator["name"] not in title and not any(kw in title for kw in ["威sir", "威SIR"]):
                            continue
                        play = v.get("play", 0)
                        if isinstance(play, str):
                            play = int(play) if play.isdigit() else 0
                        results.append({
                            "bvid": bv,
                            "title": title,
                            "duration_min": 10,  # B站默认
                            "play": play,
                            "keyword": kw,
                            "source": "bilibili",
                            "creator": creator["name"],
                        })
        except Exception as e:
            logger.warning(f"B站搜索'{kw}'失败: {e}")
        time.sleep(2)
    
    # 策略2：尝试抖音web搜索（可能被拦截）
    try:
        search_query = urllib.parse.quote(f"{creator['name']} 淘宝运营")
        douyin_url = f"https://www.douyin.com/search/{search_query}"
        req = urllib.request.Request(douyin_url, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "zh-CN,zh;q=0.9",
        })
        resp = urllib.request.urlopen(req, timeout=15)
        html = resp.read().decode("utf-8", errors="replace")
        
        # 尝试从HTML中提取视频ID
        # 抖音视频URL格式：/video/xxxxx
        video_ids = re.findall(r'/video/(\d+)', html)
        for vid in video_ids[:max_videos]:
            if vid not in seen and vid not in known_ids:
                seen.add(vid)
                results.append({
                    "douyin_id": vid,
                    "title": f"{creator['name']}的抖音视频",
                    "duration_min": 5,
                    "play": 0,
                    "keyword": "douyin_search",
                    "source": "douyin",
                    "creator": creator["name"],
                    "url": f"https://www.douyin.com/video/{vid}",
                })
        logger.info(f"抖音搜索'{creator['name']}': 找到{len(video_ids)}个视频ID")
    except Exception as e:
        logger.warning(f"抖音搜索'{creator['name']}'失败（反爬拦截，正常）: {e}")
    
    return results


def submit_douyin_to_queue(courses):
    """将抖音视频提交到任务队列。"""
    if not courses:
        return 0
    try:
        import task_queue
        submitted = 0
        for c in courses:
            if c.get("source") == "douyin":
                url = c.get("url", f"https://www.douyin.com/video/{c['douyin_id']}")
                task_id = f"douyin_{c['douyin_id']}"
                result = task_queue.add_task(task_id, url, c["title"])
            else:
                # B站视频（通过创作者名字搜到的）
                url = f"https://www.bilibili.com/video/{c['bvid']}"
                result = task_queue.add_task(c["bvid"], url, c["title"])
            if result.get("status") == "queued":
                submitted += 1
        return submitted
    except Exception as e:
        logger.error(f"提交抖音队列失败: {e}")
        return 0


def submit_to_queue(courses):
    """将课程提交到SQLite任务队列。"""
    if not courses:
        return 0
    try:
        import task_queue
        submitted = 0
        for c in courses:
            url = f"https://www.bilibili.com/video/{c['bvid']}"
            result = task_queue.add_task(c["bvid"], url, c["title"])
            if result.get("status") == "queued":
                submitted += 1
        return submitted
    except Exception as e:
        logger.error(f"提交队列失败: {e}")
        return 0


def get_queue_stats():
    """获取队列统计。"""
    try:
        db_path = PROJECT / "tasks.db"
        conn = sqlite3.connect(str(db_path), timeout=5)
        rows = conn.execute("SELECT stage, COUNT(*) FROM tasks GROUP BY stage").fetchall()
        conn.close()
        return dict(rows)
    except Exception:
        return {}


class AutoLearner:
    """后台自动学习引擎。"""

    def __init__(self, check_interval=1800):  # 默认30分钟
        self.check_interval = check_interval
        self.running = False
        self.thread = None
        self.total_discovered = 0
        self.total_submitted = 0
        self.last_run = None
        self.last_stats = {}

    def start(self):
        """启动后台自动学习线程。"""
        if self.running:
            logger.warning("自动学习已在运行")
            return
        self.running = True
        self.thread = threading.Thread(target=self._loop, daemon=True, name="auto-learner")
        self.thread.start()
        logger.info("🧠 自动学习大脑已启动！")

    def stop(self):
        """停止自动学习。"""
        self.running = False
        if self.thread:
            self.thread.join(timeout=5)
        logger.info("🧠 自动学习大脑已停止")

    def _loop(self):
        """主循环：发现 → 提交 → 等待 → 重复。"""
        # 启动后等10秒再开始第一次搜索（让服务先就绪）
        time.sleep(10)

        while self.running:
            try:
                self._run_once()
            except Exception as e:
                logger.error(f"自动学习轮次异常: {e}")

            # 自适应间隔：有新课30min，无新课60min
            interval = self.check_interval if self.last_stats.get("new_found", 0) > 0 else self.check_interval * 2
            logger.info(f"⏰ 下次搜索: {interval // 60}分钟后")

            # 分段sleep，便于快速停止
            for _ in range(interval):
                if not self.running:
                    return
                time.sleep(1)

    def _run_once(self):
        """执行一轮自动发现。"""
        logger.info("=" * 50)
        logger.info("🔍 开始自动搜索新课程...")

        # 1. 获取队列状态
        stats = get_queue_stats()
        queued = stats.get("queued", 0) + stats.get("downloading", 0) + stats.get("transcribing", 0) + stats.get("summarizing", 0)

        # 如果队列中已有10+个待处理，暂不补充
        if queued >= 10:
            logger.info(f"📋 队列中还有{queued}个任务待处理，暂不搜索新课程")
            self.last_stats = {"skipped": True, "queued": queued}
            return

        # 2. 获取已知BV号
        known = get_all_known_bvids()
        logger.info(f"📚 已知课程: {len(known)}个")

        # 3. 构建搜索关键词（基础 + 动态扩展）
        dynamic_kw = extract_keywords_from_completed()
        all_keywords = BASE_KEYWORDS + dynamic_kw

        # 每轮只用5个关键词（随机选，覆盖更广）
        import random
        selected_kw = random.sample(all_keywords, min(5, len(all_keywords)))
        logger.info(f"🔑 本轮搜索关键词: {selected_kw}")

        # 4. 搜索B站
        courses = search_bilibili(selected_kw, max_per_keyword=8)
        logger.info(f"🌐 搜索到{len(courses)}个视频")

        # 5. 过滤已知的
        new_courses = [c for c in courses if c["bvid"] not in known]
        logger.info(f"🆕 新课程: {len(new_courses)}个")

        if not new_courses:
            self.last_stats = {"new_found": 0, "total_searched": len(courses)}
            logger.info("😴 本轮没有发现新课程")
            return

        # 6. 提交到队列（每轮最多5个）
        to_submit = new_courses[:5]
        submitted = submit_to_queue(to_submit)

        self.total_discovered += len(new_courses)
        self.total_submitted += submitted
        self.last_run = time.strftime("%Y-%m-%d %H:%M:%S")
        self.last_stats = {
            "new_found": len(new_courses),
            "submitted": submitted,
            "keywords_used": selected_kw,
            "courses": [c["title"][:30] for c in to_submit],
        }

        logger.info(f"✅ 本轮提交{submitted}个新课程:")
        for c in to_submit:
            logger.info(f"   📥 {c['title'][:40]} ({c['duration_min']}min, ▶{c['play']})")

    def get_status(self):
        """获取自动学习状态（供API调用）。"""
        stats = get_queue_stats()
        return {
            "running": self.running,
            "total_discovered": self.total_discovered,
            "total_submitted": self.total_submitted,
            "last_run": self.last_run,
            "last_stats": self.last_stats,
            "queue_stats": stats,
            "next_run_in": f"{self.check_interval // 60}分钟" if self.running else "未启动",
        }


# ─── 全局实例 ───
learner = AutoLearner()


def start_auto_learner():
    """启动自动学习（供app.py调用）。"""
    learner.start()
    return learner


def get_learner_status():
    """获取状态（供API调用）。"""
    return learner.get_status()
