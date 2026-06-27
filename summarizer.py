#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""LLM总结模块：将转写文本生成结构化摘要。支持重试和智能分块。"""

import json
import re
import time
from urllib import request as urllib_request
from urllib.error import HTTPError, URLError


# ── Prompt 模板 ──

SUMMARY_SYSTEM_PROMPT = """你是一名严谨的中文课程内容编辑。你的任务是基于视频转写文本，产出结构化的课程笔记。

要求：
1. 所有内容必须忠实原文，不得编造
2. 输出合法JSON，不要输出JSON以外的文字
3. 重点提炼：操作步骤、数据指标、核心概念、实操技巧、避坑建议
4. 如果是淘宝/电商课程，特别关注：规则要点、流量逻辑、运营策略、工具用法、案例数据"""

SUMMARY_USER_PROMPT = """请阅读下面的视频转写内容，输出JSON对象。

输出格式：
{{
  "title": "简洁准确的中文标题",
  "overview": "3-5句完整概述，包含主题、关键方法、核心结论",
  "bulletPoints": [
    "要点1（28-88字，能独立成为一张知识卡片）",
    "要点2",
    "...（5-8条）"
  ],
  "chapters": [
    {{
      "title": "章节标题（短而具体）",
      "start": 0,
      "summary": "2-3句话说明这节讲了什么、举了什么例子、得出什么结论"
    }}
  ],
  "actionItems": [
    "可执行的操作建议1",
    "可执行的操作建议2"
  ],
  "keyTerms": [
    {{"term": "术语", "explanation": "解释"}}
  ]
}}

强约束：
- bulletPoints优先提炼：操作步骤、数据指标、核心结论、避坑建议
- chapters按内容自然转折切分，不要机械平均
- actionItems提取课程中提到的具体操作方法
- keyTerms提取专业术语和解释
- 不要写"视频讲了""本课程介绍"这类空话
- 保持中文自然、具体、信息密度高

视频标题：{title}

转写内容：
{transcript}"""


# ── 重试装饰器 ──

def _retry_call(fn, max_attempts=3, base_delay=5):
    """带指数退避的重试包装器。"""
    last_error = None
    for attempt in range(max_attempts):
        try:
            return fn()
        except (HTTPError, URLError, TimeoutError, json.JSONDecodeError) as e:
            last_error = e
            if attempt < max_attempts - 1:
                delay = base_delay * (2 ** attempt)
                print(f"⚠️  LLM调用失败（第{attempt+1}次），{delay}秒后重试: {e}")
                time.sleep(delay)
            else:
                print(f"❌ LLM调用最终失败（{max_attempts}次）: {e}")
    raise last_error


# ── 核心函数 ──

