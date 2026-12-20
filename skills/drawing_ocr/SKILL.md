# drawing_ocr

## META
name: drawing_ocr
desc: 大幅施工图/扫描图纸分块 OCR：把一页切成带重叠的若干块分别识别，再按行去重拼回，适配 A3/A1 大图

## 何时使用

- 施工图、设计图纸这类整页大幅面扫描件，直接整页 OCR 容易漏字或串行；
- `pdf_outline` 在大图上识别效果差，想先单独把文字提出来；
- 只想重做 OCR，不入库。

## 调用方式

exec: python skills/drawing_ocr/run.py
args:
  - file_path:str
  - grid:int?
  - dpi:int?
timeout: 3600

## 步骤

### ocr

逐页渲染并按 `grid×grid` 切块（默认 2×2，块间 8% 重叠），每块单独 OCR，再按阅读顺序合并、去掉重叠造成的重复行。
输出 `data/work/drawing/pages.json`，格式与 `pdf_outline` 的 ocr 步骤一致（`[[页码, 文本], ...]`）。

```bash
python skills/drawing_ocr/run.py ocr 图纸.pdf 2 150
```

### cli

同 `ocr`，默认 2×2、150 DPI：

```bash
python skills/drawing_ocr/run.py cli 图纸.pdf
```

## 与后续步骤衔接

`pages.json` 可以直接交给 `pdf_outline` 的后续步骤继续：

```bash
python skills/pdf_outline/run.py clean --work data/work/drawing
python skills/pdf_outline/run.py outline --work data/work/drawing
python skills/pdf_outline/run.py chunk --work data/work/drawing
```

## 约束

- 分块是为了提升识别率，不改变原文顺序；
- 同一行被两块同时识别时只保留一次；
- 单页 OCR 失败时保留空文本并计数，不中断整本。
