"""用户设置 JSON 持久化：模型库与任务分配。

- 模型库：无限增删改，每条含名称 / 地址 / 模型名 / 密钥（密钥只写不读）；
- 任务分配：三类任务各指向模型库里的一条，删除时自动回退到第一条；
- 旧版「三个固定服务」结构在加载时自动迁移。
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from threading import Lock

ROLES = ("laya", "embed", "gen")
ROLE_LABEL = {"laya": "智能对话", "embed": "文本识别", "gen": "辅助生成"}

_DEFAULT = {"models": [], "tasks": {"laya": "", "embed": "", "gen": ""}}


class UserSettings:
    def __init__(self, path: str = "data/settings.json"):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = Lock()
        self.data = json.loads(json.dumps(_DEFAULT))
        self.load()

    # ---------- 读取 ----------
    def load(self) -> None:
        if not self.path.exists():
            return
        try:
            stored = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(stored, dict):
            return

        raw = stored.get("models")
        if isinstance(raw, dict):  # 旧结构 → 迁移成模型库
            self.data["models"] = self._migrate_legacy(raw)
        elif isinstance(raw, list):
            self.data["models"] = [m for m in raw if isinstance(m, dict) and m.get("model")]

        tasks = stored.get("tasks")
        if isinstance(tasks, dict):
            self.data["tasks"] = {
                role: str(tasks.get(role) or "") for role in ROLES
            }

    @staticmethod
    def _migrate_legacy(raw: dict) -> list[dict]:
        out = []
        for role in ROLES:
            cfg = raw.get(role) or {}
            if not (cfg.get("base_url") or cfg.get("model")):
                continue
            out.append(
                {
                    "id": f"m_{role}",
                    "name": ROLE_LABEL[role],
                    "base_url": cfg.get("base_url", ""),
                    "model": cfg.get("model", ""),
                    "api_key": cfg.get("api_key", ""),
                }
            )
        return out

    def _find(self, model_id: str) -> dict | None:
        return next((m for m in self.data["models"] if m["id"] == model_id), None)

    def model_config(self, role: str) -> dict:
        """按任务分配解析出实际使用的模型；未分配则用第一条。"""
        with self.lock:
            models = self.data["models"]
            target = self._find(self.data["tasks"].get(role, "")) if models else None
            if target is None and models:
                target = models[0]
            return {
                "base_url": (target or {}).get("base_url", ""),
                "model": (target or {}).get("model", ""),
                "api_key": (target or {}).get("api_key", ""),
            }

    def get(self) -> dict:
        with self.lock:
            return self._public()

    # ---------- 写入 ----------
    def _write(self) -> None:
        self.path.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")

    def _public(self) -> dict:
        models = [
            {
                "id": m["id"],
                "name": m.get("name") or m.get("model", ""),
                "base_url": m.get("base_url", ""),
                "model": m.get("model", ""),
                "has_key": bool(m.get("api_key")),
            }
            for m in self.data["models"]
        ]
        return {"models": models, "tasks": dict(self.data["tasks"])}

    def add_model(self, name: str, base_url: str, model: str, api_key: str = "") -> dict:
        with self.lock:
            entry = {
                "id": f"m_{uuid.uuid4().hex[:8]}",
                "name": (name or model or "未命名模型").strip(),
                "base_url": (base_url or "").strip(),
                "model": (model or "").strip(),
                "api_key": (api_key or "").strip(),
            }
            self.data["models"].append(entry)
            # 空着的任务自动指向第一个可用模型
            for role in ROLES:
                if not self.data["tasks"].get(role) and len(self.data["models"]) == 1:
                    self.data["tasks"][role] = entry["id"]
            self._write()
            return self._public()

    def update_model(self, model_id: str, patch: dict) -> dict:
        with self.lock:
            entry = self._find(model_id)
            if entry is None:
                raise KeyError(model_id)
            if "name" in patch:
                entry["name"] = (patch.get("name") or entry["name"]).strip()
            if "base_url" in patch:
                entry["base_url"] = (patch.get("base_url") or "").strip()
            if "model" in patch:
                entry["model"] = (patch.get("model") or entry["model"]).strip()
            if patch.get("api_key"):
                entry["api_key"] = str(patch["api_key"]).strip()
            if patch.get("clear_key"):
                entry["api_key"] = ""
            self._write()
            return self._public()

    def delete_model(self, model_id: str) -> dict:
        with self.lock:
            before = len(self.data["models"])
            self.data["models"] = [m for m in self.data["models"] if m["id"] != model_id]
            if len(self.data["models"]) == before:
                raise KeyError(model_id)

            first = self.data["models"][0]["id"] if self.data["models"] else ""
            for role in ROLES:
                if self.data["tasks"].get(role) == model_id:
                    self.data["tasks"][role] = first
            self._write()
            return self._public()

    def set_tasks(self, tasks: dict) -> dict:
        with self.lock:
            ids = {m["id"] for m in self.data["models"]}
            for role in ROLES:
                if role in tasks:
                    value = str(tasks.get(role) or "")
                    self.data["tasks"][role] = value if value in ids else ""
            self._write()
            return self._public()
