# 公路边坡风险识别智能体（slope_agent）

面向公路边坡地质灾害风险研判场景的**对话式风险识别智能体**。使用者以自然语言提问，系统完成
知识检索、规则匹配与风险判定，结论可回溯到标准条款号与报告页码。

- **技术路线**：SKILL.md 驱动的技能体系 · 分层编排（接入/编排/执行/技能/存储）· OpenAI 原生 function calling · Flask 单体 · SQLite（含 sqlite-vec 向量表）
- **模型全部本地化**：决策、编码、生成走本地 Ollama；扫描件 OCR 走进程内 rapidocr
- **判定确定性**：稳定状态 / 防治等级由规则引擎给出，模型只负责理解问题与组织表达

---

## 1. 它解决什么问题

| 能力 | 说明 | 对应技能 |
|---|---|---|
| 条文查询 | 「某操作适用哪一条条款/参数」→ 回条款号与页码 | `rag_retrieve`（进程内，语义切片） |
| 判定数据 | 「这段边坡暴雨工况稳定状态如何」→ 规则引擎给等级 | `rule_match` |
| 案例类比 | 「找同类工点及其防治措施」→ 召回相似段落 | `rag_retrieve`（进程内） |
| 文档入库 | 上传 PDF（含扫描件/图纸）→ 切块、向量化、入库 | `pdf_text_parse` |

## 1.1 界面预览

| 对话（欢迎） | 对话（回答与依据） |
|---|---|
| ![欢迎](docs/screenshots/welcome.png) | ![对话](docs/screenshots/chat.png) |

| 知识库 | 设置 |
|---|---|
| ![知识库](docs/screenshots/knowledge.png) | ![设置](docs/screenshots/settings.png) |

| 移动端 |
|---|
| ![移动端](docs/screenshots/mobile.png) |

---

## 2. 整体架构（五层）

```
接入层  api/ + web/             HTTP 接口、页面、上传、错误码映射（只做协议转换）
   ↓
编排层  core/                  提示词装配、function calling 循环、工具调度与答复组装
   ↓
工具层  tools.py               模型可调用工具：检索、规则匹配、目录、会话、解析
执行层  execution/             技能子进程调用、路径与命令守卫
   ↓
技能层  skills/                只剩重活：pdf_text_parse / rule_match；检索与会话读取并入 tools.py
   ↓
存储层  db/                    SQLite 业务表 + sqlite-vec 向量表
```

模型服务（Ollama、rapidocr）旁挂于编排层之外，主服务**不加载模型权重**，只走 HTTP 或轻量进程内调用。
依赖只允许自上而下：接入层→编排层→执行层→技能层→存储层。

---

## 3. 环境要求

