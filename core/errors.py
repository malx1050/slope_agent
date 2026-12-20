"""领域异常。

解决：把执行/编排过程中的失败归纳为可区分的异常，供执行层与接入层判断降级方式。
边界：只定义异常，不处理业务。
"""

from __future__ import annotations


class AgentError(Exception):
    """智能体内部错误基类。"""

    code = "INTERNAL"
    http_status = 500

    def __init__(self, message: str = ""):
        super().__init__(message or self.code)
        self.message = message or self.code


class SkillNotFound(AgentError):
    code = "SKILL_NOT_FOUND"
    http_status = 400


class SkillDisabled(AgentError):
    code = "SKILL_DISABLED"
    http_status = 400


class PathEscapeError(AgentError):
    code = "PATH_ESCAPE"
    http_status = 403


class CommandNotAllowed(AgentError):
    code = "COMMAND_NOT_ALLOWED"
    http_status = 403


class DecisionUnavailable(AgentError):
    code = "DECISION_UNAVAILABLE"
    http_status = 503
