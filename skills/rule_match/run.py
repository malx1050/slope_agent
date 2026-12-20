import json
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_SKILLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_SKILLS)
sys.path.insert(0, _SKILLS)
sys.path.insert(0, _ROOT)

from _shared import db
from _shared.runner import MissingArgs, main


def parse_condition(raw):
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except Exception:
        return {}


def cond_matches(cond, hazard_type, params):
    if not cond:
        return False
    ht = cond.get("hazard_type")
    if ht:
        allowed = ht if isinstance(ht, list) else [ht]
        if hazard_type not in allowed:
            return False
    pc = cond.get("params") or cond.get("conditions") or {}
    for key, rule in pc.items():
        if key not in params:
            return False
        v = params[key]
        if isinstance(rule, dict):
            if "min" in rule and (not isinstance(v, (int, float)) or v < rule["min"]):
                return False
            if "max" in rule and (not isinstance(v, (int, float)) or v >= rule["max"]):
                return False
            if "eq" in rule and v != rule["eq"]:
                return False
            if "in" in rule and v not in rule["in"]:
                return False
        else:
            if v != rule:
                return False
    return True


def match_rules(rows, hazard_type, params):
    out = []
    for r in rows:
        cond = parse_condition(r["condition_json"])
        if cond_matches(cond, hazard_type, params):
            out.append(r)
    return out


def handle(argv):
    if len(argv) < 2:
        raise MissingArgs(["slope_no", "hazard_type"])
    slope_no = argv[0]
    hazard_type = argv[1]
    params = {}
    if len(argv) > 2:
        try:
            parsed = json.loads(argv[2])
            if isinstance(parsed, dict):
                params = parsed
        except Exception:
            params = {}

    conn = db.connect()
    try:
        rows = db.list_rules(conn, "active")
        matched = match_rules(rows, hazard_type, params)
        base = {"slope_no": slope_no, "hazard_type": hazard_type}
        if matched:
            r = matched[0]
            return {
                **base,
                "level": r["risk_level"],
                "hit": r["rule_text"],
                "basis": {"spec": r["source_spec"], "clause": r["clause_no"]},
                "matched": True,
            }
        if not rows:
            return {**base, "level": None, "hit": None, "matched": False, "note": "规则库为空"}
        return {
            **base,
            "level": None,
            "hit": None,
            "matched": False,
            "note": "未命中规则，仅提供条款不给判定",
        }
    finally:
        conn.close()


if __name__ == "__main__":
    main(handle)
