# slope_agent 模块说明

## 目标

本地优先的公路边坡风险识别助手：用自然语言提问，检索规范与案例，按规则库给出等级判定，
所有结论都能回到「哪份文件、哪一页、哪一段」。

边界：

- 判定结论只来自规则库（`rule_match`），模型只负责选工具、清洗、写梗概与组织语言；
- 不训练模型、不做图纸语义解析、不还原表格结构；
- `resources/` 只作参考，不参与入库或测试。

## 分层

```text
接入层   web/ + api/        Flask 页面与接口
编排层   core/agent.py      ReAct 循环（想 → 做 → 收）
工具层   tools.py           工具 schema + 实现 + 分发 + 答复组装
执行层   execution/         技能子进程、路径与命令守卫
技能层   skills/            SKILL.md + run.py（可独立运行）
存储层   db/                SQLite、向量、会话与规则
公共     utils/             文本清洗、语义切分、梗概、PDF
```

依赖方向只能自上而下：`api → core → tools → execution → skills → db`，`utils` 为叶子被各方共用，
不允许反向引用。

## 目录结构

```text
main.py                 应用装配（create_app）
scripts/serve.py        生产启动（waitress）
scripts/start_all.ps1   一键拉起 Laya + 主应用，日志写 logs/
tools.py                智能体工具：schema + 实现 + dispatch + compose_answer
core/agent.py           ReAct 编排
core/runtime.py         会话落库、执行追踪、健康检查
core/clients.py         OpenAI 兼容客户端（chat / stream）
core/config.py          .env 配置
core/skill_loader.py    SKILL.md 解析与技能清单
core/prompt_loader.py   系统提示词装配
core/local_laya.py      本地兜底模型（规则路由 + 工具调用模拟）
api/                    chat / upload / knowledge / views / settings / admin 蓝图
db/                     表模型、仓储、向量表、初始化与迁移、视图层(view)/标注(annotate)
execution/              技能子进程执行、结果结构、路径与命令守卫
skills/                 pdf_text_parse、rule_match
utils/                  clean（清洗）· semantic（语义切分）· summarize（梗概）· pdf · text
web/                    Jinja 模板与静态资源
tests/                  91 项测试
logs/ · data/           运行日志与数据（均不入库）
```

## 编排：ReAct 循环

`core/agent.py` 只做三件事：

```text
Thought      模型带 tools 流式思考，产出文本与 tool_calls
Action       tools.dispatch 执行工具（技能子进程或本地查询）
Observation  工具结果回填为 role=tool，进入下一轮
```

- 没有 `tool_calls` 即视为最终答复；
- `MAX_STEPS` 默认 6，防止死循环；
- 每轮工具调用写一条 `trace_log`；
- 决策服务不可用时返回「连不上推理服务」，不编造结论。

流式事件（`POST /api/chat/stream`）：

| 事件 | 含义 |
|---|---|
| `start` | 携带 `trace_id` |
| `token` | 模型输出的增量文本（Thought） |
| `tool` | `status=running/done`，带工具名与摘要 |
| `answer` | 完整响应体 |
| `error` | 流中断 |

前端用 `fetch` + `ReadableStream` 解析；流被缓冲或提前关闭时退回 `/api/chat`。

## 工具层

`tools.py` 定义 6 个工具，模型通过原生 function calling 选择：

| 工具 | 用途 | 实现方式 |
|---|---|---|
| `rag_retrieve` | 语义检索段落 | 进程内：编码服务 + sqlite-vec |
| `knowledge_search` | 关键词检索 | 进程内：词法打分 |
| `knowledge_tree` | 查看目录 | 进程内：树形查询 |
| `chat_memory` | 读会话历史 | 进程内：chat_history |
| `rule_match` | 规则判定 | 技能子进程 |
| `pdf_text_parse` | 解析 PDF 入库 | 技能子进程 |
| `skill_guide` | 取某个技能的完整说明 | 读 SKILL.md 正文 |
| `skill_step` | 只跑技能的某一步 | 技能子进程（带子命令） |

`dispatch()` 统一返回 `{"ok","summary","data","evidence"}`；`compose_answer()` 负责把工具结果
组装成前端答复（结论优先取规则，其次模型成句，最后兜底）。

