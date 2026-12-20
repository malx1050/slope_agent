"""本地 Laya 兼容服务（Flask）。

以确定性规则模拟 OpenAI 的 function calling：首轮返回一个 rag_retrieve 工具调用，
收到工具结果后给出一句总结。用于没有外部模型时验证整条链路，生产应替换为真实 Laya。

运行：
    python -m core.local_laya
"""

from __future__ import annotations

import hashlib
import json
import time
import uuid

from flask import Flask, Response, jsonify, request

app = Flask(__name__)
app.json.ensure_ascii = False


GREETING = ("你好", "您好", "hi", "hello", "在吗", "早上好", "下午好", "晚上好")
CLOSING = ("谢谢", "多谢", "辛苦了", "再见", "拜拜")
IDENTITY = ("你是谁", "你叫什么", "介绍一下你", "你能做什么", "会什么")


def _small_talk(text: str) -> str | None:
    """寒暄、道谢、自我介绍这类不需要检索的问题。"""
    t = (text or "").strip().lower()
    if not t:
        return None
    if any(k in t for k in IDENTITY):
        return "我是边坡风险助手，能帮你查规范条款、找相似工点、按规则库看稳定状态。想查什么直接说就行。"
    if len(t) <= 12 and any(k in t for k in GREETING):
        return "你好，我在。想查哪段边坡，或者想问什么规范条款？"
    if len(t) <= 12 and any(k in t for k in CLOSING):
        return "不客气，随时叫我。"
    return None


def _last_user(messages: list[dict]) -> str:
    for msg in reversed(messages):
        if msg.get("role") == "user":
            return msg.get("content") or ""
    return ""


def _summarize(messages: list[dict]) -> str:
    """从工具结果里抽取原文要点，拼成一句可读的回答（不编造内容）。"""
    import re

    chunks: list[dict] = []
    for msg in reversed(messages):
        if msg.get("role") != "tool":
            continue
        try:
            payload = json.loads(msg.get("content") or "{}")
        except ValueError:
            payload = {}
        data = payload.get("data") or {}
        for key in ("chunks", "results"):
            if isinstance(data.get(key), list) and data[key]:
                chunks = data[key]
                break
        if chunks:
            break

    if not chunks:
        return "这次没找到相关资料，先上传规范或报告会更准。"

    points = []
    for item in chunks[:3]:
        if not isinstance(item, dict):
            continue
        text = " ".join((item.get("text") or "").split())
        if not text:
            continue
        piece = re.split(r"(?<=[。；;！？!?])", text)[0]
        points.append(piece[:80])
    if not points:
        return f"检索到 {len(chunks)} 条相关资料，但都是结构化字段，建议直接看右侧原文。"

    body = "；".join(p.strip("。；; ") for p in points if p.strip())
    return f"根据检索到的原文：{body}。具体条款与页码见右侧依据。"


@app.get("/v1/models")
@app.get("/v1/models/<model_id>")
def models(model_id: str | None = None):
    model = {"id": "local-laya-rules", "object": "model", "owned_by": "local"}
    return jsonify({"object": "list", "data": [model]})


def _chunk(model: str, delta: dict, finish: str | None = None) -> str:
    payload = {
        "id": f"chatcmpl-{uuid.uuid4().hex[:12]}",
        "object": "chat.completion.chunk",
        "created": int(time.time()),
        "model": model,
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
    }
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _complete(model: str, message: dict, finish: str) -> dict:
    return {
        "id": f"chatcmpl-{uuid.uuid4().hex[:12]}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model,
        "choices": [{"index": 0, "message": message, "finish_reason": finish}],
    }


@app.post("/v1/chat/completions")
def chat_completions():
    body = request.get_json(silent=True) or {}
    messages = body.get("messages") or []
    tools = body.get("tools") or []
    want_stream = bool(body.get("stream"))
    model = body.get("model", "local-laya-rules")
    has_tool_result = any(m.get("role") == "tool" for m in messages)

    # 决定这一轮要返回什么
    small_talk = _small_talk(_last_user(messages))
    if not has_tool_result and small_talk:
        message = {"role": "assistant", "content": small_talk}
        finish = "stop"
    elif has_tool_result or not tools:
        message = {
            "role": "assistant",
            "content": _summarize(messages) if has_tool_result else "本地规则服务未收到工具清单，无法检索。",
        }
        finish = "stop"
    else:
        question = _last_user(messages)[:120]
        message = {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": f"call_{uuid.uuid4().hex[:8]}",
                    "type": "function",
                    "function": {
                        "name": "rag_retrieve",
                        "arguments": json.dumps({"query": question, "top_k": 5}, ensure_ascii=False),
                    },
                }
            ],
        }
        finish = "tool_calls"

    if not want_stream:
        return jsonify(_complete(model, message, finish))

    def event_stream():
        if finish == "tool_calls":
            for call in message["tool_calls"]:
                yield _chunk(
                    model,
                    {
                        "tool_calls": [
                            {
                                "index": 0,
                                "id": call["id"],
                                "type": "function",
                                "function": call["function"],
                            }
                        ]
                    },
                )
        else:
            text = message["content"]
            for i in range(0, len(text), 8):
                yield _chunk(model, {"content": text[i : i + 8]})
        yield _chunk(model, {}, finish)
        yield "data: [DONE]\n\n"

    return Response(event_stream(), mimetype="text/event-stream")


@app.post("/v1/embeddings")
def embeddings():
    body = request.get_json(silent=True) or {}
    texts = body.get("input") or []
    if isinstance(texts, str):
        texts = [texts]
    data = []
    for i, text in enumerate(texts):
        digest = hashlib.sha256(str(text).encode("utf-8")).digest()
        vector = [(b - 128) / 128.0 for b in (digest * 32)[:1024]]
        data.append({"object": "embedding", "index": i, "embedding": vector})
    return jsonify(
        {
            "object": "list",
            "data": data,
            "model": body.get("model", "local-hash-placeholder"),
            "usage": {"prompt_tokens": 0, "total_tokens": 0},
        }
    )


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=8100, threaded=True, use_reloader=False)