def summarize(transcript: str, title: str, config: dict, task_id: str = "") -> dict:
    """
    生成结构化摘要。
    根据配置选择使用LLM或本地总结（不调LLM）。
    """
    from progress import update_progress

    # ══════════════════════════════════════════════════════════
    # 模式选择：LLM 或 本地总结
    # ══════════════════════════════════════════════════════════
    use_llm = config.get("use_llm", True)
    if not use_llm:
        print("📝 使用本地总结（不调LLM）...")
        if task_id:
            update_progress(task_id, "summarizing", 80, "正在生成本地摘要...")
        result = summarize_local(transcript, title)
        if task_id:
            update_progress(task_id, "summarizing", 95,
                          f"本地摘要完成 ({len(result.get('bulletPoints', []))}条要点)")
        return result

    # ══════════════════════════════════════════════════════════
    # LLM 模式（原有逻辑）
    # ══════════════════════════════════════════════════════════
    chunk_target = config.get("chunk_target_chars", 3000)

    # 解析provider配置：支持单通道和双通道
    providers_cfg = config.get("providers", {})
    llm_cfg = config.get("llm", {})  # 顶层llm子配置
    if providers_cfg:
        # 双通道模式
        provider_list = []
        for pname, pcfg in providers_cfg.items():
            api_key = pcfg.get("api_key", "")
            if not api_key and pcfg.get("api_keys"):
                api_key = pcfg["api_keys"][0] if isinstance(pcfg["api_keys"], list) else pcfg["api_keys"]
            if not api_key:
                # 尝试从环境变量读
                import os
                api_key = os.environ.get("MIMO_API_KEY", "") or os.environ.get("SILICONFLOW_API_KEY", "")
            provider_list.append({
                "name": pname,
                "api_url": pcfg.get("api_url", config.get("api_url", "")),
                "api_key": api_key,
                "model": pcfg.get("model", config.get("model", "")),
            })
        # 过滤掉没有key的provider
        provider_list = [p for p in provider_list if p["api_key"]]
        if not provider_list:
            raise ValueError("LLM所有provider的API Key都未配置")
        print(f"📝 LLM双通道模式: {' + '.join(p['name'] for p in provider_list)}")
    else:
        # 单通道模式（向后兼容）—— 先查 llm 子配置，再查顶层
        llm_cfg = config.get("llm", {})
        api_url = llm_cfg.get("api_url", "") or config.get("api_url", "")
        api_key = llm_cfg.get("api_key", "") or config.get("api_key", "")
        model = llm_cfg.get("model", "") or config.get("model", "")
        if not api_key:
            raise ValueError("LLM API Key未配置")
        provider_list = [{"name": "default", "api_url": api_url, "api_key": api_key, "model": model}]

    llm_max_tokens = llm_cfg.get("max_tokens", config.get("max_tokens", 4096))

    # 如果转写文本较短，直接处理
    if len(transcript) <= chunk_target * 3:
        if task_id:
            update_progress(task_id, "summarizing", 75, "正在AI总结...")
        p = provider_list[0]
        result = _call_llm_with_retry(transcript, title, p["api_url"], p["api_key"], p["model"], llm_max_tokens)
        if task_id:
            update_progress(task_id, "summarizing", 90,
                          f"摘要完成 ({len(result.get('bulletPoints', []))}条要点)")
        return result

    # 长文本分块处理（双通道交替）
    print(f"📝 转写文本 {len(transcript)} 字，分块总结中...")
    chunks = _split_text_smart(transcript, chunk_target)
    chunk_summaries = []

    for i, chunk in enumerate(chunks):
        if task_id:
            pct = 75 + int((i / len(chunks)) * 10)  # 75→85
            update_progress(task_id, "summarizing", pct, f"总结分块 {i+1}/{len(chunks)}...")
        # 交替分配provider（双通道核心逻辑）
        p = provider_list[i % len(provider_list)]
        print(f"   总结分块 {i+1}/{len(chunks)} [{p['name']}]...")
        chunk_title = f"{title}（第{i+1}部分）"
        summary = _call_llm_with_retry(chunk, chunk_title, p["api_url"], p["api_key"], p["model"], llm_max_tokens)
        chunk_summaries.append(summary)

    # 合并分块摘要
    if len(chunk_summaries) == 1:
        return chunk_summaries[0]

    if task_id:
        update_progress(task_id, "summarizing", 86, "正在合并分块摘要...")
    print("🔗 合并分块摘要...")
    p = provider_list[0]
    result = _merge_summaries(chunk_summaries, title, p["api_url"], p["api_key"], p["model"], task_id, llm_max_tokens)
    if task_id:
        update_progress(task_id, "summarizing", 90,
                      f"摘要完成 ({len(result.get('bulletPoints', []))}条要点)")
    return result


def _call_llm_with_retry(text: str, title: str, api_url: str, api_key: str, model: str, max_tokens: int = 4096) -> dict:
    """调用LLM API生成摘要（带重试）。"""
    def _do_call():
        return _call_llm(text, title, api_url, api_key, model, max_tokens)
    return _retry_call(_do_call, max_attempts=3, base_delay=5)


def _call_llm(text: str, title: str, api_url: str, api_key: str, model: str, max_tokens: int = 4096) -> dict:
    """调用LLM API生成摘要。"""
    url = f"{api_url.rstrip('/')}/chat/completions"

    user_msg = SUMMARY_USER_PROMPT.format(
        title=title,
        transcript=text[:12000],  # 增加到12000字，充分利用上下文
    )

    payload_dict = {
        "model": model,
        "messages": [
            {"role": "system", "content": SUMMARY_SYSTEM_PROMPT},
            {"role": "user", "content": user_msg},
        ],
        "temperature": 0.3,
        "max_tokens": max_tokens,
    }
    # 如果模型支持json_mode，强制JSON输出
    if "deepseek" in model.lower() or "gpt" in model.lower():
        payload_dict["response_format"] = {"type": "json_object"}
    payload = json.dumps(payload_dict).encode("utf-8")

    req = urllib_request.Request(url, data=payload, headers={
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    })

    try:
        resp = urllib_request.urlopen(req, timeout=180)  # 增加到180秒
        result = json.loads(resp.read().decode("utf-8"))
    except HTTPError as e:
        error_body = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"LLM调用失败 (HTTP {e.code}): {error_body[:300]}")
    except URLError as e:
        raise RuntimeError(f"LLM网络错误: {e.reason}")
    except json.JSONDecodeError:
        raise RuntimeError("LLM返回格式错误（非JSON）")

    content = result["choices"][0]["message"]["content"]
    parsed = _parse_json_response(content)
    if parsed.get("parse_failed"):
        # 不再崩溃，降级使用不完整的结果继续
        import logging
        logging.getLogger("summarizer").warning("LLM返回内容JSON解析失败，使用降级结果")
        parsed["title"] = "摘要解析失败（LLM输出异常）"
        parsed["overview"] = content[:500] if content else "无内容"
    return parsed


