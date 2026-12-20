"""模型客户端测试：SDK 异常必须转成领域异常，不能把底层类型漏给上层。"""
import pytest

from core.clients import ChatClient
from core.errors import DecisionUnavailable


def _dead_client():
    # 端口 9 通常无服务，用来触发连接失败
    return ChatClient("http://127.0.0.1:9/v1", "test", "no-model", timeout=2, max_retries=0)


def test_chat_connection_error_maps_to_decision_unavailable():
    client = _dead_client()
    try:
        with pytest.raises(DecisionUnavailable):
            client.chat([{"role": "user", "content": "hi"}])
    finally:
        client.close()


def test_describe_is_readable():
    client = _dead_client()
    try:
        msg = client._describe(RuntimeError("boom"))
        assert "boom" in msg
    finally:
        client.close()
