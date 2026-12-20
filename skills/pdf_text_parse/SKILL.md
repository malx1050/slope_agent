# pdf_text_parse

## META
name: pdf_text_parse
type: python
exec: python skills/pdf_text_parse/run.py
args:
  - project_id:str
  - file_path:str
  - doc_type:str?
  - original_name:str?
desc: 解析PDF文本并切片入库（文本页直抽，扫描页/图纸页本地OCR）
when: 上传新PDF或要求重建知识库时调用
output: 标准输出为JSON，含入库条数、OCR页数、失败页清单
constraint: 只做文本抽取与OCR，不做表格结构还原、不做数值抄录、不解析图片语义
timeout: 3600
enabled: true

## 说明
页级分类后分派：文本页用 PyMuPDF 坐标抽取+栏切分；扫描页/图纸页用本地 rapidocr 做 OCR（CPU，中文优先）。
OCR 后仍无文字的页面如实记为失败页，不猜测内容。扫描件整册入库耗时较长，timeout 放宽到 3600s。
