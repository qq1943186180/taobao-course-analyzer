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
    用LLM生成结构化摘要。
    支持单通道和双通道（交替使用两个provider）。
    返回解析后的JSON dict。
    """
    from progress import update_progress

    chunk_target = config.get("chunk_target_chars", 3000)

    # 解析provider配置：支持单通道和双通道
    providers_cfg = config.get("providers", {})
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
        # 单通道模式（向后兼容）
        api_url = config.get("api_url", "")
        api_key = config.get("api_key", "")
        model = config.get("model", "")
        if not api_key:
            raise ValueError("LLM API Key未配置")
        provider_list = [{"name": "default", "api_url": api_url, "api_key": api_key, "model": model}]

    # 如果转写文本较短，直接处理
    if len(transcript) <= chunk_target * 3:
        if task_id:
            update_progress(task_id, "summarizing", 75, "正在AI总结...")
        p = provider_list[0]
        result = _call_llm_with_retry(transcript, title, p["api_url"], p["api_key"], p["model"])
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
        summary = _call_llm_with_retry(chunk, chunk_title, p["api_url"], p["api_key"], p["model"])
        chunk_summaries.append(summary)

    # 合并分块摘要
    if len(chunk_summaries) == 1:
        return chunk_summaries[0]

    if task_id:
        update_progress(task_id, "summarizing", 86, "正在合并分块摘要...")
    print("🔗 合并分块摘要...")
    p = provider_list[0]
    result = _merge_summaries(chunk_summaries, title, p["api_url"], p["api_key"], p["model"], task_id)
    if task_id:
        update_progress(task_id, "summarizing", 90,
                      f"摘要完成 ({len(result.get('bulletPoints', []))}条要点)")
    return result


def _call_llm_with_retry(text: str, title: str, api_url: str, api_key: str, model: str) -> dict:
    """调用LLM API生成摘要（带重试）。"""
    def _do_call():
        return _call_llm(text, title, api_url, api_key, model)
    return _retry_call(_do_call, max_attempts=3, base_delay=5)


def _call_llm(text: str, title: str, api_url: str, api_key: str, model: str) -> dict:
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
        "max_tokens": 4096,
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
                     task_id: str = "") -> dict:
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
            "max_tokens": 4096,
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
