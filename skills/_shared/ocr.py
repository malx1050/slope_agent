"""技能脚本侧 OCR：优先云端多模态 OCR，失败回退本地 RapidOCR。

解决：本地 CPU OCR 约 5–7 秒/页，且对复杂版面识别一般；云端 qwen3.5-ocr 约 2 秒/页。
边界：只做文字识别，不还原版面结构、不解析图片语义。

配置（.env）：
    OCR_PROVIDER=cloud|local   # 默认 cloud
    OCR_MODEL=qwen3.5-ocr
    OCR_BASE_URL / OCR_API_KEY # 缺省复用 CLEAN_* 或 SUMMARIZE_*
"""

from __future__ import annotations

import base64
import os
import sys

_engine = None
_cloud_blocked = False


def _imaas_ocr_config():
    """Read IMAAS PaddleOCR config from data/settings.json when env is empty."""
    import json
    from pathlib import Path
    try:
        cfg = json.loads(Path("data/settings.json").read_text(encoding="utf-8"))
        for m in cfg.get("models") or []:
            name = str(m.get("model") or "")
            if "paddle" in name.lower() or "ocr" in name.lower():
                base = m.get("base_url") or ""
                if base:
                    return base, name, m.get("api_key") or ""
    except Exception:  # noqa: BLE001
        pass
    return "", "", ""


OCR_PROMPT = (
    "识别图片中的全部文字，按从上到下、从左到右的阅读顺序逐行输出。"
    "保留原有的数字、单位、条款号与表格文字；不要翻译、不要总结、不要解释、不要补全。"
)


def _get_engine():
    global _engine
    if _engine is None:
        from rapidocr_onnxruntime import RapidOCR

        _engine = RapidOCR()
    return _engine


def _local_ocr(img_bytes: bytes) -> str:
    engine = _get_engine()
    result, _elapse = engine(img_bytes)
    if not result:
        return ""
    lines = [str(item[1]) for item in result if item and len(item) > 1]
    return "\n".join(lines)


def _cloud_ocr(img_bytes: bytes) -> str | None:
    global _cloud_blocked
    if _cloud_blocked:
        return None
    import httpx

    base = (
        os.environ.get("OCR_BASE_URL")
        or os.environ.get("CLEAN_BASE_URL")
        or os.environ.get("SUMMARIZE_BASE_URL", "")
    ).strip()
    key = (
        os.environ.get("OCR_API_KEY")
        or os.environ.get("CLEAN_API_KEY")
        or os.environ.get("SUMMARIZE_API_KEY", "")
    ).strip()
    model = os.environ.get("OCR_MODEL", "").strip()
    if not base:
        base, cfg_model, cfg_key = _imaas_ocr_config()
        if base:
            model = model or cfg_model
            key = key or cfg_key
    if not model:
        model = "PaddleOCR-VL-1.6" if "ai.si.roadsdata.cn" in base else "qwen3.5-ocr"
    if not base or not model:
        return None

    host = httpx.URL(base).host or ""
    trust_env = host not in {"127.0.0.1", "localhost", "::1", "0.0.0.0"}
    data_uri = "data:image/png;base64," + base64.b64encode(img_bytes).decode()
    try:
        with httpx.Client(timeout=120, trust_env=trust_env) as client:
            resp = client.post(
                f"{base.rstrip('/')}/chat/completions",
                headers={"Authorization": f"Bearer {key}"} if key else {},
                json={
                    "model": model,
                    "messages": [
                        {
                            "role": "user",
                            "content": [
                                {"type": "text", "text": OCR_PROMPT},
                                {"type": "image_url", "image_url": {"url": data_uri}},
                            ],
                        }
                    ],
                    "temperature": 0,
                    "max_tokens": 3000,
                },
            )
            resp.raise_for_status()
            content = resp.json()["choices"][0]["message"].get("content") or ""
            return content.strip()
    except Exception as exc:  # noqa: BLE001
        print(f"[ocr] cloud failed: {type(exc).__name__} {str(exc)[:160]}", file=sys.stderr)
        return None


def ocr_image_bytes(img_bytes: bytes) -> str:
    """对 PNG 字节做 OCR；cloud 失败或为空时回退 local。"""
    if not img_bytes:
        return ""
    provider = os.environ.get("OCR_PROVIDER", "cloud").strip().lower()
    if provider == "cloud":
        text = _cloud_ocr(img_bytes)
        # 云端成功（哪怕是空页）就直接返回；只有调用失败才回退本地，
        # 否则图纸页会被本地 OCR 反复啃，CPU 白烧。
        if text is not None:
            return text
        if os.environ.get("OCR_FALLBACK_LOCAL", "0") != "1":
            return ""
    return _local_ocr(img_bytes)
