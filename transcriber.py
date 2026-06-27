#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""语音转文字模块：支持双通道ASR（SiliconFlow + MiMo），互不限流。"""

import base64
import json
import logging
import os
import re as _re
import struct
import subprocess
import time
import tempfile
import shutil
import threading
import random
from pathlib import Path
from urllib import request as urllib_request
from urllib.error import HTTPError
from progress import update_progress, mark_failed

logger = logging.getLogger(__name__)

# ── 双通道ASR锁：每个provider独立限流 ──
_asr_locks = {
    "mimo": threading.Lock(),
    "minimax": threading.Lock(),
}
_asr_semaphores = {
    "mimo": threading.Semaphore(2),         # MiMo：2并发
    "minimax": threading.Semaphore(3),      # MiniMax M2.5：3并发
}
_asr_key_last_call = {}  # {key: last_call_timestamp}
_ASR_MIN_INTERVAL = 8    # 每个provider内部间隔8秒
_asr_key_index = {"mimo": 0, "minimax": 0}

# 文件锁：支持多进程共享key轮换状态
_KEY_LOCK_FILE = Path(__file__).parent / ".asr_key_lock"


def _load_key_state() -> dict:
    """从文件加载key使用时间戳（多进程共享）。"""
    try:
        if _KEY_LOCK_FILE.exists():
            data = json.loads(_KEY_LOCK_FILE.read_text())
            now = time.time()
            return {k: v for k, v in data.items() if now - v < 60}
    except Exception:
        pass
    return {}


def _save_key_state(state: dict):
    """保存key使用时间戳到文件。"""
    try:
        _KEY_LOCK_FILE.write_text(json.dumps(state))
    except Exception:
        pass


def _get_next_api_key(provider: str, config: dict) -> str:
    """从指定provider的key池中获取下一个可用的API key。"""
    keys = config.get("api_keys", [])
    if not keys:
        return config.get("api_key", "")

    now = time.time()
    file_state = _load_key_state()
    merged = {**_asr_key_last_call, **file_state}
    _asr_key_last_call.update(file_state)

    idx = _asr_key_index.get(provider, 0)
    for _ in range(len(keys)):
        key = keys[idx % len(keys)]
        _asr_key_index[provider] = idx + 1
        idx += 1
        last = merged.get(key, 0)
        if now - last >= _ASR_MIN_INTERVAL:
            return key

    best_key = min(keys, key=lambda k: merged.get(k, 0))
    wait = _ASR_MIN_INTERVAL - (now - merged.get(best_key, 0))
    if wait > 0:
        print(f"   ⏳ [{provider}] 所有key冷却中，等{wait:.1f}秒...")
        time.sleep(wait)
    return best_key


def _mark_key_used(key: str):
    """标记key已被使用（内存+文件双写）。"""
    _asr_key_last_call[key] = time.time()
    _save_key_state(_asr_key_last_call)


def _pick_provider(providers: dict) -> str:
    """随机选一个provider（负载均衡），优先选冷却完毕的。"""
    if not providers:
        raise ValueError("没有可用的ASR provider")

    now = time.time()
    ready = []
    for name, cfg in providers.items():
        keys = cfg.get("api_keys", [cfg.get("api_key", "")])
        for k in keys:
            if now - _asr_key_last_call.get(k, 0) >= _ASR_MIN_INTERVAL:
                ready.append(name)
                break

    if ready:
        return random.choice(ready)
    return random.choice(list(providers.keys()))


def transcribe(audio_path: str, config: dict) -> dict:
    """
    转写音频为文字。支持双通道ASR。
    config 可包含:
      - provider: "siliconflow" | "mimo" | "dual" (默认dual)
      - providers: {"siliconflow": {...}, "mimo": {...}} 双通道配置
      - 或者直接单provider配置
    """
    task_id = _re.sub(r'[\\\\/:*?"<>|]', '_', Path(audio_path).stem)[:80]
    provider = config.get("provider", "dual")

    # 双通道模式
    if provider == "dual" or "providers" in config:
        providers = config.get("providers", {})
        if not providers:
            # 兼容：如果没有providers字段，用当前config作为唯一provider
            return _transcribe_single(audio_path, config, task_id)
        return _transcribe_dual(audio_path, providers, task_id)

    # 单provider模式
    return _transcribe_single(audio_path, config, task_id)


