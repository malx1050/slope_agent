"""业务表模型（SQLAlchemy 2.0）。

解决：以模型即表结构，覆盖五张业务表（对齐方案 §8.1）+ 文档切片表。
边界：只定义表结构与类型，读写封装在 repo.py，向量在 vector.py。
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import DateTime, Float, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def _utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class FileMeta(Base):
    """登记上传文件与原文件路径。"""

    __tablename__ = "file_meta"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    file_name: Mapped[str] = mapped_column(String(255))
    file_type: Mapped[str] = mapped_column(String(16), default="pdf")
    file_path: Mapped[str] = mapped_column(String(512))
    project_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    doc_type: Mapped[str | None] = mapped_column(String(16), nullable=True)  # rule / case
    library: Mapped[str] = mapped_column(String(16), default="doc")
    outline_path: Mapped[str | None] = mapped_column(String(255), nullable=True)  # rule / doc
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)  # 整份资料的归纳
    upload_time: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    # ---- 文件范式字段（P1 新增）----
    standard_level: Mapped[str | None] = mapped_column(String(16), nullable=True)  # 国标/行标/团标/地方/其他
    doc_role: Mapped[str | None] = mapped_column(String(32), nullable=True)  # 资料类型
    standard_no: Mapped[str | None] = mapped_column(String(64), nullable=True)
    pages: Mapped[int | None] = mapped_column(Integer, nullable=True)
    image_pages: Mapped[int | None] = mapped_column(Integer, nullable=True)
    image_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    formula_chunks: Mapped[int | None] = mapped_column(Integer, nullable=True)
    extract_status: Mapped[str | None] = mapped_column(String(16), nullable=True)  # running/done/failed
    extract_drafts: Mapped[int | None] = mapped_column(Integer, nullable=True)
    extract_note: Mapped[str | None] = mapped_column(String(255), nullable=True)
    extract_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="active")


class Session(Base):
    """会话生命周期。"""

    __tablename__ = "session"

    session_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    title: Mapped[str | None] = mapped_column(String(120), nullable=True)
    user_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    last_active_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, onupdate=_utcnow)


class ChatHistory(Base):
    """逐轮留痕，含状态快照。"""

    __tablename__ = "chat_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(String(64), index=True)
    role: Mapped[str] = mapped_column(String(16))
    content: Mapped[str] = mapped_column(Text)
    state_snapshot: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON
    trace_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class RuleLib(Base):
    """规则条目，条件结构化（condition_json）。

    多视图字段：file_meta_id 关联出处文件；hazard_* 为主灾害分类（精细粒度）；
    level_* 为主等级归一结果（等级族 / 原文 / 归一等级 / 级别序）。多族等级细节
    存 rule_tag，此处保存主族便于列表与矩阵直接呈现。
    """

    __tablename__ = "rule_lib"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    rule_code: Mapped[str] = mapped_column(String(64), index=True)
    rule_text: Mapped[str] = mapped_column(Text)
    source_spec: Mapped[str | None] = mapped_column(String(128), nullable=True)
    clause_no: Mapped[str | None] = mapped_column(String(64), nullable=True)
    condition_json: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON
    risk_level: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="active")
    # ---- 多视图标注（P1 新增，旧库由迁移 ALTER 补充）----
    file_meta_id: Mapped[int | None] = mapped_column(Integer, index=True, nullable=True)
    hazard_type: Mapped[str | None] = mapped_column(String(32), index=True, nullable=True)
    hazard_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    level_family: Mapped[str | None] = mapped_column(String(32), index=True, nullable=True)
    level_raw: Mapped[str | None] = mapped_column(String(128), nullable=True)
    level_norm: Mapped[str | None] = mapped_column(String(32), nullable=True)
    level_rank: Mapped[int | None] = mapped_column(Integer, nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    # ---- 规则范式字段（P1 新增）----
    standard_level: Mapped[str | None] = mapped_column(String(16), nullable=True)
    standard_no: Mapped[str | None] = mapped_column(String(64), nullable=True)
    ordinal: Mapped[int | None] = mapped_column(Integer, nullable=True)
    applicable_object: Mapped[str | None] = mapped_column(String(128), nullable=True)
    conclusion: Mapped[str | None] = mapped_column(String(255), nullable=True)
    rule_type: Mapped[str | None] = mapped_column(String(16), nullable=True)  # judge/grade/treat


class DictTag(Base):
    """标签字典：灾害 / 病害问题 / 治理措施 / 角色 / 等级族，全库唯一口径。

    多视图的“分类”树以此表为准，前端只呈现数据。
    """

    __tablename__ = "dict_tag"
    __table_args__ = (UniqueConstraint("tag_type", "code", name="uq_dict_tag"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tag_type: Mapped[str] = mapped_column(String(24), index=True)  # hazard / issue / measure / role / level_family
    code: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(64))
    parent_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    sort: Mapped[int] = mapped_column(Integer, default=0)
    color: Mapped[str | None] = mapped_column(String(16), nullable=True)
    description: Mapped[str | None] = mapped_column(String(255), nullable=True)


class LevelMap(Base):
    """等级映射：某一等级族下，原文表述 → 归一等级（多对一，保原文粒度）。"""

    __tablename__ = "level_map"
    __table_args__ = (UniqueConstraint("family", "raw_value", name="uq_level_map"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    family: Mapped[str] = mapped_column(String(32), index=True)  # 危险性 / 发育程度 / 危害程度 / ...
    raw_value: Mapped[str] = mapped_column(String(64))
    norm_code: Mapped[str] = mapped_column(String(32), index=True)
    norm_name: Mapped[str | None] = mapped_column(String(32), nullable=True)
    rank: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_spec: Mapped[str | None] = mapped_column(String(128), nullable=True)
    note: Mapped[str | None] = mapped_column(String(255), nullable=True)


class RuleTag(Base):
    """规则的多维标签（一个规则可挂多族等级 / 多灾害）。"""

    __tablename__ = "rule_tag"
    __table_args__ = (UniqueConstraint("rule_id", "tag_type", "tag_code", name="uq_rule_tag"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    rule_id: Mapped[int] = mapped_column(Integer, index=True)
    tag_type: Mapped[str] = mapped_column(String(24), index=True)  # hazard / level / issue / measure
    tag_code: Mapped[str] = mapped_column(String(64))
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    source: Mapped[str] = mapped_column(String(16), default="auto")  # auto / manual
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class ChunkTag(Base):
    """片段的多维标签（P2 标注阶段写入；视图层直接消费）。"""

    __tablename__ = "chunk_tag"
    __table_args__ = (UniqueConstraint("chunk_id", "tag_type", "tag_code", name="uq_chunk_tag"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    chunk_id: Mapped[int] = mapped_column(Integer, index=True)
    tag_type: Mapped[str] = mapped_column(String(24), index=True)
    tag_code: Mapped[str] = mapped_column(String(64))
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    source: Mapped[str] = mapped_column(String(16), default="auto")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class Slope(Base):
    """边坡实体（P2 抽取）：一路线 + 桩号 + 灾害类型构成最细粒度。"""

    __tablename__ = "slope"
    __table_args__ = (UniqueConstraint("file_meta_id", "code", name="uq_slope_code"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    file_meta_id: Mapped[int] = mapped_column(Integer, index=True)
    project_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    code: Mapped[str] = mapped_column(String(64))  # K185+255-滑坡 等
    name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    route: Mapped[str | None] = mapped_column(String(64), nullable=True)  # G209 / 第三师 …
    station: Mapped[str | None] = mapped_column(String(128), nullable=True)  # 桩号
    hazard_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    risk_level: Mapped[str | None] = mapped_column(String(32), nullable=True)
    level_family: Mapped[str | None] = mapped_column(String(32), nullable=True)
    level_norm: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="active")
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    # ---- 边坡范式字段（P1 新增）----
    basic_info: Mapped[str | None] = mapped_column(Text, nullable=True)
    damage_features: Mapped[str | None] = mapped_column(Text, nullable=True)
    cause_mechanism: Mapped[str | None] = mapped_column(Text, nullable=True)
    stability: Mapped[str | None] = mapped_column(Text, nullable=True)
    risk_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    risk_level_norm: Mapped[str | None] = mapped_column(String(16), nullable=True)  # 高/中/低/待评估


class SlopeSource(Base):
    """边坡实体证据来源：出自哪一章 / 哪些片段，供溯源与自动重标。"""

    __tablename__ = "slope_source"
    __table_args__ = (UniqueConstraint("slope_id", "source_type", "chunk_id", name="uq_slope_source"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    slope_id: Mapped[int] = mapped_column(Integer, index=True)
    source_type: Mapped[str] = mapped_column(String(16))  # chapter / chunk / rule
    chunk_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    node_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    note: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class Paradigm(Base):
    """解析范式：绑定现有表与视图，声明字段来源、校验与发布映射。"""

    __tablename__ = "paradigm"

    id: Mapped[str] = mapped_column(String(48), primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    target: Mapped[str] = mapped_column(String(16))  # file / structure / rule / slope
    table_name: Mapped[str] = mapped_column(String(32))
    view_name: Mapped[str | None] = mapped_column(String(48), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    spec_json: Mapped[str] = mapped_column(Text, default="{}")
    enabled: Mapped[int] = mapped_column(Integer, default=1)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=_utcnow, server_default=text("CURRENT_TIMESTAMP")
    )


class DraftBatch(Base):
    """一次解析产生的草稿批次。"""

    __tablename__ = "draft_batch"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    file_id: Mapped[int] = mapped_column(Integer, index=True)
    library: Mapped[str] = mapped_column(String(16))  # rule / doc
    status: Mapped[str] = mapped_column(String(16), default="draft")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class DraftItem(Base):
    """草稿条目：按范式承载未发布内容与片段引用。"""

    __tablename__ = "draft_item"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    batch_id: Mapped[int | None] = mapped_column(Integer, index=True, nullable=True)
    file_id: Mapped[int | None] = mapped_column(Integer, index=True, nullable=True)
    paradigm_id: Mapped[str] = mapped_column(String(48), index=True)
    target: Mapped[str] = mapped_column(String(16))  # file / structure / rule / slope
    title: Mapped[str | None] = mapped_column(String(200), nullable=True)
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    chunk_refs: Mapped[str] = mapped_column(Text, default="[]")
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(String(16), index=True, default="draft")  # draft/approved/rejected/superseded
    published_table: Mapped[str | None] = mapped_column(String(32), nullable=True)
    published_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    note: Mapped[str | None] = mapped_column(String(255), nullable=True)
    reviewer: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class EntityChunk(Base):
    """正式实体与片段的引用（片段为主标号）。"""

    __tablename__ = "entity_chunk"
    __table_args__ = (UniqueConstraint("entity_type", "entity_id", "chunk_id", name="uq_entity_chunk"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    entity_type: Mapped[str] = mapped_column(String(16), index=True)  # rule / slope / file
    entity_id: Mapped[int] = mapped_column(Integer, index=True)
    chunk_id: Mapped[int] = mapped_column(Integer, index=True)
    quote: Mapped[str | None] = mapped_column(Text, nullable=True)
    page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class OtherRule(Base):
    """其他规则文本（条/款/说明等未结构化规则），归入规则库。"""

    __tablename__ = "other_rule"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    file_id: Mapped[int | None] = mapped_column(Integer, index=True, nullable=True)
    title: Mapped[str] = mapped_column(String(200))
    text_type: Mapped[str | None] = mapped_column(String(24), nullable=True)
    applicable_object: Mapped[str | None] = mapped_column(String(160), nullable=True)
    source_spec: Mapped[str | None] = mapped_column(String(200), nullable=True)
    conclusion: Mapped[str | None] = mapped_column(String(200), nullable=True)
    content: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class InfoItem(Base):
    """其他资讯（通知/制度/新闻/监测等），归入边坡档案库。"""

    __tablename__ = "info_item"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    file_id: Mapped[int | None] = mapped_column(Integer, index=True, nullable=True)
    slope_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    title: Mapped[str] = mapped_column(String(200))
    info_type: Mapped[str | None] = mapped_column(String(24), nullable=True)
    source_org: Mapped[str | None] = mapped_column(String(120), nullable=True)
    info_date: Mapped[str | None] = mapped_column(String(24), nullable=True)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    content: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class ViewMeta(Base):
    """多视图注册表：视图定义落在库里，前端按 spec 渲染（新增视图无需改代码）。

    spec_json 保存 {columns, filters, description, pending} 等完整定义；enabled=0 时隐藏。
    """

    __tablename__ = "view_meta"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    library: Mapped[str] = mapped_column(String(16), index=True)
    title: Mapped[str] = mapped_column(String(64))
    icon: Mapped[str | None] = mapped_column(String(16), nullable=True)
    render: Mapped[str] = mapped_column(String(16), default="table")
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    sort: Mapped[int] = mapped_column(Integer, default=0)
    enabled: Mapped[int] = mapped_column(Integer, default=1)
    spec_json: Mapped[str] = mapped_column(Text, default="{}")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=_utcnow, server_default=text("CURRENT_TIMESTAMP")
    )


class TraceLog(Base):
    """每次执行一行，用于审计。"""

    __tablename__ = "trace_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    trace_id: Mapped[str] = mapped_column(String(64), index=True)
    action: Mapped[str] = mapped_column(String(32))
    target: Mapped[str | None] = mapped_column(String(255), nullable=True)
    args_digest: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(16))
    cost_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class DocChunk(Base):
    """文档切片：保存原文、序号与来源（对齐方案 §8.2）。"""

    __tablename__ = "doc_chunk"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    file_meta_id: Mapped[int] = mapped_column(Integer, index=True)
    project_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    chunk_idx: Mapped[int] = mapped_column(Integer)
    chunk_text: Mapped[str] = mapped_column(Text)
    page: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 起始页，支撑溯源
    page_end: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 结束页（跨页片段）
    tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 近似 token 数
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)  # 片段摘要（目录用）
    clause: Mapped[str | None] = mapped_column(String(64), nullable=True)
    node_id: Mapped[int | None] = mapped_column(Integer, index=True, nullable=True)  # 条款号，最佳努力抽取
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=_utcnow, onupdate=_utcnow, server_default=text("CURRENT_TIMESTAMP")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class OutlineNode(Base):
    """文件内部的大纲节点：章 / 节 / 条，片段挂在最末一级。"""

    __tablename__ = "outline_node"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    file_meta_id: Mapped[int] = mapped_column(Integer, index=True)
    parent_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    level: Mapped[int] = mapped_column(Integer)  # 1=章 2=节 3=条
    number: Mapped[str] = mapped_column(String(32), default="")
    title: Mapped[str] = mapped_column(String(200), default="")
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    page_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    page_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sort: Mapped[int] = mapped_column(Integer, default=0)
    # ---- 多视图语义标注（P2 标注阶段写入，P1 先建列保证 create_all 一致）----
    node_type: Mapped[str | None] = mapped_column(String(32), nullable=True)  # chapter/section/clause/slope/chunk
    slope_id: Mapped[int | None] = mapped_column(Integer, index=True, nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    is_virtual: Mapped[int] = mapped_column(Integer, default=0)


class Revision(Base):
    """任意实体的版本链：片段 / 规则 / 资料，一条一个快照。"""

    __tablename__ = "revision"
    __table_args__ = (UniqueConstraint("entity_type", "entity_id", "rev", name="uq_revision_rev"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    entity_type: Mapped[str] = mapped_column(String(16), index=True)
    entity_id: Mapped[int] = mapped_column(Integer, index=True)
    rev: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(16), default="update")
    snapshot: Mapped[str] = mapped_column(Text)
    message: Mapped[str | None] = mapped_column(String(300), nullable=True)
    author: Mapped[str | None] = mapped_column(String(64), nullable=True)
    parent_rev: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class ChunkVersion(Base):
    """片段历史版本，用于人工修订留痕与回滚。"""

    __tablename__ = "chunk_version"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    chunk_id: Mapped[int] = mapped_column(Integer, index=True)
    version: Mapped[int] = mapped_column(Integer)
    chunk_text: Mapped[str] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(String(255), nullable=True)
    editor: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class ChatRun(Base):
    """一次问答的后台运行；前端按 run_id 断点续播。"""

    __tablename__ = "chat_run"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    session_id: Mapped[str] = mapped_column(String(40), index=True)
    question: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="running")  # running/done/failed
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class ChatEvent(Base):
    """运行过程中的增量事件（token/tool/answer），按 seq 重放。"""

    __tablename__ = "chat_event"
    __table_args__ = (UniqueConstraint("run_id", "seq", name="uq_chat_event_seq"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(40), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    type: Mapped[str] = mapped_column(String(24))
    payload: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