def _parse_json_response(content: str) -> dict:
    """从LLM响应中提取JSON。"""
    content = content.strip()
    if content.startswith("```"):
        lines = content.split("\n")
        content = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:])
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", content, re.DOTALL)
        if match:
            try:
                return json.loads(match.group())
            except json.JSONDecodeError:
                pass
    return {
        "title": "摘要解析失败",
        "overview": content[:500],
        "bulletPoints": [],
        "chapters": [],
        "actionItems": [],
        "keyTerms": [],
        "parse_failed": True,
    }


def _split_text_smart(text: str, target_chars: int) -> list[str]:
    """智能分块：按段落边界分割，保证语义完整。
    
    改进点：
    1. 优先按双换行（段落）分割
    2. 其次按句号分割
    3. 确保每块不超过target_chars太多
    4. 相邻块之间有10%重叠，避免上下文丢失
    """
    # 先按段落分
    paragraphs = re.split(r'\n{2,}', text)
    if len(paragraphs) <= 1:
        # 没有明显段落，按单换行分
        paragraphs = text.split("\n")
    
    chunks = []
    current = []
    current_len = 0

    for para in paragraphs:
        para = para.strip()
        if not para:
            continue
        para_len = len(para)
        
        if current_len + para_len > target_chars and current:
            chunks.append("\n".join(current))
            # 保留最后一段的尾部作为下一块的开头（重叠）
            if current and len(current[-1]) > 50:
                overlap = current[-1]
                current = [overlap]
                current_len = len(overlap)
            else:
                current = []
                current_len = 0
        
        current.append(para)
        current_len += para_len

    if current:
        chunks.append("\n".join(current))

    # 如果某块太长（超2倍target），强制按句号再分
    final_chunks = []
    for chunk in chunks:
        if len(chunk) > target_chars * 2:
            sentences = re.split(r'(?<=[。！？\n])', chunk)
            sub_chunk = []
            sub_len = 0
            for sent in sentences:
                if sub_len + len(sent) > target_chars and sub_chunk:
                    final_chunks.append("".join(sub_chunk))
                    sub_chunk = []
                    sub_len = 0
                sub_chunk.append(sent)
                sub_len += len(sent)
            if sub_chunk:
                final_chunks.append("".join(sub_chunk))
        else:
            final_chunks.append(chunk)

    return final_chunks if final_chunks else [text]


def _merge_summaries(summaries: list[dict], title: str,
                     api_url: str, api_key: str, model: str,
                     task_id: str = "", max_tokens: int = 4096) -> dict:
    """合并多个分块摘要为一个完整摘要。"""
    combined_text = "\n\n".join(
        json.dumps(s, ensure_ascii=False, indent=2) for s in summaries
    )

    merge_prompt = f"""请将以下多个分块摘要合并为一个完整的结构化摘要。
要求：
1. 合并重复内容，保留所有独特信息
2. 重新组织章节，确保逻辑连贯
3. bulletPoints合并去重，保留最重要的5-8条
4. 保持JSON格式一致

视频标题：{title}

分块摘要：
{combined_text[:8000]}

输出格式与输入相同。"""

    def _do_merge():
        payload = json.dumps({
            "model": model,
            "messages": [
                {"role": "system", "content": SUMMARY_SYSTEM_PROMPT},
                {"role": "user", "content": merge_prompt},
            ],
            "temperature": 0.3,
            "max_tokens": max_tokens,
        }).encode("utf-8")

        url = f"{api_url.rstrip('/')}/chat/completions"
        req = urllib_request.Request(url, data=payload, headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        })
        resp = urllib_request.urlopen(req, timeout=180)
        result = json.loads(resp.read().decode("utf-8"))
        content = result["choices"][0]["message"]["content"]
        return _parse_json_response(content)

    try:
        return _retry_call(_do_merge, max_attempts=3, base_delay=5)
    except Exception as e:
        print(f"❌ 分块摘要合并失败: {e}")
        if task_id:
            from progress import update_progress
            update_progress(task_id, "summarizing", 90, f"摘要合并失败，使用部分结果: {e}")
        result = summaries[0].copy()
        result["merge_failed"] = True
        return result