def _transcribe_single(audio_path: str, config: dict, task_id: str) -> dict:
    """单provider转写。"""
    provider = config.get("provider", "siliconflow")
    if provider == "siliconflow":
        if "mimo" in config.get("model", "").lower() or "asr" in config.get("model", "").lower():
            return _transcribe_multimodal(audio_path, config, task_id)
        return _transcribe_siliconflow(audio_path, config, task_id)
    elif provider == "mimo":
        # 用新的_mimo_asr函数（支持api_keys池）
        return _transcribe_mimo_single(audio_path, config, task_id)
    elif provider == "whisper":
        return _transcribe_whisper(audio_path, config, task_id)
    else:
        raise ValueError(f"不支持的ASR提供商: {provider}")


def _call_chunk_with_retries(chunk_path: str, call_fn, label: str, index: int, total: int) -> str:
    """Call ASR for one chunk. Any final chunk failure fails the whole task."""
    last_error: Exception | None = None
    for retry in range(3):
        try:
            if not Path(chunk_path).exists():
                raise RuntimeError(f"分块文件不存在: {chunk_path}")
            result = call_fn(chunk_path)
            text = result.get("text", "").strip()
            if not text:
                raise RuntimeError("ASR返回空文本")
            return text
        except Exception as e:
            last_error = e
            err_str = str(e)
            print(f"   ❌ 分块{index}/{total}失败({retry+1}/3) {label}: {err_str[:100]}")
            if "429" in err_str and retry < 2:
                wait = [10, 30, 60][retry]
                print(f"   ⏳ 限流，等{wait}秒后重试...")
                time.sleep(wait)
            elif retry < 2:
                time.sleep(5)
    raise RuntimeError(f"ASR分块{index}/{total}最终失败 {label}: {last_error}")


def _remove_chunk(chunk_path: str):
    try:
        Path(chunk_path).unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("failed to remove chunk %s: %s", chunk_path, exc)


def _transcribe_mimo_single(audio_path: str, config: dict, task_id: str) -> dict:
    """单MiMo provider转写（支持api_keys池+限流）。"""
    update_progress(task_id, "transcribing", 35, "开始转写...") if task_id else None

    duration = _get_audio_duration(audio_path)
    chunk_duration = config.get("chunk_duration", 120)

    if duration > chunk_duration:
        print(f"📎 音频时长 {duration:.0f}秒，分块处理中...")
        update_progress(task_id, "transcribing", 35, f"正在分块音频（{int(duration/60)}分钟→{int(duration/chunk_duration)+1}块）...") if task_id else None
        chunks = _split_audio(audio_path, chunk_duration)
        total_chunks = len(chunks)
        all_text = []
        for i, chunk_path in enumerate(chunks):
            base_pct = 35 + int((i / total_chunks) * 30)
            print(f"   转写分块 {i+1}/{total_chunks} [mimo]...")
            update_progress(task_id, "transcribing", base_pct, f"转写中 第{i+1}/{total_chunks}块...") if task_id else None
            try:
                all_text.append(_call_chunk_with_retries(
                    chunk_path,
                    lambda p: _call_mimo_asr(p, config, "mimo"),
                    "[mimo]",
                    i + 1,
                    total_chunks,
                ))
            finally:
                _remove_chunk(chunk_path)
        update_progress(task_id, "transcribing", 65, f"转写完成 ({sum(len(t) for t in all_text)}字)") if task_id else None
        return {"text": "\n".join(all_text), "segments": []}

    update_progress(task_id, "transcribing", 45, "正在转写...") if task_id else None
    result = _call_mimo_asr(audio_path, config, "mimo")
    update_progress(task_id, "transcribing", 65, f"转写完成 ({len(result['text'])}字)") if task_id else None
    return result