## 技能层

每个技能 = `SKILL.md` + `run.py`。约定：

- `SKILL.md` 的 META 只写 `name` 与 `desc`——这是注入提示词给模型做选择的唯一信息；
- 正文写清 `exec` / `args` / `timeout` / 步骤 / 约束，由 `skill_guide` 按需交给模型；
- `run.py` 支持子命令，模型可以用 `skill_step` 只跑其中一步，而不是只能整体调用。

现在只保留两件需要进程隔离的事：

| 技能 | 参数 | 说明 |
|---|---|---|
| `pdf_outline` | ocr / clean / normalise / outline / chunk / ingest | 全文 OCR + 模型纠错排版 + 提纲 + 按概要分片（当前入库入口，可分步调用） |
| `pdf_text_parse` | project_id, file_path, doc_type?, original_name?, library? | 旧版解析（保留兼容） |
| `rule_match` | slope_no, hazard_type, params | 按 `rule_lib.condition_json` 判定 |

执行层负责参数校验、超时、取消（`.cancel` 标记）、进度文件与结果回收。

## 文档流水线（pdf_outline）

```text
逐页 OCR（RapidOCR，150 DPI，不用 PDF 文字层）
  → 清洗（页码 / 页眉页脚 / 乱码行）
  → 大模型纠错排版（文档正文作为提示词，按页标回）
  → 生成提纲（章节 + 概要 + 段落编号）
  → 按概要分片（一节一个信息单元，长节再切，共用概要）
  → 写 doc_chunk + 向量 + data/outlines/<id>.json
```

- OCR 默认走云端 `qwen3.5-ocr`（2 路并发，2–4 秒/页），失败回退本地；OCR 结果为空才回退文字层；
- 模型纠错为可选步骤（`NORMALISE_ENABLED=1`），默认跳过；输出不到原文四成视为失败，保留原文；
- 提纲失败时按每 3 页一组兜底，保证每节有独立页码与概要；
- 前端的资料浮窗先展示「文档提纲」（章节 / 概要 / 页码），下面是按概要分好的片段。

```text
抽取（文本/OCR）
  → 清洗（页码、页眉页脚、续表、乱码行、重复行）
  → 语义切分（句向量 + 相似度落差，标题前强制断）
  → 去冗余（裁掉与上一段重复的开头）
  → 模型梗概（≤60 字，失败退回抽取式）
  → 写库（page_start/page_end/tokens/summary）
```

- 文本页判据：字符 > 500 且文本块 ≥ 5；扫描页：字符 < 50 且含图；
- 扫描页渲染 150 DPI 走 rapidocr（CPU，中文优先），失败页如实记录；
- 编码服务不可用、或句子数超过 600（本地 CPU 编码代价过高）时退化为长度切分；模型不可用时梗概退回抽取式，不阻塞入库；
- 已有资料可在浮窗里「重新生成梗概」，失败不改原数据。

数据字段：`file_meta`（file_name / library / summary / upload_time）、
`doc_chunk`（chunk_text / page / page_end / tokens / summary / version）。

## 知识库

两个库，顶部导航直接切换：**规则库**（规范与判定依据）与**边坡档案库**（报告与案例）。

结构固定为 **文件 → 语义段落**，没有项目层。每段带页码区间、token 数与梗概。

- 浮窗左栏是整理稿（可编辑 / 删除 / 查看历史版本），右栏内嵌原 PDF；
- 编辑正文会把旧文本写入 `chunk_version` 并递增 `version`，同时删除旧向量；
- 删除资料会级联删除段落、版本与上传副本，并先取消仍在跑的任务；
- 解析中的文件在目录里显示行内进度条（按页上报，1.5 秒增量刷新，不重绘整页）。

## 检索

`rag_retrieve` 用编码服务生成向量、查 `sqlite-vec`（1024 维，余弦）；`knowledge_search` 用词法交集打分。
两者都返回 `spec / page / page_end / chunk_id`，供前端依据面板直接定位。

## 规则抽取

规则库文档在浮窗里点「抽取规则」，模型把段落转成结构化条目：