# ── 本地总结（不调LLM）──

def summarize_local(transcript: str, title: str) -> dict:
    """
    本地总结：不调LLM，直接从转写文本提取结构化信息。
    使用规则+启发式方法，适合批量处理。
    """
    import re
    from collections import Counter
    
    # 1. 清洗文本
    text = transcript.strip()
    if not text:
        return _empty_summary(title)
    
    # 2. 分句
    sentences = [s.strip() for s in re.split(r'[。！？\n]+', text) if s.strip()]
    
    # 3. 提取要点（bulletPoints）
    bullet_points = _extract_bullet_points(sentences, title)
    
    # 4. 分章节（chapters）
    chapters = _extract_chapters(text, sentences)
    
    # 5. 提取操作建议（actionItems）
    action_items = _extract_action_items(sentences)
    
    # 6. 提取关键词（keyTerms）
    key_terms = _extract_key_terms(text, title)
    
    # 7. 生成概述（overview）
    overview = _generate_overview(sentences, title)
    
    return {
        "title": title,
        "overview": overview,
        "bulletPoints": bullet_points[:8],  # 最多8条
        "chapters": chapters,
        "actionItems": action_items[:5],  # 最多5条
        "keyTerms": key_terms[:10],  # 最多10个
        "local_summary": True  # 标记这是本地生成的
    }


def _extract_bullet_points(sentences: list[str], title: str) -> list[str]:
    """从句子中提取要点。"""
    import re
    
    # 关键词权重
    keyword_weights = {
        # 步骤类
        "首先": 5, "第一": 5, "第一步": 5, "步骤": 4, "流程": 4,
        # 重点类
        "重点": 5, "核心": 5, "关键": 5, "注意": 4, "记住": 4,
        # 数据类
        "元": 3, "万": 3, "小时": 3, "天": 3, "倍": 3,
        # 操作类
        "要": 3, "需要": 3, "应该": 3, "必须": 4, "建议": 3,
        # 结果类
        "因为": 3, "所以": 3, "导致": 3, "影响": 3,
    }
    
    scored = []
    for i, sent in enumerate(sentences):
        score = 0
        # 位置权重：前20%和最后20%的句子更重要
        pos = i / len(sentences) if sentences else 0
        if pos < 0.2 or pos > 0.8:
            score += 2
        
        # 长度权重：中等长度最佳（20-100字）
        length = len(sent)
        if 20 <= length <= 100:
            score += 3
        elif 10 <= length < 20:
            score += 1
        
        # 关键词权重
        for kw, w in keyword_weights.items():
            if kw in sent:
                score += w
        
        # 数字权重（包含具体数据）
        if re.search(r'\d+', sent):
            score += 2
        
        # 去重：相似句子不重复
        sent_lower = sent.lower()
        too_similar = False
        for existing, _ in scored:
            if _similarity(existing.lower(), sent_lower) > 0.7:
                too_similar = True
                break
        
        if not too_similar:
            scored.append((sent, score))
    
    # 按分数排序，取前N条
    scored.sort(key=lambda x: x[1], reverse=True)
    return [s for s, _ in scored[:8]]


