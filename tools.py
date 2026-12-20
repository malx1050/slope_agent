"""Agent 可调用工具：一份 JSON Schema + 实现 + 分发。

这是智能体唯一的工具入口。模型通过 OpenAI 原生 function calling 选择工具，
本模块负责把参数落到技能子进程或本地查询上，并把结果整理成统一结构。

返回结构：
    {"ok": bool, "summary": str, "data": {...}, "evidence": [...]}
- summary 用于回填给模型，控制上下文长度；
- evidence 用于前端「参考依据」面板，含资料名、页码、摘录。
"""

from __future__ import annotations

import json
from pathlib import Path

# ---------------------------------------------------------------- 工具定义

TOOLS: list[dict] = [
    {
        "type": "function",
        "function": {
            "name": "rag_retrieve",
            "description": "按语义检索已入库的标准条款与工程报告段落。需要引用条文、找相似工点时使用。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "检索问题或关键词"},
                    "top_k": {"type": "integer", "description": "返回条数，默认 5", "default": 5},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "rule_match",
            "description": "按规则库判定稳定状态或风险等级。只有需要给出等级结论时才调用。",
            "parameters": {
                "type": "object",
                "properties": {
                    "slope_no": {"type": "string", "description": "工点编号，如 K1361+560-R"},
                    "hazard_type": {"type": "string", "description": "灾害类型，如 崩塌、滑坡、边坡"},
                    "params": {
                        "type": "object",
                        "description": "判定参数，如 {\"collapse_type\":\"坠落式\",\"k\":1.27}",
                        "additionalProperties": True,
                    },
                },
                "required": ["slope_no", "hazard_type", "params"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "risk_assess",
            "description": "结合规则库与相似工点给出风险等级、依据与措施。需要判断某工点风险时使用。",
            "parameters": {
                "type": "object",
                "properties": {
                    "slope_no": {"type": "string", "description": "工点编号，如 K2388+976"},
                    "hazard_type": {"type": "string", "description": "灾害类型，如 崩塌、滑坡"},
                    "params": {"type": "object", "description": "已知参数，如高度、坡度、岩性"},
                },
                "required": ["slope_no", "hazard_type"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "outline_edit",
            "description": "编辑资料内部的大纲：新建章/节/条、改名、删除。用户要求调整目录结构时使用。",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["create", "rename", "delete"]},
                    "file_id": {"type": "integer", "description": "资料 id（create 时需要）"},
                    "node_id": {"type": "integer", "description": "节点 id（rename/delete 时需要）"},
                    "parent_id": {"type": "integer", "description": "父节点 id，留空表示章"},
                    "title": {"type": "string", "description": "标题"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "knowledge_search",
            "description": "关键词检索已入库文本，不需要模型，速度快。适合精确词查询。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "关键词"},
                    "top_k": {"type": "integer", "description": "返回条数，默认 8", "default": 8},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "knowledge_tree",
            "description": "查看知识库目录结构：资料类型 → 文件 → 页码 → 片段数。当用户问「有哪些资料」时使用。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "chat_memory",
            "description": "读取当前会话的历史摘要，用于延续多轮上下文。",
            "parameters": {
                "type": "object",
                "properties": {
                    "session_id": {"type": "string", "description": "会话标识"},
                    "limit": {"type": "integer", "description": "读取条数，默认 10", "default": 10},
                },
                "required": ["session_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "skill_guide",
            "description": "查看某个技能的完整说明：可用步骤、参数、约束。先用它读细节，再决定调用哪一步。",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "技能名，如 pdf_outline"},
                },
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "skill_step",
            "description": "按步骤调用技能（例如 pdf_outline 的 ocr / clean / normalise / outline / chunk），只做指定的一步，不跑全流程。",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "技能名"},
                    "step": {"type": "string", "description": "步骤名，见 skill_guide"},
                    "args": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "该步骤的命令行参数，按顺序给出",
                    },
                },
                "required": ["name", "step"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "pdf_text_parse",
            "description": "把 PDF 整理成提纲并写入知识库（全文 OCR、模型纠错排版、按概要分片）。通常由上传接口触发，模型一般不需要主动调用。",
            "parameters": {
                "type": "object",
                "properties": {
                    "project_id": {"type": "string", "description": "项目标识"},
                    "file_path": {"type": "string", "description": "文件路径"},
                    "doc_type": {"type": "string", "enum": ["rule", "case"], "description": "资料类型"},
                    "original_name": {"type": "string", "description": "原始文件名，用于展示"},
                    "library": {"type": "string", "enum": ["rule", "doc"], "description": "归入规则库还是资料库"},
                },
                "required": ["project_id", "file_path"],
            },
        },
    },
]


# ---------------------------------------------------------------- 工具实现


def _evidence_of(chunks: list[dict]) -> list[dict]:
    return [
        {
            "spec": c.get("spec"),
            "page": c.get("page"),
            "clause": c.get("clause"),
            "text": (c.get("text") or "")[:180],
            "chunk_id": c.get("chunk_id"),
        }
        for c in chunks
        if c.get("text") or c.get("page") is not None
    ]


def _embed_query(ctx, text: str) -> list[float] | None:
    """直接调编码服务，失败返回 None（调用方降级到关键词检索提示）。"""
    import httpx

    base = (ctx.settings.embed_base_url or "").rstrip("/")
    if not base:
        return None
    host = httpx.URL(base).host or ""
    trust_env = host not in {"127.0.0.1", "localhost", "::1", "0.0.0.0"}
    try:
        with httpx.Client(timeout=10, trust_env=trust_env) as client:
            resp = client.post(
                f"{base}/embeddings",
                json={"model": ctx.settings.embed_model, "input": [text]},
            )
            resp.raise_for_status()
            return resp.json()["data"][0]["embedding"]
    except Exception:  # noqa: BLE001 - 编码服务不可用时由上层提示
        return None


def _rag_retrieve(ctx, args: dict) -> dict:
    from db.models import DocChunk, FileMeta
    from db.vector import open_store

    query = (args.get("query") or "").strip()
    if not query:
        return {"ok": False, "summary": "缺少 query 参数", "data": {}, "evidence": []}
    top_k = int(args.get("top_k") or ctx.settings.retrieve_top_k)

    vector = _embed_query(ctx, query)
    if vector is None:
        return {
            "ok": False,
            "summary": "编码服务不可用，暂时无法做语义检索",
            "data": {},
            "evidence": [],
        }

    store, _ = open_store(ctx.settings.sqlite_path)
    try:
        hits = store.knn(vector, top_k)
    finally:
        store.conn.close()

    chunks: list[dict] = []
    sess = ctx.session_factory()
    try:
        for chunk_id, similarity in hits:
            row = sess.get(DocChunk, chunk_id)
            if row is None:
                continue
            meta = sess.get(FileMeta, row.file_meta_id)
            chunks.append(
                {
                    "chunk_id": chunk_id,
                    "text": row.chunk_text,
                    "page": row.page,
                    "clause": row.clause,
                    "similarity": similarity,
                    "spec": meta.file_name if meta else None,
                    "doc_type": meta.doc_type if meta else None,
                }
            )
    finally:
        sess.close()

    return {
        "ok": True,
        "summary": f"检索到 {len(chunks)} 条相关段落。",
        "data": {"chunks": chunks},
        "evidence": _evidence_of(chunks),
    }


def _rule_match(ctx, args: dict) -> dict:
    slope_no = (args.get("slope_no") or "").strip()
    hazard_type = (args.get("hazard_type") or "").strip()
    params = args.get("params") or {}
    if not slope_no or not hazard_type:
        return {"ok": False, "summary": "缺少 slope_no 或 hazard_type", "data": {}, "evidence": []}

    result = ctx.executor.run_skill(
        "rule_match", [slope_no, hazard_type, json.dumps(params, ensure_ascii=False)]
    )
    data = result.data or {}
    if result.status == "need_input":
        missing = data.get("missing") or []
        return {
            "ok": False,
            "summary": f"缺少判定参数：{', '.join(missing) or '未知'}",
            "data": {"missing": missing},
            "evidence": [],
        }
    if result.status != "ok":
        return {"ok": False, "summary": "规则匹配失败", "data": data, "evidence": []}

    matched = data.get("matched")
    level = data.get("level")
    basis = data.get("basis") or {}
    summary = (
        f"命中规则：{data.get('hit')}，判定为 {level}。"
        if matched
        else "规则库未命中，无法给出等级。"
    )
    evidence = []
    if matched and (basis.get("clause") or basis.get("spec")):
        evidence.append(
            {
                "spec": basis.get("spec"),
                "clause": basis.get("clause"),
                "page": None,
                "text": data.get("hit"),
            }
        )
    return {
        "ok": True,
        "summary": summary,
        "data": {"matched": matched, "level": level, "grade": data.get("grade"), "hit": data.get("hit"), "basis": basis},
        "evidence": evidence,
    }


def _knowledge_search(ctx, args: dict) -> dict:
    from core.tree_rag import lexical_search

    query = (args.get("query") or "").strip()
    if not query:
        return {"ok": False, "summary": "缺少 query 参数", "data": {}, "evidence": []}
    top_k = int(args.get("top_k") or 8)

    sess = ctx.session_factory()
    try:
        rows = lexical_search(sess, query, top_k)
    finally:
        sess.close()
    return {
        "ok": True,
        "summary": f"关键词命中 {len(rows)} 条。",
        "data": {"results": rows},
        "evidence": _evidence_of(rows),
    }


def _knowledge_tree(ctx, args: dict) -> dict:
    from core.tree_rag import build_tree, count_leaves

    sess = ctx.session_factory()
    try:
        tree = build_tree(sess)
    finally:
        sess.close()

    lines = []
    for file_node in tree.get("children", []):
        lines.append(f"{file_node['label']}（{count_leaves(file_node)} 段）")
    summary = "\n".join(lines) if lines else "知识库为空。"
    return {"ok": True, "summary": summary, "data": {"tree": tree}, "evidence": []}


def _chat_memory(ctx, args: dict) -> dict:
    from sqlalchemy import select

    from db.models import ChatHistory

    session_id = (args.get("session_id") or "").strip()
    if not session_id:
        return {"ok": False, "summary": "缺少 session_id", "data": {}, "evidence": []}
    limit = int(args.get("limit") or 10)

    sess = ctx.session_factory()
    try:
        rows = list(
            sess.scalars(
                select(ChatHistory)
                .where(ChatHistory.session_id == session_id)
                .order_by(ChatHistory.id.desc())
                .limit(limit)
            )
        )
    finally:
        sess.close()

    turns = [
        {"role": r.role, "content": (r.content or "")[:200]} for r in reversed(rows)
    ]
    summary = " | ".join(f"{t['role']}: {t['content']}" for t in turns)[:1000]
    return {
        "ok": True,
        "summary": summary or "（没有历史记录）",
        "data": {"session_id": session_id, "turns": len(turns), "summary": summary},
        "evidence": [],
    }


def _skill_guide(ctx, args: dict) -> dict:
    name = (args.get("name") or "").strip()
    spec = ctx.executor.registry.get(name)
    if spec is None:
        return {"ok": False, "summary": f"没有这个技能：{name}", "data": {}, "evidence": []}
    body = spec.body or ""
    return {
        "ok": True,
        "summary": f"{spec.name}：{spec.desc}；可用步骤 {', '.join(spec.steps) or '完整流程'}",
        "data": {"name": spec.name, "desc": spec.desc, "steps": spec.steps, "body": body},
        "evidence": [],
    }


def _skill_step(ctx, args: dict) -> dict:
    name = (args.get("name") or "").strip()
    step = (args.get("step") or "").strip()
    extra = args.get("args") or []
    if not isinstance(extra, list):
        extra = [str(extra)]
    spec = ctx.executor.registry.get(name)
    if spec is None:
        return {"ok": False, "summary": f"没有这个技能：{name}", "data": {}, "evidence": []}
    if step not in spec.steps and step != "ingest":
        return {
            "ok": False,
            "summary": f"{name} 没有步骤 {step}；可用：{', '.join(spec.steps) or 'ingest'}",
            "data": {},
            "evidence": [],
        }

    env_extra = {}
    task_id = getattr(ctx, "task_id", None)
    if task_id:
        env_extra = {"SLOPE_TASK_ID": task_id, "SLOPE_PROGRESS_DIR": "data/progress"}
    result = ctx.executor.run_skill_step(name, [step, *[str(x) for x in extra]], env_extra=env_extra)
    if result.status != "ok":
        return {
            "ok": False,
            "summary": f"{name} {step} 失败：{(result.data or {}).get('message') or result.status}",
            "data": result.data or {},
            "evidence": [],
        }
    return {
        "ok": True,
        "summary": f"{name} {step} 完成：{result.data}",
        "data": result.data or {},
        "evidence": [],
    }


def _pdf_text_parse(ctx, args: dict) -> dict:
    project_id = (args.get("project_id") or "").strip()
    file_path = (args.get("file_path") or "").strip()
    if not project_id or not file_path:
        return {"ok": False, "summary": "缺少 project_id 或 file_path", "data": {}, "evidence": []}
    if not Path(file_path).exists():
        return {"ok": False, "summary": f"文件不存在：{file_path}", "data": {}, "evidence": []}

    call_args = [project_id, file_path]
    if args.get("doc_type"):
        call_args.append(str(args["doc_type"]))
    else:
        call_args.append("")
    if args.get("original_name"):
        call_args.append(str(args["original_name"]))
    if args.get("library"):
        call_args.append(str(args["library"]))
    env_extra = {}
    task_id = getattr(ctx, "task_id", None)
    if task_id:
        env_extra = {"SLOPE_TASK_ID": task_id, "SLOPE_PROGRESS_DIR": "data/progress"}
    result = ctx.executor.run_skill("pdf_outline", call_args, env_extra=env_extra)
    if result.status != "ok":
        detail = (result.data or {}).get("message") or (result.data or {}).get("error") or ""
        return {
            "ok": False,
            "summary": f"解析失败：{detail}" if detail else "解析失败",
            "data": result.data,
            "evidence": [],
        }

    data = result.data or {}
    if data.get("cancelled"):
        return {"ok": False, "summary": "任务已取消，未写入任何片段。", "data": data, "evidence": []}
    return {
        "ok": True,
        "summary": (
            f"整理完成：{data.get('sections', 0)} 章 / {data.get('chunks', 0)} 个片段，"
            f"{data.get('pages', 0)} 页（OCR {data.get('ocr_pages', 0)} 页）。"
        ),
        "data": data,
        "evidence": [],
    }


def _risk_assess(ctx, args: dict) -> dict:
    slope_no = (args.get("slope_no") or "").strip()
    hazard_type = (args.get("hazard_type") or "").strip()
    if not slope_no or not hazard_type:
        return {"ok": False, "summary": "缺少 slope_no 或 hazard_type", "data": {}, "evidence": []}
    params = args.get("params") or {}
    result = ctx.executor.run_skill_step(
        "risk_assess", ["cli", slope_no, hazard_type, json.dumps(params, ensure_ascii=False)]
    )
    data = result.data or {}
    payload = data.get("result") or {}
    if result.status != "ok":
        return {"ok": False, "summary": "风险评估失败", "data": data, "evidence": []}
    evidence = [
        {
            "spec": basis.get("source"),
            "page": basis.get("page") or None,
            "clause": basis.get("clause"),
            "text": basis.get("text"),
        }
        for basis in payload.get("basis") or []
        if isinstance(basis, dict)
    ]
    level = payload.get("level") or "资料不足"
    judgement = payload.get("judgement") or ""
    return {
        "ok": True,
        "summary": f"{level}：{judgement[:100]}",
        "data": payload,
        "evidence": evidence,
    }


def _outline_edit(ctx, args: dict) -> dict:
    from db.models import DocChunk, OutlineNode

    action = (args.get("action") or "").strip()
    sess = ctx.session_factory()
    try:
        if action == "create":
            file_id = args.get("file_id")
            if not file_id:
                return {"ok": False, "summary": "create 需要 file_id", "data": {}, "evidence": []}
            parent = sess.get(OutlineNode, args.get("parent_id")) if args.get("parent_id") else None
            level = (parent.level + 1) if parent is not None else 1
            if level > 3:
                return {"ok": False, "summary": "最多到条一级", "data": {}, "evidence": []}
            node = OutlineNode(
                file_meta_id=int(file_id),
                parent_id=parent.id if parent is not None else None,
                level=level,
                number=(args.get("number") or "").strip() or f"第{level}级节点",
                title=(args.get("title") or "新建节点").strip()[:200],
                summary="",
                sort=0,
            )
            sess.add(node)
            sess.commit()
            return {
                "ok": True,
                "summary": f"已新建{node.number} {node.title}",
                "data": {"node_id": node.id},
                "evidence": [],
            }
        node = sess.get(OutlineNode, args.get("node_id"))
        if node is None:
            return {"ok": False, "summary": "节点不存在", "data": {}, "evidence": []}
        if action == "rename":
            node.title = (args.get("title") or node.title).strip()[:200]
            sess.commit()
            return {"ok": True, "summary": f"已改名为 {node.title}", "data": {"node_id": node.id}, "evidence": []}
        if action == "delete":
            ids, stack = [node.id], [node.id]
            while stack:
                current = stack.pop()
                for child in sess.query(OutlineNode).filter(OutlineNode.parent_id == current):
                    ids.append(child.id)
                    stack.append(child.id)
            for node_id in ids:
                sess.query(DocChunk).filter(DocChunk.node_id == node_id).delete()
                sess.query(OutlineNode).filter(OutlineNode.id == node_id).delete()
            sess.commit()
            return {"ok": True, "summary": f"已删除 {len(ids)} 个节点", "data": {"deleted": ids}, "evidence": []}
        return {"ok": False, "summary": f"不支持的操作：{action}", "data": {}, "evidence": []}
    finally:
        sess.close()


_IMPL = {
    "rag_retrieve": _rag_retrieve,
    "rule_match": _rule_match,
    "knowledge_search": _knowledge_search,
    "knowledge_tree": _knowledge_tree,
    "chat_memory": _chat_memory,
    "pdf_text_parse": _pdf_text_parse,
    "skill_guide": _skill_guide,
    "skill_step": _skill_step,
    "risk_assess": _risk_assess,
    "outline_edit": _outline_edit,
}


# ---------------------------------------------------------------- 答复组装


def compose_answer(
    answer_text: str,
    evidence: list[dict],
    rule_result: dict | None,
    error: str = "",
) -> dict:
    """把模型输出与工具结果合成前端答复；模型有正文就原样用，不再套模板。"""
    text = (answer_text or "").strip()
    if error:
        return {
            "conclusion": "模型服务暂时不可用，这次没能分析。",
            "evidence": evidence,
            "notes": error,
        }

    if rule_result is not None and rule_result.get("matched"):
        level = rule_result.get("level") or ""
        grade = rule_result.get("grade")
        conclusion = f"{level}，等级 {grade}。" if grade else level
        notes = text or (rule_result.get("hit") or "")
        return {"conclusion": conclusion, "evidence": evidence, "notes": notes}

    if text:
        return {"conclusion": text, "evidence": evidence, "notes": ""}

    if evidence:
        first = evidence[0]
        snippet = " ".join((first.get("text") or "").split())[:90]
        where = f"《{first.get('spec') or '资料'}》"
        if first.get("page"):
            where += f"第 {first['page']} 页"
        return {
            "conclusion": f"资料里相关的是{where}这一段：{snippet}",
            "evidence": evidence,
            "notes": "完整原文在右侧依据里。",
        }

    return {
        "conclusion": "这次没找到能直接回答的资料。",
        "evidence": [],
        "notes": "可以补充工点编号或灾害类型，我再查一遍。",
    }


# ---------------------------------------------------------------- 分发


def dispatch(ctx, name: str, arguments: str | dict) -> dict:
    """按工具名执行，返回统一结构；异常收敛为 ok=False，不打断对话。"""
    fn = _IMPL.get(name)
    if fn is None:
        return {"ok": False, "summary": f"未知工具：{name}", "data": {}, "evidence": []}

    if isinstance(arguments, str):
        try:
            args = json.loads(arguments or "{}")
        except ValueError:
            return {"ok": False, "summary": "工具参数不是合法 JSON", "data": {}, "evidence": []}
    else:
        args = arguments or {}

    try:
        return fn(ctx, args)
    except Exception as exc:  # noqa: BLE001 - 工具失败不应中断整轮对话
        return {"ok": False, "summary": f"工具执行异常：{exc}", "data": {}, "evidence": []}