| 项目 | 要求 |
|---|---|
| 操作系统 | Windows / Linux / macOS |
| Python | ≥ 3.11（推荐 3.12） |
| 包管理 | [uv](https://docs.astral.sh/uv/) |
| 本地模型 | [Ollama](https://ollama.com/)，需已拉取 `qwen2.5:7b`（生成/决策）与 `bge-m3`（编码，1024 维） |
| 磁盘 | 模型约 5 GB；依赖约 1 GB |
| 内存 | 建议 ≥ 16 GB（7B 模型 CPU 推理） |

> 本项目**不需要 NVIDIA GPU**。Ollama 在 CPU 上即可运行 7B 模型；若你有 GPU，Ollama 会自动加速。
> 若要换更小的模型，把 `.env` 里 `LAYA_MODEL` / `GEN_MODEL` 改成 `qwen2.5:3b` 即可。

---

首次启动时知识库为**空**，没有任何预置资料；先点右上角「添加资料」上传 PDF 才会有内容。

## 4. 本地 AI 部署（Ollama）

本项目所有大模型能力都由**本地 Ollama** 提供，不调用任何云接口。部署步骤：

```bash
# 1. 安装 Ollama（略），确认服务在 11434 端口
curl http://127.0.0.1:11434/api/tags

# 2. 拉取模型
ollama pull qwen2.5:7b      # 生成 + 决策（约 4.4 GB）
ollama pull bge-m3          # 文本编码（约 1.1 GB，1024 维）

# 3. 验证 OpenAI 兼容接口
curl http://127.0.0.1:11434/v1/chat/completions -d '{"model":"qwen2.5:7b","messages":[{"role":"user","content":"hi"}]}'
```

Ollama 提供 OpenAI 兼容的 `/v1/chat/completions` 与 `/v1/embeddings`，因此项目里三类模型服务
（决策 / 编码 / 生成）都指向同一个 `http://127.0.0.1:11434/v1`，只是 `model` 名不同。

> **若你手上有真正的 Laya 决策模型**：把 `.env` 的 `LAYA_BASE_URL` / `LAYA_MODEL` 改成 Laya 的地址与模型名即可，
> 其余代码无需改动。

### 4.1 模型客户端为什么用 openai SDK

服务层统一使用官方 `openai` SDK（`from openai import OpenAI`），而不是手写 httpx：

| 原因 | 说明 |
|---|---|
| 多供应商 | Ollama、vLLM、LM Studio、Xinference、云端网关都提供 OpenAI 兼容接口，换服务只改 `base_url` + `model` |
| 重试与超时 | SDK 自带指数退避与超时控制，用 `MODEL_MAX_RETRIES` 调，不必再维护一套 |
| 错误分类 | 连接失败、超时、4xx/5xx 有明确异常类型，[core/clients.py](core/clients.py) 只做一次转译 |
| 流式能力 | stream=True 直接产出增量，工具进度与回答文本都是真流式 |

保留的自定义部分：

- 只封装 `chat()` / `chat_message()`，上层编排不感知 SDK；
- 本地地址自动 `trust_env=False`，避免 Windows 系统代理把 `127.0.0.1` 请求带走；
- 异常统一转成 `DecisionUnavailable`，由编排层决定降级；
- 技能子进程（`skills/_shared/embed.py`）仍用 httpx，避免每次子进程启动都加载 SDK。

工具调用走 SDK 原生的 `tools=` / `tool_calls`，没有自研指令解析器：

```python
message = client.chat.completions.create(
    model=..., messages=..., tools=TOOLS, tool_choice="auto",
).choices[0].message
for call in message.tool_calls:
    result = dispatch(ctx, call.function.name, call.function.arguments)
    messages.append({"role": "tool", "tool_call_id": call.id, "content": json.dumps(result)})
```

工具定义与实现都集中在根目录 [tools.py](tools.py)：`TOOLS` 是 JSON Schema，`dispatch()` 负责执行。
不用 Assistants / Responses / Agents 托管能力——工具由模型选，执行和判定权仍在本项目。


**扫描件 OCR** 由进程内 `rapidocr-onnxruntime` 承担（CPU、中文优先），不需要额外部署服务。
首次 OCR 某页会在内存中加载模型（约 1 秒），之后复用。

---

## 5. 配置文件 `.env` 详解

项目从**项目根目录的 `.env`** 读取配置（`core/config.py` 用 pydantic-settings 装载）。
首次使用复制一份：`cp .env.example .env`，再按需修改。每项含义如下：

### 5.1 模型服务（本地 Ollama）

| 变量 | 默认值 | 含义 |
|---|---|---|
| `LAYA_BASE_URL` | `http://127.0.0.1:11434/v1` | 决策模型服务地址（OpenAI 兼容） |
| `LAYA_API_KEY` | `ollama` | 密钥；Ollama 不校验，填任意值即可 |
| `LAYA_MODEL` | `qwen2.5:7b` | 决策模型名。有真 Laya 就换成 Laya |
| `EMBED_BASE_URL` | `http://127.0.0.1:11434/v1` | 编码服务地址 |
| `EMBED_MODEL` | `bge-m3` | 编码模型名，**输出 1024 维**，与向量表维度一致 |
| `GEN_BASE_URL` | `http://127.0.0.1:11434/v1` | 生成服务地址 |
| `GEN_MODEL` | `qwen2.5:7b` | 组织答复的模型名 |

> **维度一致性**：`EMBED_MODEL` 的输出维度必须等于 `db/vector.py` 的 `VEC_DIM`（当前 1024）。
> 若换成 768 维模型（如 `bge-base-zh`），需同步改 `VEC_DIM=768` 并删除旧库重建。

### 5.2 OCR / 多模态（占位）

| 变量 | 含义 |
|---|---|
| `OCR_BASE_URL` | 独立 OCR 服务地址（当前 OCR 在进程内，占位，未来可切独立服务） |
| `VLM_BASE_URL` | 图纸多模态识别服务地址（预留，后续接入 Qwen2.5-VL 等） |

### 5.3 存储

| 变量 | 默认值 | 含义 |
|---|---|---|
| `SQLITE_PATH` | `data/sqlite/slope.db` | 主库路径（业务表 + 向量表同文件） |
| `UPLOAD_DIR` | `data/uploads` | 上传的原文件目录 |

### 5.4 执行层安全

| 变量 | 默认值 | 含义 |
|---|---|---|
| `EXEC_BASH_ENABLED` | `false` | 是否允许 `use bash` 原语（默认关闭） |
| `EXEC_BASH_WHITELIST` | `python,python3,ls,du` | 允许的命令首词白名单（精确匹配） |
| `EXEC_TIMEOUT_DEFAULT` | `60` | 子进程默认超时（秒） |
| `EXEC_TIMEOUT_MAX` | `180` | 子进程超时上限（秒） |
| `EXEC_CONCURRENCY` | `2` | 并发执行的子进程上限 |

### 5.5 运行

| 变量 | 默认值 | 含义 |
|---|---|---|
| `MAX_STEPS` | `6` | 单次问答最多决策步数，超过即终止 |
| `MODEL_TIMEOUT` | `120` | 单次模型调用超时（秒） |
| `RETRIEVE_TOP_K` | `5` | 检索默认返回条数 |
| `LOG_LEVEL` | `INFO` | 日志级别 |

> **技能也能读到 `.env`**：技能以独立进程运行时会自动加载项目根 `.env`（`skills/_shared/env.py`），
> 所以命令行直接跑技能（如 `python skills/rule_match/run.py ...`）同样能连上本地模型与数据库。

---

## 6. 快速开始

```bash
# 1. 安装依赖（默认走清华源，见 pyproject.toml 的 [[tool.uv.index]]）
uv sync

# 2. 复制并检查配置
cp .env.example .env

# 3. 初始化数据库（幂等，创建 6 张业务/切片表 + 向量表）
uv run python -m db.init_db

# 4. （可选）启动本地 Laya 兼容决策服务
uv run python -m core.local_laya
# Windows 也可双击 scripts_start_local_laya.bat

# 5. 启动主服务（另开一个终端）
uv run python main.py            # 开发：Flask 内置服务器
uv run python scripts/serve.py   # 生产：waitress 多线程 WSGI
```

浏览器打开 **http://127.0.0.1:8000**，界面分四个视图（顶部导航切换，支持 `#chat` / `#rule` / `#case` / `#settings` 直接跳转，视图内页签也可直达，如 `#rule:rule_matrix`）：

| 视图 | 用途 |
|---|---|
| 对话 | 提问、查看结论与右侧参考依据；`?ask=你的问题` 可直接带问题进入并自动提问 |
| 规则库 | 「资料目录」浏览原文件树；另有多视图标签：规则条目 / 灾害分类 / 等级分布 / 等级矩阵 / 条款结构 / 标注质量 / 标签总览 |
| 边坡档案库 | 「资料目录」；另有 资料文件 / 边坡清单 / 病害问题 / 治理措施 / 路线分布 / 关系图谱，数据来自解析后的自动标注 |
| 设置 | 选择/添加界面语言，查看三类模型服务的连接状态 |

多视图的设计、数据表、标注规则与接口见 [docs/多视图数据层.md](docs/多视图数据层.md)。

上传走「添加资料」弹层：选择 PDF 后立即返回任务，页面显示排队、处理中、完成或失败，并持续更新进度条。

### 6.1 上传文档入库

点「添加资料」，选择资料类型（规则材料 / 案例材料）、填项目名称、选择 PDF，点「开始处理」。
处理结果显示「完成：整理出 N 个资料片段，M 页未识别」：

- **文本页**：PyMuPDF 坐标抽取 + 栏切分
- **扫描页**：本地 rapidocr OCR（CPU，中文优先）
- **图纸页**：同样走 OCR（图纸文字转曲时 OCR 可读图名/桩号等标签）

> 大型扫描 PDF 的 OCR 是 CPU 密集型任务，不建议在浏览器请求中同步等待。当前实现可完成 OCR，但生产使用应改为后台任务队列，
> 页面通过任务状态查询显示进度。小文件可先用技能命令行验证。

### 6.2 问答

在对话框输入问题，例如：

- 「K1361+560 右侧边坡暴雨工况稳定状态如何？」
- 「六度地震区是否考虑地震工况？」
- 「找同类崩塌工点的防治措施」

答复固定四段：**结论 / 依据 / 说明 / 追踪**。依据里给出条款号与页码，追踪给 `trace_id`，
证据面板展示本轮引用的原文片段。

---

## 7. 技能（可独立调试）

每个技能 = 一份 `SKILL.md`（元数据 + 说明）+ 一个可独立运行的 `run.py`。只保留两件需要进程隔离的事：

| 技能 | 作用 | 单独运行示例 |
|---|---|---|
| `pdf_text_parse` | PDF 文本/OCR 抽取、切块、向量化入库 | `python skills/pdf_text_parse/run.py g347 path/to.pdf case` |
| `rule_match` | 按规则表匹配等级与稳定状态 | `python skills/rule_match/run.py K1361+560-R 崩塌 '{"collapse_type":"坠落式","k":1.27}'` |

技能统一约定：命令行参数进，标准输出只输出一份 JSON，退出码 `0` 成功 / `2` 缺参数 / 其余失败。
标准错误留给调试日志。

### 7.1 规则数据导入

`rule_lib` 初始为空。项目不会从 `resources/` 自动生成规则。实际部署时，应使用经过领域专家审核、带版本和来源定位的规则 JSON，通过显式命令导入：

```bash
uv run python -m db.init_db --rules path/to/approved_rules.json
```

仓库不附带可用于真实判定的规则种子。导入前应核对规则适用范围、标准版本、阈值边界、例外条件和来源页码。`rule_match` 对 `condition_json` 中的结构化条件做匹配；未命中时返回未命中，不由模型补造等级。

---

## 8. API 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/session` | 新建会话 |
| GET | `/api/sessions` | 会话列表（标题、消息数、最近活跃） |
| GET | `/api/sessions/{id}/messages` | 某个会话的全部消息 |
| PATCH | `/api/sessions/{id}` | 重命名会话 |
| DELETE | `/api/sessions/{id}` | 删除会话及其消息 |
| POST | `/api/chat` | 主问答，返回结论/依据/说明/追踪 |
| POST | `/api/chat/stream` | SSE 事件流：start / tool / token / answer / error |
| POST | `/api/upload-pdf` | 接收 PDF，立即创建后台处理任务并返回 `task_id` |
| GET | `/api/upload-tasks/{task_id}` | 查询上传、OCR、切块、索引任务进度（含页级 done/total） |
| GET | `/api/skills` | 列出已加载技能 |
| GET | `/api/models?base_url=` | 列出某个服务上已有的模型，供设置页下拉 |
| GET | `/api/knowledge/parsing` | 仅返回解析中的资源与进度，供前端增量更新 |
| GET | `/api/knowledge/tree` | 项目 → 类型 → 文件 → 页码 的目录树，每层带摘要；解析中的文件带 `parsing.progress` |
| GET | `/api/knowledge/files/{id}` | 单份资料的全部页码与片段 |
| PUT | `/api/knowledge/chunks/{id}` | 修改片段正文，自动留旧版本 |
| DELETE | `/api/knowledge/chunks/{id}` | 删除片段（同步删向量） |
| DELETE | `/api/knowledge/files/{id}` | 删除整份资料及其片段 |
| GET | `/api/knowledge/chunks/{id}/versions` | 片段的历史版本 |
| POST | `/api/knowledge/chunks/{id}/restore` | 回滚到指定版本 |
| GET | `/api/settings` | 模型库、任务分配与有效配置（不含密钥） |
| POST | `/api/models` | 往模型库添加一个模型 |
| PUT | `/api/models/{id}` | 修改模型信息 |
| DELETE | `/api/models/{id}` | 删除模型，任务自动回退到第一个 |
| PUT | `/api/settings` | 保存任务分配，立即热生效 |
| POST | `/api/knowledge/files/{id}/extract-rules` | 把规则库文档抽成结构化规则（条款/条件/等级） |
| GET | `/api/rules` | 列出已抽取的规则 |
| GET | `/api/views?library=rule\|doc` | 多视图清单（含页面渲染类型与占位说明） |
| GET | `/api/views/{view_id}` | 单个视图数据：表格 / 树 / 卡片 / 矩阵，带 `q/group/hazard/family/norm/source/clause/miss` 筛选 |
| GET | `/api/views/dictionaries` | 全量标签字典与等级映射 |
| POST | `/api/views/backfill` | 重跑规则自动标注（幂等） |
| GET/POST | `/api/views/annotate` | 边坡档案库标注覆盖率 / 重跑标注（`force=true` 全量） |
| GET | `/api/workspace/files` | 资料工作台：文件清单（片段/草稿/入库计数） |
| GET | `/api/workspace/files/{id}/drafts` | 文件草稿（支持 `ensure=1` 自动补文件草稿） |
| GET | `/api/paradigms` | 解析范式清单（13 个变体） |
| PATCH | `/api/drafts/{id}` | 修改草稿字段 |
| POST | `/api/drafts/{id}/approve\|reject` | 通过 / 拒绝草稿 |
| POST | `/api/drafts/publish` | 已通过草稿批量入库（勾选 ids） |
| POST | `/api/workspace/files/{id}/publish` | 文件入库（手动） |
| POST | `/api/rules/extract-drafts` | 从标准自动抽取规则草稿 |
| GET | `/api/views/preview` | 条目预览：`kind=rule\|slope&id=` 返回原文片段，可跳到 PDF 对应页 |
| GET | `/api/health` | 装配摘要：技能数、提示词字数、库可读性、向量扩展、模型可达性 |

`/api/health` 是排障入口，返回形如：

```json
{"skills_loaded":4,"load_errors":[],"prompt_chars":1002,
 "db_readable":true,"vec_loaded":true,
 "models":{"laya":true,"embed":true,"gen":true}}
```

`models` 三项为 `true` 表示本地模型服务连通。

---

## 9. 目录结构

```
slope_agent/
├── pyproject.toml / uv.lock     依赖与锁
├── .env.example / README.md
├── main.py                     服务入口
├── prompts/SYSTEM.md           系统提示词（含技能清单占位）
├── tools.py                    工具层（JSON Schema + 实现 + 分发，模型直接调用）
├── tools/                      执行层（executor/parser/guard/result/spec）
├── skills/                     技能层（_shared + 4 技能）
│   └── _shared/                runner / db / embed / ocr / env
├── api/                        接入层（routes_chat/upload/admin/deps）
├── web/                        页面与静态资源
├── db/                         存储层（engine/models/vector/repo/init_db）
├── utils/                      基础工具（pdf/logging/text）
├── data/                       上传原文件 + SQLite 主库 + 开发用规则格式样例
└── tests/                      单元/技能/接口测试
```

---

## 10. `resources/` 参考资料边界

`resources/` 只是研究阶段参考资料，不是运行时数据目录、测试夹具、默认知识库或评测集。程序启动不会扫描它，也不会自动把其中的文件入库。

其中的材料用于帮助开发者理解：

- 不同线路勘察报告和施工图的版式差异；
- 规范、标准、指南和规则条文的来源类型；
- 调查表、属性表、分类体系和研究背景。

正式知识库必须由独立的数据治理流程生成：文档登记、文本切块、来源定位、规则审核、案例结构化和评测集构建都要单独完成。上传接口只处理用户明确选择并提交的文件。

详见项目根目录的 [resources/README.md](../resources/README.md)。

---

## 11. 常见问题

**Q：上传后「完成 0 块」怎么办？**
A：说明整册都是扫描页且 OCR 未生效。检查 `.env` 是否被加载、`rapidocr-onnxruntime` 是否安装
（`uv run python -c "import rapidocr_onnxruntime"`）。本项目已把扫描页走 OCR，197 页整册约 15–20 分钟。

**Q：健康检查里 `models` 全为 false？**
A：Ollama 没启动或没拉模型。执行 `curl http://127.0.0.1:11434/api/tags` 确认服务，再 `ollama pull qwen2.5:7b bge-m3`。

**Q：向量入库报维度不匹配？**
A：`EMBED_MODEL` 的输出维度与 `VEC_DIM` 不一致。bge-m3 是 1024 维；换模型时同步改 `db/vector.py` 的 `VEC_DIM`，
并删除 `data/sqlite/slope.db*` 后重新 `init_db`。

**Q：想换清华源之外的其他源？**
A：改 `pyproject.toml` 的 `[[tool.uv.index]]`，或临时 `uv sync --default-index <url>`。

**Q：推理太慢？**
A：CPU 跑 7B 模型确实慢。可把 `LAYA_MODEL`/`GEN_MODEL` 换成 `qwen2.5:3b`，或让 Ollama 使用 GPU。

---

## 12. 验收口径（来自《方案汇报》）

| 指标 | 门限 |
|---|---|
| 判定类准确率 | ≥ 90% |
| 数值类准确率 | ≥ 95%（零误差） |
| 引用可溯源率 | 100% |
| 证据不足拒答正确率 | ≥ 85% |

## 13. MODULE.md 与扩展模块

项目总说明见 [MODULE.md](MODULE.md)，其中集中描述模块职责、无模型树形 RAG、本地 Laya、模型配置和设置持久化。

新增能力：

- `/api/knowledge/tree`：知识库树 JSON；
- `/api/knowledge/search?q=...`：不依赖外部模型的词法树检索；
- `/api/knowledge/chunks/{id}`：查看片段；
- `/api/settings`：语言、主题和模型供应商偏好 JSON；
- `core/local_laya.py`：可运行的本地规则决策服务；
- 页面增加聊天、知识库、设置三个视图。

## 14. 明确不引入

torch / transformers / sentence-transformers（模型走 Ollama）、chromadb / faiss（向量走 sqlite-vec）、
neo4j（本期不做图谱）、crewai / autogen（与决策外置路线冲突）。