def _extract_chapters(text: str, sentences: list[str]) -> list[dict]:
    """从文本中提取章节。尽量按内容转折分段。"""
    import re
    
    chapters = []
    
    # 方法1：按时间标记分章（如果有）
    time_marks = re.findall(r'\[(\d+:\d+)\]', text)
    if len(time_marks) >= 3:
        # 有时间标记，按标记分章
        for i, mark in enumerate(time_marks):
            start_sec = _time_to_seconds(mark)
            # 找这个时间标记附近的句子作为章节标题
            chapter_title = f"章节 {i+1}"
            # 简化：直接用"第N部分"作为标题
            chapters.append({
                "title": f"第{i+1}部分（{mark}）",
                "start": start_sec,
                "summary": f"本部分内容（约{mark}开始）"
            })
        return chapters
    
    # 方法2：按段落分章
    paragraphs = [p.strip() for p in text.split('\n\n') if p.strip()]
    if len(paragraphs) >= 3:
        # 有多个段落，每个段落作为一章
        for i, para in enumerate(paragraphs[:10]):  # 最多10章
            # 用段落前50字作为概述
            summary = para[:100] + ("..." if len(para) > 100 else "")
            chapters.append({
                "title": f"第{i+1}部分",
                "start": i * (len(text) // len(paragraphs)),  # 近似位置
                "summary": summary
            })
        return chapters
    
    # 方法3：按句子数量等分
    chunk_size = max(len(sentences) // 5, 10)  # 分成5章左右
    for i in range(0, len(sentences), chunk_size):
        chunk = sentences[i:i+chunk_size]
        if chunk:
            # 用第一个句子作为章节标题（截断）
            title = chunk[0][:30] + ("..." if len(chunk[0]) > 30 else "")
            summary = "。".join(chunk[:3])[:150]  # 前3句作为概述
            chapters.append({
                "title": title or f"第{i//chunk_size + 1}部分",
                "start": i,
                "summary": summary
            })
    
    return chapters[:10]  # 最多10章


def _extract_action_items(sentences: list[str]) -> list[str]:
    """提取可操作建议。"""
    import re
    
    action_verbs = ["要", "需要", "应该", "必须", "建议", "可以", "打开", 
                   "点击", "选择", "设置", "进入", "找到", "使用", "安装"]
    
    action_items = []
    for sent in sentences:
        # 包含操作动词且长度适中
        if any(verb in sent for verb in action_verbs) and 10 < len(sent) < 80:
            # 去重
            if not any(_similarity(sent.lower(), existing.lower()) > 0.8 
                      for existing in action_items):
                action_items.append(sent)
    
    return action_items[:5]


def _extract_key_terms(text: str, title: str) -> list[dict]:
    """提取关键词。基于词频和领域特定词。"""
    import re
    from collections import Counter
    
    # 领域特定词（电商/小红书相关）
    domain_terms = ["小红书", "无货源", "开店", "选品", "流量", "笔记", "爆款", 
                   "转化", "粉丝", "电商", "运营", "带货", "佣金", "厂家", 
                   "代发", "拼多多", "抖音", "淘宝", "视频", "直播", "私域",
                   "违规", "限流", "权重", "标签", "算法"]
    
    # 统计词频
    term_count = Counter()
    for term in domain_terms:
        count = text.count(term)
        if count > 0:
            term_count[term] = count
    
    # 也统计2-4字高频词（可能是专业术语）
    words = re.findall(r'[\u4e00-\u9fff]{2,4}', text)
    word_count = Counter(words)
    # 过滤掉常见词
    common_words = {"因为", "所以", "但是", "如果", "可以", "需要", "已经", 
                   "这个", "那个", "什么", "怎么", "为什么", "就是"}
    for word, count in word_count.most_common(30):
        if word not in common_words and count >= 2:
            term_count[word] = term_count.get(word, 0) + count
    
    # 转成输出格式
    key_terms = []
    for term, count in term_count.most_common(10):
        # 生成简单解释（从文本中找包含这个词的句子）
        explanation = _find_explanation(text, term)
        key_terms.append({
            "term": term,
            "explanation": explanation or f"出现{count}次，课程重要内容"
        })
    
    return key_terms


def _generate_overview(sentences: list[str], title: str) -> str:
    """生成概述。取前3-5句重要内容拼接。"""
    if not sentences:
        return title
    
    # 取前几句作为概述
    overview_sentences = sentences[:5]
    overview = "。".join(overview_sentences)[:300]
    return overview + ("..." if len(overview) >= 300 else "")


def _empty_summary(title: str) -> dict:
    """返回空摘要模板。"""
    return {
        "title": title,
        "overview": "（转写文本为空，无法生成摘要）",
        "bulletPoints": [],
        "chapters": [],
        "actionItems": [],
        "keyTerms": [],
        "local_summary": True
    }


def _time_to_seconds(time_str: str) -> int:
    """将 MM:SS 或 HH:MM:SS 转为秒。"""
    import re
    match = re.match(r'(?:(\d+):)?(\d+):(\d+)', time_str)
    if match:
        hours = int(match.group(1) or 0)
        minutes = int(match.group(2))
        seconds = int(match.group(3))
        return hours * 3600 + minutes * 60 + seconds
    return 0


def _similarity(s1: str, s2: str) -> float:
    """计算两个字符串的相似度（Jaccard）。"""
    if not s1 or not s2:
        return 0.0
    set1 = set(s1)
    set2 = set(s2)
    intersection = len(set1 & set2)
    union = len(set1 | set2)
    return intersection / union if union > 0 else 0.0


def _find_explanation(text: str, term: str) -> str:
    """在文本中找术语的解释（包含该术语的句子）。"""
    import re
    sentences = re.split(r'[。！？\n]+', text)
    for sent in sentences:
        if term in sent and len(sent) < 100:
            return sent.strip()[:80]
    return ""


