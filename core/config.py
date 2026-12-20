"""运行配置装配（pydantic-settings）。

解决：把 .env 与进程环境变量装配为强类型配置，分模型服务/存储/执行/运行四组（对齐方案 §12.1）。
边界：只做配置装载与默认值，不含业务逻辑。
"""

from __future__ import annotations

import json
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # ===== 模型服务（本地 HTTP）=====
    laya_base_url: str = "http://127.0.0.1:8100/v1"
    laya_api_key: str = "local"
    laya_model: str = "local-laya-rules"
    embed_base_url: str = "http://127.0.0.1:11434/v1"
    embed_model: str = "bge-m3"
    gen_base_url: str = "http://127.0.0.1:11434/v1"
    gen_model: str = "qwen2.5:7b"
    summarize_base_url: str = "http://127.0.0.1:11434/v1"
    summarize_model: str = "qwen2.5:7b"
    summarize_api_key: str = ""
    summarize_enabled: bool = True
    summarize_max_chunks: int = 20
    semantic_min_chars: int = 200
    semantic_max_chars: int = 800
    model_max_retries: int = 2
    model_providers_json: str = "[]"
    user_settings_path: str = "data/settings.json"

    # ===== 本地 OCR / 多模态通道 =====
    ocr_base_url: str = "http://127.0.0.1:8004"
    vlm_base_url: str = "http://127.0.0.1:8005"

    # ===== 存储 =====
    sqlite_path: str = "data/sqlite/slope.db"
    upload_dir: str = "data/uploads"

    # ===== 执行层 =====
    exec_bash_enabled: bool = False
    exec_bash_whitelist: str = "python,python3,ls,du"
    exec_timeout_default: int = 60
    exec_timeout_max: int = 180
    exec_concurrency: int = 2
    upload_workers: int = 2

    # ===== 运行 =====
    max_steps: int = 6
    model_timeout: int = 180
    retrieve_top_k: int = 5
    log_level: str = "INFO"

    @property
    def model_providers(self) -> list[dict]:
        try:
            value = json.loads(self.model_providers_json)
            return value if isinstance(value, list) else []
        except (TypeError, ValueError):
            return []

    @property
    def bash_whitelist(self) -> list[str]:
        return [x.strip() for x in self.exec_bash_whitelist.split(",") if x.strip()]

    @property
    def project_root(self) -> str:
        from pathlib import Path

        # core/config.py -> 项目根
        return str(Path(__file__).resolve().parent.parent)


@lru_cache
def get_settings() -> Settings:
    return Settings()
