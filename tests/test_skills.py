"""技能脚本测试：以独立进程运行技能，校验 JSON 输出与退出码。"""

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _make_db(path: str) -> None:
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE rule_lib (id INTEGER PRIMARY KEY, rule_code TEXT, rule_text TEXT, "
        "source_spec TEXT, clause_no TEXT, condition_json TEXT, risk_level TEXT, status TEXT)"
    )
    conn.execute(
        "CREATE TABLE chat_history (id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, "
        "content TEXT, state_snapshot TEXT, trace_id TEXT, created_at TEXT)"
    )
    conn.execute(
        "INSERT INTO rule_lib (rule_code, rule_text, source_spec, clause_no, condition_json, risk_level, status) "
        "VALUES (?,?,?,?,?,?,?)",
        (
            "坠落式-暴雨-欠稳定",
            "坠落式 1.00≤K<1.35 欠稳定",
            "GB/T 40112-2021",
            "表4-2",
            json.dumps({"hazard_type": "崩塌", "params": {"k": {"min": 1.00, "max": 1.35}}}),
            "欠稳定",
            "active",
        ),
    )
    conn.commit()
    conn.close()


def _run_skill(skill: str, args: list[str], env_extra: dict) -> tuple[dict, int]:
    script = str(ROOT / "skills" / skill / "run.py")
    env = dict(os.environ)
    env.update(env_extra)
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.run(
        [sys.executable, script] + args,
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return json.loads(proc.stdout), proc.returncode


def test_rule_match_hit():
    with tempfile.TemporaryDirectory() as d:
        dbp = os.path.join(d, "t.db")
        _make_db(dbp)
        out, code = _run_skill(
            "rule_match",
            ["K1361+560-R", "崩塌", json.dumps({"rainfall": "暴雨", "k": 1.27})],
            {"SQLITE_PATH": dbp},
        )
        assert code == 0
        assert out["status"] == "ok"
        assert out["data"]["level"] == "欠稳定"
        assert out["data"]["basis"]["clause"] == "表4-2"


def test_rule_match_missing_args():
    with tempfile.TemporaryDirectory() as d:
        dbp = os.path.join(d, "t.db")
        _make_db(dbp)
        out, code = _run_skill("rule_match", [], {"SQLITE_PATH": dbp})
        assert code == 2
        assert out["status"] == "need_input"
        assert "slope_no" in out["data"]["missing"]
