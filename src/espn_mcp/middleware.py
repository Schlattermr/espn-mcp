"""Server-wide output filter: every tool result passes through here.

Doing this once, as middleware, means a new tool is safe by default -- nobody has to
remember to sanitize it.
"""

from __future__ import annotations

import json
from typing import Any

import mcp.types as mt
from fastmcp.exceptions import ToolError
from fastmcp.server.middleware import Middleware, MiddlewareContext
from fastmcp.tools import ToolResult
from mcp.types import TextContent

from espn_mcp.safety import clean_text, redact, sanitize

# A single tool response above this is truncated rather than flooding the model's context.
MAX_TEXT_CHARS = 150_000


class SafeOutputMiddleware(Middleware):
    async def on_call_tool(self, context: MiddlewareContext[mt.CallToolRequestParams], call_next):
        try:
            result = await call_next(context)
        except ToolError as e:
            raise ToolError(clean_text(redact(str(e)), 1000)) from None
        return _clean_result(result)


def _clean_text_block(text: str) -> str:
    try:
        parsed = json.loads(text)
    except ValueError:
        return clean_text(redact(text), MAX_TEXT_CHARS)
    cleaned = json.dumps(sanitize(parsed), ensure_ascii=False, separators=(",", ":"))
    return cleaned if len(cleaned) <= MAX_TEXT_CHARS else cleaned[:MAX_TEXT_CHARS] + "…[truncated]"


def _clean_result(result: ToolResult) -> ToolResult:
    content: list[Any] = []
    for block in result.content or []:
        if isinstance(block, TextContent):
            block = block.model_copy(update={"text": _clean_text_block(block.text)})
        content.append(block)
    structured = sanitize(result.structured_content) if result.structured_content is not None else None
    return ToolResult(content=content or None, structured_content=structured, meta=result.meta, is_error=result.is_error)