def _transcribe_dual(audio_path: str, providers: dict, task_id: str) -> dict:
    """双通道转写：长音频分块后，交替分配给两个provider。"""
    update_progress(task_id, "transcribing", 35, "开始转写（双通道）...") if task_id else None

    # 获取音频时长
    duration = _get_audio_duration(audio_path)
    chunk_duration = 120  # 每块2分钟

    if duration <= chunk_duration:
        # 短音频：随机选一个provider
        pname = _pick_provider(providers)
        pcfg = providers[pname]
        print(f"   🎤 使用 {pname} 转写短音频...")
        return _call_provider_asr(audio_path, pcfg, pname, task_id)

    # 长音频：分块后交替分配
    print(f"📎 音频时长 {duration:.0f}秒，双通道分块处理...")
    chunks = _split_audio(audio_path, chunk_duration)
    total_chunks = len(chunks)
    all_text = []
    # 过滤掉没有api_keys的provider
    active_providers = {k: v for k, v in providers.items() if v.get("api_keys")}
    if not active_providers:
        raise ValueError("没有可用的ASR provider（所有provider的api_keys为空）")
    provider_names = list(active_providers.keys())
    if len(provider_names) == 1:
        pname = provider_names[0]
        print(f"   🎤 只有 {pname} 可用，切换为单通道模式")
        pcfg = active_providers[pname]
        pcfg["provider"] = pname  # 确保provider名被传递
        return _transcribe_single(audio_path, pcfg, task_id)

    for i, chunk_path in enumerate(chunks):
        base_pct = 35 + int((i / total_chunks) * 30)
        update_progress(task_id, "transcribing", base_pct, f"转写 {i+1}/{total_chunks}（双通道）...") if task_id else None

        # 交替分配：偶数块给provider[0]，奇数块给provider[1]
        pname = provider_names[i % len(provider_names)]
        pcfg = providers[pname]

        print(f"   转写分块 {i+1}/{total_chunks} [{pname}]...")

        try:
            all_text.append(_call_chunk_with_retries(
                chunk_path,
                lambda p, cfg=pcfg, name=pname: _call_provider_asr(p, cfg, name, task_id),
                f"[{pname}]",
                i + 1,
                total_chunks,
            ))
        finally:
            _remove_chunk(chunk_path)

    text = "\n".join(all_text)
    update_progress(task_id, "transcribing", 65, f"转写完成 ({len(text)}字)") if task_id else None
    return {"text": text, "segments": []}


def _call_provider_asr(audio_path: str, config: dict, provider_name: str, task_id: str = "") -> dict:
    """调用指定provider的ASR。自动识别siliconflow/mimo。"""
    model = config.get("model", "")

    # 识别provider类型
    if "mimo" in model.lower() or "asr" in model.lower() or provider_name in ("mimo", "minimax"):
        return _call_mimo_asr(audio_path, config, provider_name)
    else:
        return _call_siliconflow_asr_single(audio_path, config, provider_name)


def _call_mimo_asr(audio_path: str, config: dict, provider_name: str) -> dict:
    """调用MiMo ASR（多模态接口）。带限流控制。"""
    _asr_semaphores[provider_name].acquire()
    try:
        api_url = config.get("api_url", "https://token-plan-cn.xiaomimimo.com/v1")
        api_key = _get_next_api_key(provider_name, config)
        model = config.get("model", "mimo-v2.5-asr")

        audio_data = Path(audio_path).read_bytes()
        audio_b64 = base64.b64encode(audio_data).decode("utf-8")
        duration = _get_audio_duration(audio_path)

        url = f"{api_url.rstrip('/')}/chat/completions"

        if "asr" in model.lower() or "minimax" in model.lower():
            content = [{
                "type": "input_audio",
                "input_audio": {
                    "data": f"data:audio/wav;base64,{audio_b64}",
                    "format": "wav",
                },
            }]
        else:
            content = [
                {"type": "audio", "audio": {"data": audio_b64, "format": "wav"}},
                {"type": "text", "text": "请将这段音频的内容完整转写为文字。只输出转写文本，不要加任何解释、标题或格式。保持原始语言（中文）。"},
            ]

        payload = json.dumps({
            "model": model,
            "messages": [{"role": "user", "content": content}],
            "temperature": 0.1,
            "max_tokens": 4096,
        }).encode("utf-8")

        req = urllib_request.Request(url, data=payload, headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        })

        try:
            resp = urllib_request.urlopen(req, timeout=600)
            result = json.loads(resp.read().decode("utf-8"))
        except HTTPError as e:
            error_body = e.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"MiMo ASR调用失败 (HTTP {e.code}): {error_body[:300]}")

        _mark_key_used(api_key)
        text = result["choices"][0]["message"]["content"].strip()
        return {"text": text, "segments": [{"start": 0, "end": duration, "text": text}]}
    finally:
        _asr_semaphores[provider_name].release()