```json
{"clause_no":"5.2.3","hazard_type":"边坡",
 "condition":"暴雨工况且 K<1.05","params":{"k":{"max":1.05}},"level":"不稳定"}
```

`params` 支持 `min / max / eq / in`，参数名统一小写、左闭右开，直接写入
`rule_lib.condition_json`，`rule_match` 开箱即用。模型不可用返回 502，不会写脏数据。

## 导入与归属

只有「导入资料」一个入口（顶栏），同时处理三类内容：

- **PDF**：可多选，按「归入」下拉决定进规则库还是边坡档案库；服务端按 `UPLOAD_WORKERS`（默认 2）并行解析，弹层为每个文件单独显示进度条；
- **规则文件**：归入规则库时，`.txt / .csv / .json` 直接读文本走规则导入；
- **规则文本**：归入规则库时，可直接粘贴，每行 `条件 | 等级 | 条款号 | 参数 | 出处`。

聊天输入框左侧的「附件」走另一条路：上传后由 `core/classifier.py` 判断归属——
先请生成模型看开头两页正文，给出 `rule / doc` 与理由；模型不可用或返回不合法时，
按「规范、标准、判定、条款」与「报告、勘察、设计、工点」两组关键词兜底。
判断完成后自动入库，并在对话里留一条说明（归入哪个库、为什么、多少段）。

## 批量导入规则

规则库页面点「批量导入」，支持三种格式：

- **文本**：每行一条 `条件 | 等级 | 条款号 | 参数 | 出处`，后四项可省略；
- **CSV**：表头至少含 `condition`，可选 `rule_code / clause_no / hazard_type / params / level / source_spec`；
- **JSON**：`[{...}]` 或 `{"rules": [...]}`，字段同上，`params` 直接给对象。

参数写成 `k>=1.05;k<1.25`（min 含、max 不含），或直接给 JSON。
没写 `rule_code` 时按「条件 + 参数 + 灾种 + 条款」的哈希生成 `IMP-xxxxxxxx`，
重复导入同一批规则会被识别为重复并跳过，不会产生副本。

## 版本管理

每次改动都写一条 `revision`：`entity_type / entity_id / rev / action / snapshot / message / author / parent_rev`。
`rev` 在同一个条目内递增，`snapshot` 是完整 JSON 快照，`action` 取 `create / update / delete / restore`。

| 条目 | 什么时候记 | 快照内容 | 回滚效果 |
| ---- | ---------- | -------- | -------- |
| 片段 `chunk` | 解析入库、编辑正文、删除、回滚 | 正文、页码区间、token、梗概、条款、序号 | 正文与页码恢复到该版本，同时清掉旧向量（需重新入库才会再参与检索） |
| 规则 `rule` | 批量导入、从文档抽取、删除 | 规则码、条款、条件 JSON、等级、来源 | 覆盖规则字段，立即影响 `rule_match` |
| 资料 `file` | 删除 | 文件名、所属库、摘要、类型 | 仅元数据；文件本身删除后不可恢复 |

更新路线（每个条目怎么变）：

1. **资料**：重新上传 = 新的一份资料（新 id、新版本链）；旧资料单独删除，不覆盖；
2. **片段**：编辑一次 `rev+1`；第一次编辑时若没有历史，会先补一条「初始版本」，保证能回到改前状态；
3. **规则**：导入即 `create`，删除记 `delete`；编辑走同一条链（`update`）；
4. **回滚**：不修改旧版本，而是写入当前状态并追加一条 `restore`，历史只增不改。

> SQLite 删除后会复用自增 id，所以「新建」时会清掉同 id 的旧历史，避免上一世的数据串进来。

## 模型

三类任务各指向模型库中的一条：

| 任务 | 默认 | 用途 |
|---|---|---|
| 决策服务 | 云端 `deepseek-v4.1-flash` | function calling 循环 |
| 回答生成 | 同上 | 组织答复 |
| 文本编码 | 本地 `bge-m3` | 向量（1024 维） |

