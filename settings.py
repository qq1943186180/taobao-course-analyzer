#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Runtime settings for the course analyzer.

Environment variables take precedence over config.json. The legacy config file
is still supported so existing local installs keep working.
"""

from __future__ import annotations

import json
import os
from copy import deepcopy
from pathlib import Path
from typing import Any


BASE_DIR = Path(__file__).resolve().parent

# 持久数据目录：默认与源码同级；打包成 exe 后由启动器设置 COURSE_DATA_DIR
# 指向外部用户数据目录（config.json/.env/数据库都落在这里，而非发布目录或解压临时目录）。
def _resolve_data_dir() -> Path:
    override = os.environ.get("COURSE_DATA_DIR")
    if override:
        d = Path(override).expanduser()
        d.mkdir(parents=True, exist_ok=True)
        return d
    return BASE_DIR


DATA_DIR = _resolve_data_dir()
CONFIG_PATH = DATA_DIR / "config.json"


def _load_dotenv(path: Path | None = None) -> None:
    if path is None:
        path = DATA_DIR / ".env"
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


_load_dotenv()


def _read_config() -> dict[str, Any]:
    if not CONFIG_PATH.exists():
        return {}
    try:
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Invalid config.json: {exc}") from exc


def _split_env(name: str) -> list[str]:
    value = os.environ.get(name, "")
    return [item.strip() for item in value.split(",") if item.strip()]


def _bool_env(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _int_env(name: str, default: int) -> int:
    value = os.environ.get(name)
    if not value:
        return default
    try:
        return int(value)
    except ValueError:
        return default


def load_config() -> dict[str, Any]:
    cfg = deepcopy(_read_config())

    output_dir = os.environ.get("OUTPUT_DIR")
    if output_dir:
        cfg["output_dir"] = output_dir

    llm = cfg.setdefault("llm", {})
    if os.environ.get("LLM_API_URL"):
        llm["api_url"] = os.environ["LLM_API_URL"]
    if os.environ.get("LLM_API_KEY"):
        llm["api_key"] = os.environ["LLM_API_KEY"]
    if os.environ.get("LLM_MODEL"):
        llm["model"] = os.environ["LLM_MODEL"]
    if "chunk_target_chars" in cfg and "chunk_target_chars" not in llm:
        llm["chunk_target_chars"] = cfg["chunk_target_chars"]

    asr = cfg.setdefault("asr", {})
    providers = asr.setdefault("providers", {})
    siliconflow_keys = _split_env("ASR_SILICONFLOW_KEYS")
    if siliconflow_keys:
        providers.setdefault("siliconflow", {})["api_keys"] = siliconflow_keys
    mimo_keys = _split_env("ASR_MIMO_KEYS")
    if mimo_keys:
        providers.setdefault("mimo", {})["api_keys"] = mimo_keys
    minimax_keys = _split_env("ASR_MINIMAX_KEYS")
    if minimax_keys:
        providers.setdefault("minimax", {})["api_keys"] = minimax_keys

    cfg["host"] = os.environ.get("HOST", "127.0.0.1")
    cfg["port"] = _int_env("PORT", 5001)
    cfg["max_concurrent"] = _int_env("MAX_CONCURRENT", int(cfg.get("max_concurrent", 2) or 2))
    cfg["allow_local_files"] = _bool_env("ALLOW_LOCAL_FILES", False)
    cfg["local_video_dirs"] = _split_env("LOCAL_VIDEO_DIRS")
    return cfg


def output_dir() -> Path:
    cfg = load_config()
    return Path(cfg.get("output_dir", str(BASE_DIR / "output"))).expanduser()


def host() -> str:
    return str(load_config().get("host", "127.0.0.1"))


def port() -> int:
    return int(load_config().get("port", 5001))


def max_concurrent() -> int:
    return int(load_config().get("max_concurrent", 2))


def allowed_origins() -> list[str]:
    p = port()
    return [
        f"http://127.0.0.1:{p}",
        f"http://localhost:{p}",
    ]


def allow_local_files() -> bool:
    return bool(load_config().get("allow_local_files", False))


def local_video_dirs() -> list[Path]:
    return [Path(item).expanduser().resolve() for item in load_config().get("local_video_dirs", [])]