def _call_siliconflow_asr_single(audio_path: str, config: dict, provider_name: str) -> dict:
    """调用SiliconFlow标准ASR API。带限流控制。"""
    _asr_semaphores[provider_name].acquire()
    try:
        api_url = config.get("api_url", "https://api.siliconflow.cn/v1")
        api_key = _get_next_api_key(provider_name, config)
        model = config.get("model", "TeleAI/TeleSpeechASR")

        url = f"{api_url.rstrip('/')}/audio/transcriptions"
        boundary = "----WebKitFormBoundary7MA4YWxkTrZu0gW"
        audio_data = Path(audio_path).read_bytes()
        filename = Path(audio_path).name

        body = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="model"\r\n\r\n'
            f"{model}\r\n"
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
            f"Content-Type: audio/wav\r\n\r\n"
        ).encode("utf-8") + audio_data + f"\r\n--{boundary}--\r\n".encode("utf-8")

        req = urllib_request.Request(url, data=body, headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Authorization": f"Bearer {api_key}",
        })

        try:
            resp = urllib_request.urlopen(req, timeout=300)
            result = json.loads(resp.read().decode("utf-8"))
        except HTTPError as e:
            error_body = e.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"SiliconFlow ASR调用失败 (HTTP {e.code}): {error_body[:300]}")

        _mark_key_used(api_key)
        text = result.get("text", "")
        segments = []
        if "segments" in result:
            for seg in result["segments"]:
                segments.append({"start": seg.get("start", 0), "end": seg.get("end", 0), "text": seg.get("text", "")})
        else:
            segments.append({"start": 0, "end": 0, "text": text})
        return {"text": text, "segments": segments}
    finally:
        _asr_semaphores[provider_name].release()


# ── 旧接口兼容 ──

def _transcribe_siliconflow(audio_path: str, config: dict, task_id: str = "") -> dict:
    """使用SiliconFlow API进行语音识别（兼容旧接口）。"""
    update_progress(task_id, "transcribing", 35, "开始转写...") if task_id else None
    api_url = config.get("api_url", "https://api.siliconflow.cn/v1")
    api_key = config.get("api_key", "")
    model = config.get("model", "TeleAI/TeleSpeechASR")
    chunk_duration = config.get("chunk_duration", 1800)

    if not api_key:
        raise ValueError("SiliconFlow API Key未配置")

    duration = _get_audio_duration(audio_path)
    if duration <= chunk_duration:
        result = _call_siliconflow_asr(audio_path, api_url, api_key, model, task_id=task_id)
        if task_id:
            update_progress(task_id, "transcribing", 65, f"转写完成 ({len(result.get('text', ''))}字)")
        return result

    print(f"📎 音频时长 {duration:.0f}秒，分块处理中...")
    chunks = _split_audio(audio_path, chunk_duration)
    all_segments = []
    full_text_parts = []
    offset = 0.0

    for i, chunk_path in enumerate(chunks):
        base_pct = 35 + int((i / len(chunks)) * 30)
        if task_id:
            update_progress(task_id, "transcribing", base_pct, f"转写分块 {i+1}/{len(chunks)}...")
        print(f"   转写分块 {i+1}/{len(chunks)}...")
        result = _call_siliconflow_asr(chunk_path, api_url, api_key, model, task_id=task_id)
        for seg in result.get("segments", []):
            seg["start"] += offset
            seg["end"] += offset
            all_segments.append(seg)
        full_text_parts.append(result.get("text", ""))
        offset += chunk_duration
        try:
            os.unlink(chunk_path)
        except OSError:
            pass

    text = "\n".join(full_text_parts)
    if task_id:
        update_progress(task_id, "transcribing", 65, f"转写完成 ({len(text)}字)")
    return {"text": text, "segments": all_segments}


