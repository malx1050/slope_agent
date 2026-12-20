"""SKILL.md 只暴露名字与描述，细节从正文兜底。"""

from core.prompt_loader import render_system_prompt
from core.skill_loader import build_spec, parse_body_meta, parse_skill_md, parse_steps
from execution import SkillSpec

SAMPLE = """# demo_skill

## META
name: demo_skill
desc: 一句话说明

## 调用方式
exec: python skills/demo_skill/run.py
args:
  - project_id:str
  - file_path:str?

## 步骤
### ocr
做 OCR。

### chunk
切分。
"""


def test_meta_only_name_and_desc_plus_body_fallback():
    meta = parse_skill_md(SAMPLE)
    assert meta["name"] == "demo_skill"
    assert meta["desc"] == "一句话说明"
    assert meta["exec"] == "python skills/demo_skill/run.py"
    assert meta["args"] == ["project_id:str", "file_path:str?"]


def test_steps_parsed_from_body():
    assert parse_steps(SAMPLE) == ["ocr", "chunk"]


def test_body_meta_ignores_unrelated_lines():
    meta = parse_body_meta("普通说明\n- 不是参数\n")
    assert meta["args"] == []


def test_prompt_dict_only_name_and_desc():
    spec = SkillSpec(name="demo_skill", desc="一句话说明", exec="python x.py")
    assert spec.to_prompt_dict() == {"name": "demo_skill", "desc": "一句话说明"}


def test_render_prompt_with_skill_list():
    prompt = render_system_prompt("技能：{{skill_list}}", '[{"name": "a", "desc": "b"}]')
    assert '"name": "a"' in prompt


def test_build_spec_keeps_steps_and_body():
    meta = parse_skill_md(SAMPLE)
    spec = build_spec(meta, "demo_skill", 60)
    assert spec.exec == "python skills/demo_skill/run.py"
    assert spec.timeout == 60
