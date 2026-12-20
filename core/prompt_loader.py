"""SYSTEM.md 读取与渲染。

解决：启动时读取系统提示词模板，填充技能清单占位符（单占位符，避免多处替换，对齐方案 §3.1）。
边界：只做读取与渲染，不解析技能（见 skill_loader.py）。
"""

from __future__ import annotations

from pathlib import Path

PLACEHOLDER = "{{skill_list}}"


def load_template(path: str | Path) -> str:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"提示词模板缺失：{p}")
    return p.read_text(encoding="utf-8")


def render_system_prompt(template: str, skill_list_json: str) -> str:
    """把技能清单 JSON 片段注入占位符。"""
    if PLACEHOLDER not in template:
        raise ValueError(f"提示词模板缺少占位符 {PLACEHOLDER}")
    return template.replace(PLACEHOLDER, skill_list_json)