def _call_siliconflow_asr(audio_path: str, api_url: str, api_key: str, model: str, task_id: str = "") -> dict:
    """调用SiliconFlow ASR API（旧接口兼容）。"""
    url = f"{api_url.rstrip('/')}/audio/transcriptions"
    boundary = "----WebKitFormBoundary7MA4YWxkTrZu0gW"
    audio_data = Path(audio_path).read_bytes()
    filename = Path(audio_path).name

    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="model"\r\n\r\n'
        f"{model}\r\n"
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        f"Content-Type: audio/wav\r\n\r\n"
    ).encode("utf-8") + audio_data + f"\r\n--{boundary}--\r\n".encode("utf-8")

    req = urllib_request.Request(url, data=body, headers={
        "Content-Type": f"multipart/form-data; boundary={boundary}",
        "Authorization": f"Bearer {api_key}",
    })

    try:
        resp = urllib_request.urlopen(req, timeout=300)
        result = json.loads(resp.read().decode("utf-8"))
    except HTTPError as e:
        error_body = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"SiliconFlow ASR调用失败 (HTTP {e.code}): {error_body[:300]}")

    text = result.get("text", "")
    segments = []
    if "segments" in result:
        for seg in result["segments"]:
            segments.append({"start": seg.get("start", 0), "end": seg.get("end", 0), "text": seg.get("text", "")})
    else:
        segments.append({"start": 0, "end": 0, "text": text})
    return {"text": text, "segments": segments}


def _transcribe_multimodal(audio_path: str, config: dict, task_id: str = "") -> dict:
    """使用多模态LLM（如mimo-v2.5-asr）处理音频转文字。兼容旧接口。"""
    update_progress(task_id, "transcribing", 35, "开始转写...") if task_id else None

    api_url = config.get("api_url", "")
    api_key = config.get("api_key", "")
    model = config.get("model", "mimo-v2.5-asr")

    if not api_key:
        raise ValueError("API Key未配置")

    duration = _get_audio_duration(audio_path)
    chunk_duration = config.get("chunk_duration", 120)

    if duration > chunk_duration:
        print(f"📎 音频时长 {duration:.0f}秒，分块处理中...")
        update_progress(task_id, "transcribing", 35, f"正在分块音频（{int(duration/60)}分钟→{int(duration/chunk_duration)+1}块）...") if task_id else None
        chunks = _split_audio(audio_path, chunk_duration)
        total_chunks = len(chunks)
        all_text = []
        for i, chunk_path in enumerate(chunks):
            base_pct = 35 + int((i / total_chunks) * 30)
            print(f"   转写分块 {i+1}/{total_chunks}...")
            update_progress(task_id, "transcribing", base_pct, f"转写中 第{i+1}/{total_chunks}块...") if task_id else None
            try:
                all_text.append(_call_chunk_with_retries(
                    chunk_path,
                    lambda p: _call_multimodal_asr(p, api_url, api_key, model, config=config),
                    "[multimodal]",
                    i + 1,
                    total_chunks,
                ))
            finally:
                _remove_chunk(chunk_path)
        update_progress(task_id, "transcribing", 65, f"转写完成 ({sum(len(t) for t in all_text)}字)") if task_id else None
        return {"text": "\n".join(all_text), "segments": []}

    update_progress(task_id, "transcribing", 45, "正在转写...") if task_id else None
    result = _call_multimodal_asr(audio_path, api_url, api_key, model, config=config)
    update_progress(task_id, "transcribing", 65, f"转写完成 ({len(result['text'])}字)") if task_id else None
    return result


