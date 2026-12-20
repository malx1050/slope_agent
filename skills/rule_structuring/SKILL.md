# rule_structuring

## META
name: rule_structuring
desc: 把规则库里的规范条款抽成结构化规则（编号、适用灾害、判定条件、等级、出处），写入 rule_lib

## 何时使用

- 规则库只有正文，还没有可判定的结构化规则；
- 新增了一本规范，想把「什么条件对应什么等级」抽出来；
- 需要检查已有规则覆盖了哪些条款。

## 调用方式

exec: python skills/rule_structuring/run.py
args:
  - library:str?
  - batch:int?
timeout: 1800

不带子命令时跑完整流程：collect → extract → write。

## 步骤

### collect

从规则库收集待抽取的条款，按文件分组，写到 `data/work/rules/chunks.json`。

```bash
python skills/rule_structuring/run.py collect rule
```

### extract

把条款分批交给模型，抽成 JSON 规则（rule_code / clause_no / rule_text / hazard_type / condition / risk_level / source_spec）。
模型输出不足或 JSON 解析失败时，该批跳过并在结果里记录。

```bash
python skills/rule_structuring/run.py extract
```

### write

去重写入 `rule_lib`（同一 rule_code + clause_no 只保留一条），每条写版本记录。

```bash
python skills/rule_structuring/run.py write
```

### cli

完整流程：

```bash
python skills/rule_structuring/run.py cli rule
```

## 约束

- 只抽条款里写明的条件与等级，不臆造阈值；
- 条款里没有明确等级时 `risk_level` 留空；
- 写入前必须能追溯到 `source_spec` 与 `clause_no`。