- 模型库可无限增删改，删除在用模型时任务自动回退到第一条；
- 修改地址 / 模型 / 密钥后立即 `reload_models()`，无需重启；
- 密钥只存 `.env` 与 `data/settings.json`，接口只回传 `has_key`；
- 文档整理独立配置：`SUMMARIZE_BASE_URL / MODEL / API_KEY / MAX_CHUNKS / ENABLED`；
- 文档纠错排版另有 `CLEAN_MODEL`（默认 `qwen-plus`）：推理模型会把 max_tokens 花在思考上，正文为空；
- 向量缺失时用 `python scripts/reindex.py` 补建（`--all` 全量重算）；
- `MODEL_TIMEOUT` 默认 180 秒，本地 7B 在 CPU 上可能需要更久。

## 会话

- 会话 id 存浏览器 `localStorage`，刷新自动恢复上次对话；
- 每轮问答落 `chat_history`，标题取首条提问；
- 左侧会话列表支持新建 / 切换 / 删除，显示消息数与相对时间；
- 时间统一 UTC 存储，接口带 `+00:00`。

## 接口一览

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/session` | 新建会话 |
| GET | `/api/sessions` | 会话列表 |
| GET | `/api/sessions/{id}/messages` | 会话消息 |
| PATCH | `/api/sessions/{id}` | 重命名 |
| DELETE | `/api/sessions/{id}` | 删除 |
| POST | `/api/chat` | 一次性问答 |
| POST | `/api/chat/stream` | SSE 流式问答 |
| POST | `/api/upload-pdf` | 上传并创建解析任务 |
| GET | `/api/upload-tasks/{id}` | 任务进度（含页级） |
| GET | `/api/knowledge/tree?library=rule\|doc` | 文件 → 段落 |
| GET | `/api/knowledge/files/{id}` | 资料详情（含段落） |
| GET | `/api/knowledge/files/{id}/pdf` | 原 PDF |
| GET | `/api/knowledge/files/{id}/outline` | 结构化提纲（章节 → 概要 → 页码 → 片段） |
| POST | `/api/knowledge/files/{id}/summarize` | 重新生成梗概 |
| POST | `/api/knowledge/files/{id}/extract-rules` | 抽取结构化规则 |
| PUT/DELETE | `/api/knowledge/chunks/{id}` | 编辑 / 删除段落 |
| GET | `/api/knowledge/chunks/{id}/versions` | 段落历史版本 |
| POST | `/api/knowledge/chunks/{id}/restore` | 回滚段落 |
| GET | `/api/knowledge/parsing` | 解析进度（轻量） |
| GET | `/api/knowledge/search` | 关键词检索 |
| GET | `/api/rules` | 已抽取规则 |
| POST | `/api/rules/import` | 批量导入规则（JSON / CSV / 文本） |
| DELETE | `/api/rules/{id}` | 删除一条规则 |
| GET | `/api/views?library=rule\|doc` | 多视图清单（view_meta 驱动） |
| GET | `/api/views/{view_id}` | 视图数据：表格 / 树 / 卡片 / 矩阵 |
| GET | `/api/views/dictionaries` | 标签字典与等级映射 |
| POST | `/api/views/backfill` | 重跑规则标注 |
| GET/POST | `/api/views/annotate` | 边坡档案库标注覆盖率 / 重跑标注 |
| GET | `/api/versions?entity_type=&entity_id=` | 某个条目的版本链 |
| GET | `/api/versions/diff?from=&to=` | 两个版本的差异 |
| POST | `/api/versions/{id}/restore` | 回滚到指定版本 |
| POST | `/api/chat/upload` | 聊天内上传，助手判断归入哪个库 |
| GET/PUT | `/api/settings` | 设置与任务分配 |
| POST/PUT/DELETE | `/api/models[/{id}]` | 模型库增删改 |
| GET | `/api/models?base_url=` | 探测服务上的模型 |
| GET | `/api/health` | 装配摘要与模型可达性 |

## 运行与测试

```bash
uv run python main.py            # 开发（Flask 内置服务器）
uv run python scripts/serve.py   # 生产（waitress）
scripts/start_all.ps1            # 一键拉起 Laya + 主应用
uv run pytest -q                 # 53 项测试
uv run ruff check .              # 静态检查
```
