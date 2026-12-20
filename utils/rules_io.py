"""批量导入规则：把 JSON / CSV / 纯文本解析成规则条目。

解决：手工在界面一条条加规则太慢，允许一次粘贴或上传多条。
边界：只做解析与校验，不写库；写库由接口层负责。
"""

from __future__ import annotations

import csv
import hashlib
import io
import json

LEVEL_HINT = "等级"
_STATUS = {"active", "disabled"}


def _num(text: str) -> float | int:
    value = float(text)
    return int(value) if value.is_integer() else value


def parse_params(raw: str) -> tuple[dict, str]:
    """把参数列解析成 rule_match 认识的 {"k": {"min":..,"max":..}}。

    支持 JSON 对象，或 `k>=1.05;k<1.25` 这种简写（min 含、max 不含）。
    """
    raw = (raw or "").strip()
    if not raw or raw in ("{}", "无", "-"):
        return {}, ""
    if raw.startswith("{"):
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            return {}, "参数不是合法 JSON"
        if not isinstance(obj, dict):
            return {}, "参数必须是对象"
        return obj, ""

    params: dict[str, dict] = {}
    for part in raw.replace("，", ";").replace(",", ";").split(";"):
        part = part.strip()
        if not part:
            continue
        for op, key in ((">=", "min"), ("<=", "max"), ("<", "max"), ("=", "eq")):
            if op in part:
                name, value = part.split(op, 1)
                name, value = name.strip(), value.strip()
                if not name or not value:
                    return {}, f"参数写法不对：{part}"
                if key in ("min", "max"):
                    try:
                        params.setdefault(name, {})[key] = _num(value)
                    except ValueError:
                        return {}, f"参数 {name} 需要数字：{value}"
                else:
                    try:
                        params.setdefault(name, {})["eq"] = _num(value)
                    except ValueError:
                        params.setdefault(name, {})["eq"] = value
                break
        else:
            return {}, f"参数写法不对：{part}（用 k>=1.05;k<1.25 这种写法）"
    return params, ""


def _normalise(raw: dict, index: int) -> tuple[dict | None, str]:
    condition = str(raw.get("condition") or raw.get("rule_text") or "").strip()
    if not condition:
        return None, "缺少条件（condition）"

    params_raw = raw.get("params")
    if isinstance(params_raw, str):
        params, error = parse_params(params_raw)
        if error:
            return None, error
    elif isinstance(params_raw, dict):
        params = params_raw
    elif params_raw is None:
        params = {}
    else:
        return None, "params 必须是对象或字符串"

    hazard = str(raw.get("hazard_type") or "").strip() or None
    level = str(raw.get("level") or raw.get("risk_level") or "").strip() or None
    clause = str(raw.get("clause_no") or "").strip() or None
    digest = hashlib.sha1(
        f"{condition}|{json.dumps(params, sort_keys=True, ensure_ascii=False)}|"
        f"{hazard}|{clause}".encode()
    ).hexdigest()[:8]
    code = str(raw.get("rule_code") or "").strip() or f"IMP-{digest}"

    return (
        {
            "rule_code": code[:64],
            "clause_no": clause[:64] if clause else None,
            "hazard_type": hazard,
            "condition": condition[:300],
            "params": params,
            "level": level[:32] if level else None,
            "source_spec": (str(raw.get("source_spec") or "").strip() or None),
            "rule_text": str(raw.get("rule_text") or condition)[:400],
        },
        "",
    )


def _parse_json(text: str) -> tuple[list[dict], list[str]]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        return [], [f"JSON 解析失败：{exc.msg}（第 {exc.lineno} 行）"]
    if isinstance(data, dict):
        data = data.get("rules", [data])
    if not isinstance(data, list):
        return [], ["JSON 顶层必须是数组，或 {\"rules\": [...]}"]

    rules, errors = [], []
    for index, item in enumerate(data, start=1):
        if not isinstance(item, dict):
            errors.append(f"第 {index} 条不是对象")
            continue
        rule, error = _normalise(item, index)
        if error:
            errors.append(f"第 {index} 条：{error}")
        else:
            rules.append(rule)
    return rules, errors


def _parse_csv(text: str) -> tuple[list[dict], list[str]]:
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        return [], ["CSV 没有表头"]

    names = {name.strip().lower() for name in reader.fieldnames if name}
    if "condition" not in names and "rule_text" not in names:
        return [], ["CSV 表头里需要有 condition 或 rule_text 列"]

    rules, errors = [], []
    for index, row in enumerate(reader, start=2):
        item = {(k or "").strip().lower(): v for k, v in row.items()}
        rule, error = _normalise(item, index - 1)
        if error:
            errors.append(f"第 {index} 行：{error}")
        else:
            rules.append(rule)
    return rules, errors


def _parse_lines(text: str) -> tuple[list[dict], list[str]]:
    """每行一条：条件 | 等级 | 条款号 | 参数 | 出处（后四项可省略）。"""
    rules, errors = [], []
    for index, line in enumerate(text.splitlines(), start=1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split("|")]
        while len(parts) < 5:
            parts.append("")
        item = {
            "condition": parts[0],
            "level": parts[1],
            "clause_no": parts[2],
            "params": parts[3],
            "source_spec": parts[4],
        }
        rule, error = _normalise(item, index)
        if error:
            errors.append(f"第 {index} 行：{error}")
        else:
            rules.append(rule)
    return rules, errors


def parse_rules(text: str) -> tuple[list[dict], list[str]]:
    """自动识别格式并返回（规则列表, 错误列表）。"""
    text = (text or "").strip()
    if not text:
        return [], ["内容是空的"]

    if text[0] in "[{":
        return _parse_json(text)

    first = text.splitlines()[0]
    if "," in first and ("condition" in first.lower() or "rule_text" in first.lower()):
        return _parse_csv(text)
    return _parse_lines(text)