def _call_multimodal_asr(audio_path: str, api_url: str, api_key: str, model: str, config: dict = None) -> dict:
    """调用多模态LLM进行音频转写（旧接口兼容）。"""
    cfg = config or {"api_key": api_key}
    actual_key = _get_next_api_key("mimo", cfg)

    audio_data = Path(audio_path).read_bytes()
    audio_b64 = base64.b64encode(audio_data).decode("utf-8")
    duration = _get_audio_duration(audio_path)

    url = f"{api_url.rstrip('/')}/chat/completions"

    if "asr" in model.lower() or "mimo" in model.lower():
        audio_data_url = f"data:audio/wav;base64,{audio_b64}"
        content = [{"type": "input_audio", "input_audio": {"data": audio_data_url, "format": "wav"}}]
    else:
        content = [
            {"type": "audio", "audio": {"data": audio_b64, "format": "wav"}},
            {"type": "text", "text": "请将这段音频的内容完整转写为文字。只输出转写文本，不要加任何解释、标题或格式。保持原始语言（中文）。"},
        ]

    payload = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": content}],
        "temperature": 0.1,
        "max_tokens": 4096,
    }).encode("utf-8")

    req = urllib_request.Request(url, data=payload, headers={
        "Content-Type": "application/json",
        "Authorization": f"Bearer {actual_key}",
    })

    try:
        resp = urllib_request.urlopen(req, timeout=600)
        result = json.loads(resp.read().decode("utf-8"))
    except HTTPError as e:
        error_body = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"多模态ASR调用失败 (HTTP {e.code}): {error_body[:300]}")

    _mark_key_used(actual_key)
    text = result["choices"][0]["message"]["content"].strip()
    return {"text": text, "segments": [{"start": 0, "end": duration, "text": text}]}


def _transcribe_whisper(audio_path: str, config: dict) -> dict:
    """使用本地Whisper模型进行语音识别（需要GPU）。"""
    try:
        import whisper
    except ImportError:
        raise RuntimeError("Whisper未安装，请运行: pip install openai-whisper")

    model_size = config.get("model", "tiny")
    device = config.get("device", "cpu")
    print(f"🎤 加载Whisper模型 ({model_size})...")
    model = whisper.load_model(model_size, device=device)
    print("🎤 正在转写...")
    result = model.transcribe(audio_path, language="zh")

    segments = []
    for seg in result.get("segments", []):
        segments.append({"start": seg["start"], "end": seg["end"], "text": seg["text"].strip()})
    return {"text": result.get("text", ""), "segments": segments}


def _get_audio_duration(audio_path: str) -> float:
    """获取音频时长（秒）。优先用ffprobe，回退到文件大小估算。"""
    ffprobe = shutil.which("ffprobe") or "ffprobe"
    try:
        result = subprocess.run(
            [ffprobe, "-v", "quiet", "-show_entries", "format=duration", "-of", "csv=p=0", audio_path],
            capture_output=True, text=True, timeout=30,
        )
        dur = float(result.stdout.strip())
        if dur > 0:
            return dur
    except Exception:
        pass
    
    # ffprobe 不可用时，根据WAV文件大小估算（16kHz, 16bit, mono = 32000 bytes/sec）
    try:
        import struct
        with open(audio_path, "rb") as f:
            header = f.read(44)
            if header[:4] == b"RIFF" and header[8:12] == b"WAVE":
                byte_rate = struct.unpack("<I", header[28:32])[0]
                data_size = os.path.getsize(audio_path) - 44
                if byte_rate > 0:
                    return data_size / byte_rate
    except Exception:
        pass
    
    # 最后的估算
    try:
        size = os.path.getsize(audio_path)
        return max(size / 32000, 1.0)  # 默认 16kHz/16bit/mono
    except Exception:
        return 1.0


def _split_audio(audio_path: str, chunk_duration: int) -> list[str]:
    """将长音频按指定时长分割。"""
    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
    duration = _get_audio_duration(audio_path)
    chunks = []
    start = 0
    idx = 0
    tmp_dir = Path(audio_path).parent / f"chunks_{Path(audio_path).stem}"
    tmp_dir.mkdir(exist_ok=True)

    while start < duration:
        chunk_path = tmp_dir / f"chunk_{idx:03d}.wav"
        cmd = [
            ffmpeg, "-y", "-i", audio_path,
            "-ss", str(start), "-t", str(chunk_duration),
            "-acodec", "pcm_s16le", "-ar", "16000", "-ac", "1",
            str(chunk_path),
        ]
        subprocess.run(cmd, capture_output=True, timeout=120)
        if chunk_path.exists() and chunk_path.stat().st_size > 0:
            chunks.append(str(chunk_path))
        start += chunk_duration
        idx += 1

    return chunks
