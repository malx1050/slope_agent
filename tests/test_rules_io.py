"""批量导入规则解析测试。"""

from utils.rules_io import parse_params, parse_rules


def test_parse_params_json_and_ops():
    assert parse_params('{"k": {"min": 1.05, "max": 1.25}}')[0] == {"k": {"min": 1.05, "max": 1.25}}
    assert parse_params("k>=1.05;k<1.25")[0] == {"k": {"min": 1.05, "max": 1.25}}
    assert parse_params("k=稳定")[0] == {"k": {"eq": "稳定"}}
    assert parse_params("")[0] == {}


def test_parse_params_rejects_bad_input():
    params, error = parse_params("k 大于 1")
    assert params == {} and "参数写法不对" in error
    _, error = parse_params("k>=abc")
    assert "需要数字" in error


def test_parse_text_lines_with_optional_fields():
    text = "暴雨且 K<1.05 判为不稳定 | 不稳定 | 5.2.3 | k<1.05 | 规范 A\n只写条件也可以"
    rules, errors = parse_rules(text)
    assert errors == []
    assert len(rules) == 2
    assert rules[0]["level"] == "不稳定"
    assert rules[0]["params"] == {"k": {"max": 1.05}}
    assert rules[0]["clause_no"] == "5.2.3"
    assert rules[1]["condition"] == "只写条件也可以"


def test_parse_json_array_with_hazard_type():
    text = """[
      {"rule_code": "R-1", "clause_no": "5.2.3", "hazard_type": "滑坡",
       "condition": "暴雨工况且 K<1.05", "params": {"k": {"max": 1.05}}, "level": "不稳定"}
    ]"""
    rules, errors = parse_rules(text)
    assert errors == []
    assert rules[0]["hazard_type"] == "滑坡"
    assert rules[0]["params"] == {"k": {"max": 1.05}}
    assert rules[0]["level"] == "不稳定"


def test_parse_csv_and_collect_errors():
    text = "condition,level,clause_no,params\nK<1.05,不稳定,5.2.3,k<1.05\n,稳定,5.2.4,\n"
    rules, errors = parse_rules(text)
    assert len(rules) == 1
    assert rules[0]["level"] == "不稳定"
    assert len(errors) == 1 and "缺少条件" in errors[0]


def test_parse_empty_or_broken_json():
    rules, errors = parse_rules("")
    assert rules == [] and errors
    rules, errors = parse_rules("[{bad json}]")
    assert rules == [] and "JSON 解析失败" in errors[0]
