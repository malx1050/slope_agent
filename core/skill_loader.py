"""SKILL.md 解析、校验与清单生成。

解决：启动时扫描 skills 目录、解析各 SKILL.md 元数据、校验完整性、生成注入提示词的技能清单（对齐方案 §3.3/§3.4）。
边界：只做解析与装配，不做执行。
"""

from __future__ import annotations

import json
from pathlib import Path

from execution import ArgSpec, SkillSpec


def parse_arg(text: str) -> ArgSpec:
    """解析 `name:type` 或 `name:type?` 为 ArgSpec。"""
    text = text.strip()
    optional = text.endswith("?")
    if optional:
        text = text[:-1]
    name, _, type_ = text.partition(":")
    return ArgSpec(name=name.strip(), type=(type_.strip() or "str"), optional=optional)


def parse_body_meta(text: str) -> dict:
    """从正文里兜底解析 exec / args / timeout。

    约定：META 只写 name 与 desc，其余细节写在正文的「调用方式」小节，例如
        exec: python skills/xxx/run.py
        args:
          - project_id:str
    """
    meta: dict = {}
    args: list[str] = []
    in_args = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("exec:"):
            meta["exec"] = stripped.partition(":")[2].strip()
            in_args = False
        elif stripped.startswith("args:"):
            in_args = True
        elif in_args and stripped.startswith("- "):
            args.append(stripped[2:].strip())
        elif stripped.startswith("timeout:"):
            meta["timeout"] = stripped.partition(":")[2].strip()
            in_args = False
        elif in_args and stripped and not stripped.startswith("#"):
            in_args = False
    meta["args"] = args
    return meta


def parse_steps(text: str) -> list[str]:
    """解析正文「## 步骤」下的 ### 小标题，作为可单独调用的子命令。"""
    steps: list[str] = []
    in_steps = False
    for line in text.splitlines():
        if line.startswith("## "):
            in_steps = line.strip().startswith("## 步骤")
            continue
        if in_steps and line.startswith("### "):
            steps.append(line[4:].strip())
    return steps


def parse_skill_md(text: str) -> dict:
    """解析 SKILL.md 的 META 块，返回原始元数据 dict（含 args 列表）。"""
    lines = text.splitlines()
    meta: dict = {}
    args: list[str] = []
    in_meta = False
    for line in lines:
        s = line.rstrip()
        if s.startswith("## META"):
            in_meta = True
            continue
        if in_meta and s.startswith("## ") and not s.startswith("## META"):
            break  # META 块结束
        if not in_meta:
            continue
        stripped = s.strip()
        if stripped.startswith("- "):
            args.append(stripped[2:].strip())
            continue
        if ":" in s:
            key, _, val = s.partition(":")
            meta[key.strip()] = val.strip()
    meta["args"] = args
    body_meta = parse_body_meta(text)
    for key, value in body_meta.items():
        if value and not meta.get(key):
            meta[key] = value
    return meta


def build_spec(meta: dict, directory: str, default_timeout: int) -> SkillSpec:
    timeout = default_timeout
    if meta.get("timeout"):
        try:
            timeout = int(meta["timeout"])
        except ValueError:
            timeout = default_timeout
    enabled = str(meta.get("enabled", "true")).lower() != "false"
    return SkillSpec(
        name=meta.get("name", ""),
        type=meta.get("type", "python"),
        exec=meta.get("exec", ""),
        args=[parse_arg(a) for a in meta.get("args", []) if a],
        desc=meta.get("desc", ""),
        when=meta.get("when", ""),
        output=meta.get("output", ""),
        constraint=meta.get("constraint", ""),
        timeout=timeout,
        enabled=enabled,
        directory=directory,
    )


def load_skills(
    skills_dir: str | Path, default_timeout: int
) -> tuple[dict[str, SkillSpec], list[dict]]:
    """扫描并解析全部技能，返回 (registry, errors)。单份失败跳过并记录，不终止。"""
    registry: dict[str, SkillSpec] = {}
    errors: list[dict] = []
    root = Path(skills_dir)
    if not root.is_dir():
        return registry, [{"error": "skills_dir_missing", "path": str(root)}]

    for sub in sorted(root.iterdir()):
        if not sub.is_dir() or sub.name.startswith("_"):
            continue
        skill_md = sub / "SKILL.md"
        if not skill_md.exists():
            errors.append({"dir": sub.name, "error": "SKILL.md_missing"})
            continue
        text = skill_md.read_text(encoding="utf-8")
        try:
            meta = parse_skill_md(text)
            spec = build_spec(meta, sub.name, default_timeout)
            spec.body = text
            spec.steps = parse_steps(text)
        except Exception as exc:  # noqa: BLE001
            errors.append({"dir": sub.name, "error": f"parse_failed:{exc}"})
            continue

        if not spec.name or spec.name != sub.name:
            errors.append({"dir": sub.name, "error": "name_mismatch"})
            continue
        if not spec.exec:
            errors.append({"dir": sub.name, "error": "exec_missing"})
            continue
        if spec.name in registry:
            errors.append({"dir": sub.name, "error": "duplicate_name"})
            continue
        registry[spec.name] = spec
    return registry, errors


def build_skill_list_json(registry: dict[str, SkillSpec]) -> str:
    """生成注入提示词的压缩技能清单（只留决策字段，对齐方案 §3.5）。"""
    items = [s.to_prompt_dict() for s in registry.values() if s.enabled]
    return json.dumps(items, ensure_ascii=False, indent=2)
