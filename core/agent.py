"""ReAct 编排：Thought → Action → Observation 循环。

职责只有三件：想（调模型选工具）、做（tools.dispatch）、收（组装并落库）。
落库与健康检查在 core/runtime.py，工具语义在 tools.py，重活都在 skills/。
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

from core import memory, runtime
from core.clients import ChatClient
from core.errors import DecisionUnavailable
from core.prompt_loader import load_template, render_system_prompt
from core.skill_loader import build_skill_list_json, load_skills
from execution import Executor
from tools import TOOLS, compose_answer, dispatch


class ToolContext:
    """工具执行依赖；另带一个线程内的任务号（上传解析用）。"""

    def __init__(self, settings, executor, session_factory):
        import threading

        self.settings = settings
        self.executor = executor
        self.session_factory = session_factory
        self._local = threading.local()

    def set_task(self, task_id: str | None) -> None:
        self._local.task_id = task_id

    @property
    def task_id(self) -> str | None:
        return getattr(self._local, "task_id", None)


class Agent:
    def __init__(
        self,
        settings,
        engine,
        session_factory,
        vec_loaded: bool,
        skills_dir: str = "skills",
        prompts_dir: str = "prompts",
        user_settings=None,
    ):
        self.settings = settings
        self.engine = engine
        self.session_factory = session_factory
        self.vec_loaded = vec_loaded
        self.user_settings = user_settings

        self.registry, self.load_errors = load_skills(skills_dir, settings.exec_timeout_default)
        template = load_template(Path(prompts_dir) / "SYSTEM.md")
        self.system_prompt = render_system_prompt(template, build_skill_list_json(self.registry))
        self.executor = Executor(settings, self.registry)
        self.ctx = ToolContext(settings, self.executor, session_factory)
        self.decider_client = self._build_client("laya")

    # ---------- 模型 ----------
    def model_config(self, role: str) -> dict:
        s = self.settings
        base_url, api_key, model = {
            "laya": (s.laya_base_url, s.laya_api_key, s.laya_model),
            "embed": (s.embed_base_url, "", s.embed_model),
            "gen": (s.gen_base_url, "", s.gen_model),
        }[role]
        if self.user_settings is not None:
            cfg = self.user_settings.model_config(role)
            base_url = cfg.get("base_url") or base_url
            model = cfg.get("model") or model
            api_key = cfg.get("api_key") or api_key
        return {"base_url": base_url, "api_key": api_key, "model": model}

    def _build_client(self, role: str) -> ChatClient:
        cfg = self.model_config(role)
        return ChatClient(
            cfg["base_url"],
            cfg["api_key"],
            cfg["model"],
            self.settings.model_timeout,
            self.settings.model_max_retries,
        )

    def reload_models(self) -> dict:
        old = getattr(self, "decider_client", None)
        try:
            if old is not None:
                old.close()
        except Exception:  # noqa: BLE001
            pass
        self.decider_client = self._build_client("laya")
        cfg = self.model_config("laya")
        return {"model": cfg["model"], "base_url": cfg["base_url"]}

    # ---------- ReAct ----------
    def run(self, session_id: str, question: str, trace_id: str | None = None) -> dict:
        payload = None
        for event in self.run_stream(session_id, question, trace_id):
            if event["event"] == "answer":
                payload = event["data"]
        return payload or {
            "session_id": session_id,
            "answer": {"conclusion": "没有得到答复", "evidence": [], "notes": "", "trace_id": ""},
            "image_path": None,
        }

    def run_stream(self, session_id: str, question: str, trace_id: str | None = None):
        """Thought（模型选工具）→ Action（执行）→ Observation（回填），直到收尾。"""
        trace_id = trace_id or f"t_{session_id}_{uuid.uuid4().hex[:8]}"
        history = memory.build_history(self.session_factory, session_id)
        runtime.save_message(self.session_factory, session_id, "user", question, trace_id)
        yield {"event": "start", "data": {"trace_id": trace_id}}

        messages: list[dict] = [
            {"role": "system", "content": self.system_prompt},
            *history,
            {"role": "user", "content": question},
        ]
        evidence: list[dict] = []
        rule_result: dict | None = None
        final_text = ""
        error = ""
        trace_steps: list[str] = []

        for step in range(1, max(1, self.settings.max_steps) + 1):
            thought, calls = "", {}
            try:
                for kind, value in self.decider_client.stream_message(messages, tools=TOOLS):
                    if kind == "content":
                        thought += value
                        yield {"event": "token", "data": {"text": value}}
                    else:
                        calls = value
            except DecisionUnavailable as exc:
                error = exc.message
                break

            # Observation 阶段：没有 Action 就是最终答复
            if not calls:
                final_text = thought.strip()
                break

            messages.append(self._action_message(thought, calls))
            for index in sorted(calls):
                call = calls[index]
                name = call["name"]
                yield {"event": "tool", "data": {"name": name, "status": "running", "step": step}}
                result = dispatch(self.ctx, name, call["arguments"])

                for item in result.get("evidence") or []:
                    if item not in evidence:
                        evidence.append(item)
                data = result.get("data") or {}
                if name == "rule_match" and data.get("matched") is not None:
                    rule_result = data

                runtime.save_trace(
                    self.session_factory,
                    trace_id,
                    name,
                    str(data.get("query") or data.get("slope_no") or "")[:120] or None,
                    "ok" if result.get("ok") else "failed",
                )
                detail = result.get("summary") or "完成"
                trace_steps.append(f"{name}：{detail}")
                yield {
                    "event": "tool",
                    "data": {
                        "name": name,
                        "status": "done",
                        "summary": result.get("summary"),
                        "count": len(evidence),
                        "step": step,
                    },
                }
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call["id"],
                        "content": json.dumps(self._compact(result), ensure_ascii=False),
                    }
                )

        # 模型调完工具常常不吐正文：用「问题 + 依据摘录」再要一次，保证有答复
        if not final_text.strip():
            if evidence:
                try:
                    snippets = []
                    for index, item in enumerate(evidence[:6], start=1):
                        text = " ".join((item.get("text") or "").split())[:400]
                        where = item.get("spec") or "资料"
                        if item.get("page"):
                            where += f" 第 {item['page']} 页"
                        snippets.append(f"[{index}] {where}：{text}")
                    prompt = (
                        f"问题：{question}\n\n"
                        "下面是检索到的资料，请直接回答，必要时用表格或分条，不要罗列检索过程：\n"
                        + "\n".join(snippets)
                    )
                    short = (
                        f"问题：{question}\n\n"
                        + "\n".join(snippets[:3])
                        + "\n请只根据上面资料回答，两三段即可。"
                    )
                    text = ""
                    for content in (prompt, short):
                        text = self.decider_client.chat(
                            [
                                {"role": "system", "content": "你是公路边坡地质灾害工程师，回答要具体、可核对。"},
                                {"role": "user", "content": content},
                            ],
                            max_tokens=1400,
                        )
                        if text.strip():
                            break
                    if text.strip():
                        final_text = text
                        error = ""
                        yield {"event": "token", "data": {"text": text}}
                    else:
                        # 模型仍然不给正文：用前三条依据拼一个可读的答复
                        lines = []
                        for item in evidence[:3]:
                            where = item.get("spec") or "资料"
                            if item.get("page"):
                                where += f" 第 {item['page']} 页"
                            body = " ".join((item.get("text") or "").split())[:180]
                            lines.append(f"- {where}：{body}")
                        if lines:
                            final_text = "相关资料里有这几段，先列给你：\n" + "\n".join(lines)
                            yield {"event": "token", "data": {"text": final_text}}
                except Exception as exc:  # noqa: BLE001 - 兜底失败就退回摘录式答复
                    Path("logs/synthesis.log").open("a", encoding="utf-8").write(
                        f"fallback error {type(exc).__name__}: {exc}\n"
                    )
                    final_text = ""
            if not final_text.strip() and not evidence:
                final_text = "这次没整理出可用的答复。"

        answer = compose_answer(final_text, evidence, rule_result, error)
        answer["trace_id"] = trace_id
        answer["steps"] = trace_steps
        payload = {"session_id": session_id, "answer": answer, "image_path": None}
        runtime.save_message(
            self.session_factory, session_id, "assistant", json.dumps(payload, ensure_ascii=False), trace_id
        )
        yield {"event": "answer", "data": payload}

    # ---------- 辅助 ----------
    @staticmethod
    def _action_message(content: str, calls: dict) -> dict:
        return {
            "role": "assistant",
            "content": content or None,
            "tool_calls": [
                {
                    "id": calls[i]["id"] or f"call_{i}",
                    "type": "function",
                    "function": {
                        "name": calls[i]["name"],
                        "arguments": calls[i]["arguments"] or "{}",
                    },
                }
                for i in sorted(calls)
            ],
        }

    @staticmethod
    def _compact(result: dict, max_chunks: int = 6, text_len: int = 160) -> dict:
        data = dict(result.get("data") or {})
        for key in ("chunks", "results"):
            rows = data.get(key)
            if isinstance(rows, list):
                data[key] = [{**r, "text": (r.get("text") or "")[:text_len]} for r in rows[:max_chunks]]
        payload = {"ok": result.get("ok"), "summary": result.get("summary"), "data": data}
        if len(json.dumps(payload, ensure_ascii=False)) > 6000:
            payload["data"] = {}
        return payload

    # ---------- 对外 ----------
    def skill_list_snapshot(self) -> list[dict]:
        return [s.to_prompt_dict() for s in self.registry.values() if s.enabled]

    def health(self) -> dict:
        return runtime.health(
            self.settings,
            self.engine,
            self.session_factory,
            self.registry,
            self.load_errors,
            len(self.system_prompt),
            self.vec_loaded,
            len(TOOLS),
            self.model_config,
        )

    def write_trace(self, trace_id, action, target=None, status="ok", cost_ms=None) -> None:
        runtime.save_trace(self.session_factory, trace_id, action, target, status, cost_ms)
