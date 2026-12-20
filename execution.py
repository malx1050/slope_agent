"""执行层：技能规格、执行结果、路径与命令守卫、子进程执行。

解决：把技能调用翻译成子进程，负责参数校验、超时、取消与结果回收。
边界：不做业务判断、不碰业务表；工具语义在 tools.py。
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from core.errors import (
    CommandNotAllowed,
    PathEscapeError,
    SkillDisabled,
    SkillNotFound,
)

# ---------------------------------------------------------------- 结果结构

STATUS_OK = "ok"
STATUS_NEED_INPUT = "need_input"
STATUS_FAILED = "failed"


@dataclass
class ExecResult:
    status: str = STATUS_OK
    exit_code: int = 0
    data: dict = field(default_factory=dict)
    stderr_digest: str = ""
    cost_ms: int = 0

    @property
    def ok(self) -> bool:
        return self.status == STATUS_OK

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "exit_code": self.exit_code,
            "data": self.data,
            "stderr_digest": self.stderr_digest,
            "cost_ms": self.cost_ms,
        }

# ---------------------------------------------------------------- 技能规格

@dataclass
class ArgSpec:
    name: str
    type: str = "str"  # str / int / float / object / bool
    optional: bool = False

    def describe(self) -> str:
        suffix = "?" if self.optional else ""
        return f"{self.name}:{self.type}{suffix}"


@dataclass
class SkillSpec:
    name: str
    type: str = "python"  # python / bash
    exec: str = ""  # 命令模板，相对项目根
    args: list[ArgSpec] = field(default_factory=list)
    desc: str = ""
    when: str = ""
    output: str = ""
    constraint: str = ""
    timeout: int | None = None
    enabled: bool = True
    directory: str = ""  # skills/<name>
    body: str = ""  # SKILL.md 正文：调用步骤与细节，由 skill_guide 提供给模型
    steps: list[str] = field(default_factory=list)  # 可单独调用的步骤名

    def required_arg_count(self) -> int:
        return sum(1 for a in self.args if not a.optional)

    def to_prompt_dict(self) -> dict:
        """注入系统提示词的压缩形态（对齐方案 §3.5，只留决策必需字段）。"""
        # 只给模型「名字 + 一句描述」，细节在 skill_guide 里按需取
        return {"name": self.name, "desc": self.desc}

# ---------------------------------------------------------------- 路径与命令守卫

def resolve_in_root(project_root: str | Path, script_path: str) -> Path:
    """把脚本路径解析到项目根内的真实路径，越界抛出 PathEscapeError。

    符号链接先解析再判断，含上级目录引用的路径直接拒绝。
    """
    root = Path(project_root).resolve()
    p = (root / script_path).resolve()
    if not p.is_relative_to(root):
        raise PathEscapeError(f"脚本路径越界：{script_path}")
    return p


def validate_command(command: str, whitelist: list[str]) -> bool:
    """命令首词必须精确命中白名单，未命中拒绝（不做模糊匹配）。"""
    if not whitelist:
        return False
    first = command.strip().split()[0] if command.strip() else ""
    if first not in whitelist:
        raise CommandNotAllowed(f"命令未命中白名单：{first}")
    return True

# ---------------------------------------------------------------- 执行器

# 不向技能子进程透传的敏感变量（密钥类）
_SENSITIVE = ("API_KEY", "TOKEN", "SECRET", "PASSWORD", "PASSWD")


class Executor:
    def __init__(self, settings, registry: dict[str, SkillSpec]):
        self.settings = settings
        self.registry = registry

    # ===== 对外：按技能名执行 =====
    def list_skills(self) -> list[dict]:
        return [
            {"name": s.name, "desc": s.desc, "when": s.when, "enabled": s.enabled}
            for s in self.registry.values()
            if s.enabled
        ]

    def run_skill(self, name: str, args: list[str], env_extra: dict | None = None) -> ExecResult:
        spec = self.registry.get(name)
        if spec is None:
            raise SkillNotFound(f"技能不存在：{name}")
        if not spec.enabled:
            raise SkillDisabled(f"技能未启用：{name}")

        required = spec.required_arg_count()
        if len(args) < required:
            missing = [a.name for a in spec.args if not a.optional][len(args) :]
            return ExecResult(status=STATUS_NEED_INPUT, exit_code=2, data={"missing": missing})

        cmd = self._build_command(spec.exec, args)
        timeout = spec.timeout or self.settings.exec_timeout_default
        return self._run(cmd, timeout, env_extra)

    def run_skill_step(self, name: str, args: list[str], env_extra: dict | None = None) -> ExecResult:
        """按子命令运行技能（如 pdf_outline ocr），不套用技能声明的固定参数。"""
        spec = self.registry.get(name)
        if spec is None:
            raise SkillNotFound(f"技能不存在：{name}")
        if not spec.enabled:
            raise SkillDisabled(f"技能未启用：{name}")
        cmd = self._build_command(spec.exec, args)
        timeout = spec.timeout or self.settings.exec_timeout_default
        return self._run(cmd, timeout, env_extra)

    # ===== 对外：受控的 python / bash =====
    def run_python(self, script: str, args: list[str] | None = None) -> ExecResult:

        resolve_in_root(self.settings.project_root, script)
        return self._run(
            [sys.executable, script, *(args or [])], self.settings.exec_timeout_default
        )

    def run_bash(self, command: str) -> ExecResult:
        if not self.settings.exec_bash_enabled:
            raise CommandNotAllowed("use bash 默认关闭")

        validate_command(command, self.settings.bash_whitelist)
        return self._run(shlex.split(command), self.settings.exec_timeout_default)

    # ===== 内部 =====
    def _build_command(self, exec_template: str, args: list[str]) -> list[str]:
        parts = shlex.split(exec_template)
        if parts and parts[0] in ("python", "python3"):
            parts[0] = sys.executable
        return parts + args

    def _child_env(self) -> dict:
        s = self.settings
        # 继承系统环境（SystemRoot/TEMP/代理等，Windows 下缺省会挂起子进程），只剔除密钥类变量
        env = {
            k: v for k, v in os.environ.items() if not any(m in k.upper() for m in _SENSITIVE)
        }
        env["PYTHONIOENCODING"] = "utf-8"
        # 本地模型服务必须绕过系统代理，否则 httpx 会走代理并长时间挂起
        env["NO_PROXY"] = "127.0.0.1,localhost"
        env["no_proxy"] = "127.0.0.1,localhost"
        env.update(
            {
                "SQLITE_PATH": s.sqlite_path,
                "UPLOAD_DIR": s.upload_dir,
                "EMBED_BASE_URL": s.embed_base_url,
                "EMBED_MODEL": s.embed_model,
                "GEN_BASE_URL": s.gen_base_url,
                "GEN_MODEL": s.gen_model,
                "OCR_BASE_URL": s.ocr_base_url,
                "VLM_BASE_URL": s.vlm_base_url,
                "RETRIEVE_TOP_K": str(s.retrieve_top_k),
                "SUMMARIZE_BASE_URL": s.summarize_base_url,
                "SUMMARIZE_MODEL": s.summarize_model,
                "SUMMARIZE_API_KEY": s.summarize_api_key,
                "SUMMARIZE_ENABLED": "1" if s.summarize_enabled else "0",
                "SUMMARIZE_MAX_CHUNKS": str(s.summarize_max_chunks),
                "SEMANTIC_MIN_CHARS": str(s.semantic_min_chars),
                "SEMANTIC_MAX_CHARS": str(s.semantic_max_chars),
            }
        )
        return env

    def _run(self, cmd: list[str], timeout: int, env_extra: dict | None = None) -> ExecResult:
        start = time.monotonic()
        try:
            proc = subprocess.run(
                cmd,
                cwd=self.settings.project_root,
                env={**self._child_env(), **(env_extra or {})},
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            cost = int((time.monotonic() - start) * 1000)
            return ExecResult(
                status=STATUS_FAILED,
                exit_code=-1,
                data={"error": "timeout"},
                stderr_digest="timeout",
                cost_ms=cost,
            )
        cost = int((time.monotonic() - start) * 1000)

        stdout = (proc.stdout or "").strip()
        stderr = (proc.stderr or "").strip()

        # 标准输出必须是一份 JSON
        try:
            payload = json.loads(stdout)
        except Exception:
            return ExecResult(
                status=STATUS_FAILED,
                exit_code=proc.returncode,
                data={"error": "bad_json_stdout", "stdout": stdout[:500]},
                stderr_digest=stderr[:500],
                cost_ms=cost,
            )

        return ExecResult(
            status=payload.get("status", STATUS_OK),
            exit_code=int(payload.get("exit_code", proc.returncode)),
            data=payload.get("data") or {},
            stderr_digest=payload.get("stderr_digest", stderr[:500]),
            cost_ms=int(payload.get("cost_ms", cost)),
        )
