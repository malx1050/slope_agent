"""进程内后台任务状态仓库。单 worker MVP，重启后状态不保留。

进度来源：技能子进程把「已处理页/总页数」写到 data/progress/<task_id>.json，
这里读取后折算成百分比，任务结束即清理。
"""

from __future__ import annotations

import json
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path


class TaskStore:
    def __init__(self, max_workers: int = 1, progress_dir: str = "data/progress"):
        self._lock = threading.Lock()
        self._tasks: dict[str, dict] = {}
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="slope-task")
        self._progress_dir = Path(progress_dir)

    def create(self, file_name: str, project: str, library: str = "doc") -> dict:
        task_id = f"task_{uuid.uuid4().hex[:12]}"
        now = datetime.now(UTC).isoformat()
        task = {
            "task_id": task_id,
            "status": "queued",
            "phase": "queued",
            "progress": 0,
            "message": "排队中，等待前面的任务",
            "file": file_name,
            "project": project,
            "library": library,
            "created_at": now,
            "started_at": None,
            "finished_at": None,
            "result": None,
            "error": None,
        }
        with self._lock:
            self._tasks[task_id] = task
        return dict(task)

    def _read_progress(self, task_id: str) -> dict | None:
        path = self._progress_dir / f"{task_id}.json"
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def _clear_progress(self, task_id: str) -> None:
        for suffix in (".json", ".cancel"):
            try:
                (self._progress_dir / f"{task_id}{suffix}").unlink(missing_ok=True)
            except OSError:
                pass

    def cancel(self, task_id: str) -> bool:
        """标记取消：写标记文件，技能在下一页检查后自行退出。"""
        with self._lock:
            task = self._tasks.get(task_id)
            if not task or task["status"] not in ("queued", "running"):
                return False
            task["status"] = "cancelled"
            task["message"] = "已取消"
            task["finished_at"] = datetime.now(UTC).isoformat()
        try:
            self._progress_dir.mkdir(parents=True, exist_ok=True)
            (self._progress_dir / f"{task_id}.cancel").write_text("1", encoding="utf-8")
        except OSError:
            pass
        return True

    def cancel_by_file(self, project: str, file_name: str) -> int:
        with self._lock:
            ids = [
                t["task_id"]
                for t in self._tasks.values()
                if t["status"] in ("queued", "running")
                and (t.get("project") or "") == (project or "")
                and (t.get("file") or "") == (file_name or "")
            ]
        return sum(1 for task_id in ids if self.cancel(task_id))


    def all(self, limit: int = 50) -> list[dict]:
        """全部任务（含已完成/已取消），按创建时间倒序。"""
        with self._lock:
            items = [dict(t) for t in self._tasks.values()]
        items.sort(key=lambda t: t.get("created_at") or "", reverse=True)
        return items[:limit]

    def remove(self, task_id: str) -> bool:
        """从管理列表删除任务；运行中的先写取消标记，排队中的直接丢弃。"""
        with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                return False
            self._tasks.pop(task_id, None)
        try:
            self._progress_dir.mkdir(parents=True, exist_ok=True)
            (self._progress_dir / f"{task_id}.cancel").write_text("1", encoding="utf-8")
        except OSError:
            pass
        return True

    def get(self, task_id: str) -> dict | None:
        with self._lock:
            item = self._tasks.get(task_id)
            if not item:
                return None
            data = dict(item)

        page = self._read_progress(task_id)
        if page and data["status"] in ("queued", "running"):
            if page.get("total"):
                data["done_pages"] = page.get("done")
                data["total_pages"] = page.get("total")
            fraction = page.get("fraction")
            if fraction is None:
                done, total = page.get("done", 0), page.get("total", 0)
                fraction = (done / total) if total else 0
            data["progress"] = max(data["progress"], min(95, 1 + int(94 * float(fraction))))
            if page.get("message"):
                data["message"] = page["message"]
        return data

    def active(self) -> list[dict]:
        """返回仍在处理（含排队）的任务，排队任务带 position。"""
        with self._lock:
            running = [
                dict(t) for t in self._tasks.values() if t["status"] in ("queued", "running")
            ]
        running.sort(key=lambda t: t.get("created_at") or "")
        queued = 0
        out = []
        for task in running:
            data = self.get(task["task_id"]) or task
            if data.get("status") == "queued":
                queued += 1
                data["position"] = queued
                data["message"] = f"排队中（第 {queued} 位）"
            out.append(data)
        return out

    def update(self, task_id: str, **values) -> None:
        with self._lock:
            if task_id in self._tasks:
                self._tasks[task_id].update(values)

    def submit(self, task_id: str, fn, *args) -> None:
        self._executor.submit(self._run, task_id, fn, *args)

    def _run(self, task_id: str, fn, *args) -> None:
        with self._lock:
            current = self._tasks.get(task_id)
            if current is None or current.get("status") == "cancelled":
                return
        try:
            if (self._progress_dir / f"{task_id}.cancel").exists():
                return
        except OSError:
            pass
        self.update(
            task_id,
            status="running",
            phase="parsing",
            progress=1,
            message="正在识别页面并整理文字",
            started_at=datetime.now(UTC).isoformat(),
        )
        try:
            result = fn(*args)
            current = self.get(task_id)
            if current and current["status"] == "cancelled":
                return
            self.update(
                task_id,
                status="succeeded",
                phase="completed",
                progress=100,
                message="资料处理完成，可以开始提问",
                result=result,
                finished_at=datetime.now(UTC).isoformat(),
            )
        except Exception as exc:  # noqa: BLE001
            self.update(
                task_id,
                status="failed",
                phase="failed",
                progress=100,
                message="资料处理失败",
                error=str(exc)[:500],
                finished_at=datetime.now(UTC).isoformat(),
            )
        finally:
            self._clear_progress(task_id)
