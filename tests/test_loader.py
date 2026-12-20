"""解析与装配测试（SKILL.md / SYSTEM.md）。"""

from pathlib import Path

from core.prompt_loader import render_system_prompt
from core.skill_loader import build_spec, load_skills, parse_skill_md

ROOT = Path(__file__).resolve().parent.parent


def test_parse_skill_md():
    md = """# rule_match

## META
name: rule_match
type: python
exec: python skills/rule_match/run.py
args:
  - slope_no:str
  - hazard_type:str
  - params:object?
desc: 按规则表匹配
enabled: true

## 说明
foo
"""
    meta = parse_skill_md(md)
    assert meta["name"] == "rule_match"
    assert meta["args"] == ["slope_no:str", "hazard_type:str", "params:object?"]


def test_build_spec():
    spec = build_spec(
        {
            "name": "rule_match",
            "exec": "python skills/rule_match/run.py",
            "args": ["slope_no:str", "hazard_type:str", "params:object?"],
            "enabled": "true",
        },
        "rule_match",
        60,
    )
    assert spec.name == "rule_match"
    assert spec.required_arg_count() == 2
    assert spec.args[2].optional is True


def test_load_skills():
    reg, errs = load_skills(ROOT / "skills", 60)
    for name in ("pdf_text_parse", "rule_match"):
        assert name in reg, f"缺少技能 {name}"
    # 这两个已并入 tools.py，不再作为技能存在
    assert "rag_retrieve" not in reg
    assert "chat_memory" not in reg
    # _shared 是共用模块，应被跳过且不报错
    assert not any(e.get("dir") == "_shared" for e in errs)


def test_render_system_prompt():
    out = render_system_prompt("## 可用技能\n{{skill_list}}", "[{}]")
    assert "[{}]" in out
