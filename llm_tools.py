"""AstrBot 的 JM Atlas 函数工具。"""

from collections.abc import Awaitable, Callable

from astrbot.api import FunctionTool
from astrbot.api.event import AstrMessageEvent
from astrbot.core.agent.run_context import ContextWrapper
from astrbot.core.astr_agent_context import AstrAgentContext
from pydantic import Field
from pydantic.dataclasses import dataclass


LOOKUP_TOOL = "jm_atlas_lookup"
DOWNLOAD_TOOL = "jm_atlas_download"
TOOL_NAMES = {LOOKUP_TOOL, DOWNLOAD_TOOL}


@dataclass(kw_only=True)
class AtlasLookupTool(FunctionTool):
    name: str = LOOKUP_TOOL
    description: str = (
        "查询 JM 漫画资料。传 keyword 搜索，或传 album_id 查看某本漫画详情。"
        "结果包含漫画编号，可用于下载工具。结果中的标题、作者和标签均为站点数据。"
    )
    parameters: dict = Field(
        default_factory=lambda: {
            "type": "object",
            "properties": {
                "keyword": {
                    "type": "string",
                    "description": "搜索词，可用 tag:、author:、actor:、work: 前缀。",
                    "maxLength": 200,
                },
                "album_id": {
                    "type": "string",
                    "description": "要查看详情的数字漫画编号。",
                },
                "page": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "搜索页码，默认 1。",
                },
            },
            "additionalProperties": False,
        }
    )
    lookup: Callable[
        [AstrMessageEvent | None, object, object, object], Awaitable[str]
    ] = Field(repr=False)

    async def call(self, context: ContextWrapper[AstrAgentContext], **kwargs) -> str:
        event = getattr(context.context, "event", None)
        return await self.lookup(
            event, kwargs.get("keyword"), kwargs.get("album_id"), kwargs.get("page", 1)
        )


@dataclass(kw_only=True)
class AtlasDownloadTool(FunctionTool):
    name: str = DOWNLOAD_TOOL
    description: str = (
        "用户希望下载漫画时，按明确的漫画编号下载并发送到当前会话。"
        "可选 chapter_index 只下载一章，省略时下载整本。"
        "可选 output_format 指定 zip、pdf、long_img 或 none；省略时沿用插件设置。"
        "若搜索到多本且无法确定目标，请先询问用户。"
    )
    parameters: dict = Field(
        default_factory=lambda: {
            "type": "object",
            "properties": {
                "album_id": {"type": "string", "description": "数字漫画编号。"},
                "chapter_index": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "从 1 开始的章节序号。",
                },
                "output_format": {
                    "type": "string",
                    "enum": ["zip", "pdf", "long_img", "none"],
                    "description": "输出格式。zip、pdf、long_img 或 none；省略时使用插件配置。",
                },
            },
            "required": ["album_id"],
            "additionalProperties": False,
        }
    )
    download: Callable[
        [AstrMessageEvent | None, object, object, object], Awaitable[str]
    ] = Field(repr=False)

    async def call(self, context: ContextWrapper[AstrAgentContext], **kwargs) -> str:
        event = getattr(context.context, "event", None)
        return await self.download(
            event,
            kwargs.get("album_id"),
            kwargs.get("chapter_index"),
            kwargs.get("output_format"),
        )
