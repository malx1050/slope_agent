# risk_assess

## META
name: risk_assess
desc: 结合规则库与相似工点，对某个边坡/危岩体给出风险等级、判定依据与建议措施

## 何时使用

- 已知工点编号、灾害类型和若干参数，需要给出风险判断；
- 需要把「规则条款 + 相似案例」放在一起解释结论；
- 需要判断资料是否足够，缺哪些参数。

## 调用方式

exec: python skills/risk_assess/run.py
args:
  - slope_no:str
  - hazard_type:str
  - params:json?
timeout: 300

不带子命令时跑完整流程：context → assess。

## 步骤

### context

按工点/灾害类型收集：命中的结构化规则、案例库里相关片段。

```bash
python skills/risk_assess/run.py context K2388+976 崩塌 "{\"height\":35}"
```

### assess

把上下文交给模型，输出 JSON：等级、判断、依据（条款+案例页码）、建议措施、缺失参数。

```bash
python skills/risk_assess/run.py assess
```

### cli

```bash
python skills/risk_assess/run.py cli K2388+976 崩塌 "{\"height\":35}"
```

## 约束

- 等级必须能追到规则或案例原文，追不到就写「资料不足」；
- 缺参数时列出来，不要自行假设；
- 不改库，只读。
