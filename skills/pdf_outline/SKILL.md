# pdf_outline

## META
name: pdf_outline
desc: 把 PDF 整理成「提纲 + 概要 + 分片」：全文 OCR、大模型纠错排版、生成章节提纲，再按概要分片入库

## 何时使用

- 用户上传了一份新 PDF，需要进知识库；
- 某份资料整理得不好（乱码、段落混乱、没有提纲），需要重新整理；
- 只想重跑其中某一步（比如只重做提纲、只重做分片），不改数据库。

## 调用方式

exec: python skills/pdf_outline/run.py
args:
  - project_id:str
  - file_path:str
  - doc_type:str?
  - original_name:str?
  - library:str?
timeout: 7200

不带子命令时按上面的 args 执行**完整流程**（等价于 `ingest`）。
也可以先用 `###` 里的子命令只跑某一步，中间结果落在 `--work` 目录。

## 步骤

### ocr

把 PDF 每页渲染成图片后 OCR：默认走云端 `qwen3.5-ocr`（约 2–4 秒/页，2 路并发），
失败才回退本地 RapidOCR；不读 PDF 文字层，从根上避免缺字乱码。
相关配置：`OCR_PROVIDER=cloud|local`、`OCR_MODEL`、`OCR_BASE_URL`、`OCR_CONCURRENCY`。

```bash
python skills/pdf_outline/run.py ocr <file.pdf> --work data/work/demo
# 输出：<work>/pages.json = [[页码, 文本], ...]
```

### clean

去页码、页眉页脚、乱码行。只把「短行」判为页眉页脚，避免误删正文。

```bash
python skills/pdf_outline/run.py clean --work data/work/demo
# 输出：<work>/cleaned.json
```

### normalise

可选步骤（默认关闭，`NORMALISE_ENABLED=1` 打开）：把 OCR 正文分批交给大模型纠错排版。
**文档正文会作为提示词的一部分发送**；模型输出不足原文四成判为失败，保留原文。
云端 OCR 的文本已经足够干净时，跳过这一步更快、也不会被模型的“总结癖”带偏。

```bash
python skills/pdf_outline/run.py normalise --work data/work/demo
# 输出：<work>/normalised.json
```

### outline

把整理后的段落编号后交给模型，输出章节 JSON（标题 / 概要 / 段落编号）；失败时按每 3 页兜底。

```bash
python skills/pdf_outline/run.py outline --work data/work/demo
# 输出：<work>/outline.json
```

### chunk

按章节切分：一节一个信息单元，长节再按段落切，但共用同一条概要，并记录覆盖的页码。

```bash
python skills/pdf_outline/run.py chunk --work data/work/demo
# 输出：<work>/chunks.json
```

### ingest

完整流程：ocr → clean → normalise → outline → chunk → 写库（片段 / 向量 / 提纲文件）。
上传接口调用的就是这一步。

```bash
python skills/pdf_outline/run.py ingest <project_id> <file.pdf> case 名称.pdf doc
```

## 落库结果

- `doc_chunk`：每片一段正文，`summary` 用所属章节的概要，`page/page_end` 是该片覆盖的页码范围；
- `doc_chunk_vec`：每片一条向量（编码服务不可用时跳过，并在结果里标 `vectors_skipped`）；
- `data/outlines/<file_id>.json`：章节 → 概要 → 页码 → 片段 id；
- `file_meta.outline_path` / `file_meta.summary`：指向上面的提纲文件。

## 约束

- 任何阶段都不允许把 OCR 原始乱码写进知识库；
- 模型不可用时逐级降级：纠错失败用清洗后原文，提纲失败按页兜底，概要失败用抽取式；
- 每页、每批前检查取消标志，取消时删除本次已写入的内容。
