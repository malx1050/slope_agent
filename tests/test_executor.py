"""执行层测试：技能调用、参数校验与路径/命令守卫。"""

import pytest

from core.config import get_settings
from core.errors import CommandNotAllowed, PathEscapeError, SkillDisabled, SkillNotFound
from execution import ArgSpec, Executor, SkillSpec, resolve_in_root, validate_command


def _executor() -> Executor:
    settings = get_settings()
    registry = {
        "demo": SkillSpec(
            name="demo",
            exec="python skills/rag_retrieve/run.py",
            args=[ArgSpec("query"), ArgSpec("top_k", optional=True)],
        ),
        "off": SkillSpec(name="off", exec="python x.py", enabled=False),
    }
    return Executor(settings, registry)


def test_unknown_skill_raises():
    with pytest.raises(SkillNotFound):
        _executor().run_skill("nope", [])


def test_disabled_skill_raises():
    with pytest.raises(SkillDisabled):
        _executor().run_skill("off", ["a"])


def test_missing_args_returns_need_input():
    result = _executor().run_skill("demo", [])
    assert result.status == "need_input"
    assert result.data["missing"] == ["query"]


def test_path_within_root(tmp_path):
    target = resolve_in_root(str(tmp_path), "a.txt")
    assert str(target).endswith("a.txt")


def test_path_escape(tmp_path):
    with pytest.raises(PathEscapeError):
        resolve_in_root(str(tmp_path), "../outside.txt")


def test_whitelist_ok():
    validate_command("git status", ["git"])


def test_whitelist_reject():
    with pytest.raises(CommandNotAllowed):
        validate_command("rm -rf /", ["git"])
