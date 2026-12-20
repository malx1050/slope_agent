# rule_match

## META
name: rule_match
type: python
exec: python skills/rule_match/run.py
args:
  - slope_no:str
  - hazard_type:str
  - params:object
desc: 按规则表匹配风险等级
when: 需要给出稳定状态或防治等级时调用
output: 标准输出为JSON，含等级、命中规则、依据、缺失参数
constraint: 只匹配不推算，未命中只给条款不给判定
timeout: 10
enabled: true

## 说明
按 rule_lib 匹配等级与稳定状态，返回命中条件与依据。
