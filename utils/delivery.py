"""通过 AstrBot 文件消息或 OneBot 文件上传交付下载结果。"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath

import astrbot.api.message_components as Comp
from astrbot.api.event import AstrMessageEvent, MessageChain

from .recall import send_with_recall


class DeliveryError(RuntimeError):
    """可以直接展示给用户的文件交付错误。"""


def _onebot_caller(event: AstrMessageEvent) -> Callable[..., Awaitable[object]] | None:
    bot = getattr(event, "bot", None)
    caller = getattr(bot, "call_action", None)
    if callable(caller):
        return caller
    caller = getattr(getattr(bot, "api", None), "call_action", None)
    return caller if callable(caller) else None


def supports_direct_upload(event: AstrMessageEvent) -> bool:
    """判断当前适配器是否提供 OneBot 动作调用入口。"""
    return (
        event.get_platform_name() == "aiocqhttp" and _onebot_caller(event) is not None
    )


def _upload_path(path: Path, shared_root: Path | None, onebot_root: str) -> str:
    if not onebot_root:
        if shared_root is not None:
            raise DeliveryError("请同时配置 OneBot 共享下载目录和 OneBot 侧下载目录。")
        return str(path)
    if shared_root is None:
        raise DeliveryError("请同时配置 OneBot 共享下载目录和 OneBot 侧下载目录。")

    try:
        if not shared_root.is_absolute():
            raise ValueError("共享目录需要绝对路径")
        relative = path.relative_to(shared_root.expanduser().resolve())
    except (OSError, RuntimeError, ValueError) as exc:
        raise DeliveryError(
            "待上传文件不在共享下载目录内，请检查 OneBot 路径映射。"
        ) from exc

    root: PurePath
    if PureWindowsPath(onebot_root).drive or "\\" in onebot_root:
        root = PureWindowsPath(onebot_root)
    else:
        root = PurePosixPath(onebot_root)
    if not root.is_absolute() or ".." in root.parts or "\x00" in onebot_root:
        raise DeliveryError("OneBot 侧下载目录必须是有效的绝对路径。")
    return str(root.joinpath(*relative.parts))


def _check_upload_result(result: object) -> None:
    # aiocqhttp 可直接返回 data，而其他客户端可能保留完整 OneBot 响应。
    if result is None:
        return
    if not isinstance(result, Mapping):
        raise DeliveryError("QQ 文件上传返回了无法识别的响应，请检查 OneBot 日志。")
    if result.get("status", "ok") != "ok" or result.get("retcode", 0) not in (0, "0"):
        raise DeliveryError("QQ 文件上传失败，请检查群文件权限和 OneBot 文件路径映射。")


async def send_file(
    event: AstrMessageEvent,
    path: Path,
    *,
    direct_upload: bool,
    shared_root: Path | None,
    onebot_root: str,
    max_size_mb: int = 0,
    recall: bool,
    recall_delay: int,
) -> str:
    """等待文件交付完成，返回可附加到成功消息的提示文字。"""
    try:
        path = path.resolve(strict=True)
        if not path.is_file():
            raise DeliveryError("待发送文件不存在，请重新下载。")
    except (OSError, RuntimeError) as exc:
        raise DeliveryError("无法读取待发送文件，请检查下载目录。") from exc

    if not direct_upload or event.get_platform_name() != "aiocqhttp":
        chain = MessageChain([Comp.File(name=path.name, file=str(path))])
        if recall:
            await send_with_recall(event, chain, recall_delay)
        else:
            await event.send(chain)
        return ""

    caller = _onebot_caller(event)
    if caller is None:
        raise DeliveryError(
            "当前 OneBot 适配器没有文件上传接口，请检查连接或改用普通文件消息。"
        )
    if max_size_mb > 0 and path.stat().st_size > max_size_mb * 1024 * 1024:
        raise DeliveryError(
            f"文件超过直传大小上限（{max_size_mb} MB），请调整上限或下载单章。"
        )

    group_id = event.get_group_id()
    target_id = str(group_id or event.get_sender_id())
    if not re.fullmatch(r"[0-9]+", target_id) or int(target_id) <= 0:
        raise DeliveryError("当前消息没有有效的 QQ 群号或用户号，无法上传文件。")
    action = "upload_group_file" if group_id else "upload_private_file"
    target = "group_id" if group_id else "user_id"
    kwargs = {
        target: int(target_id),
        "file": _upload_path(path, shared_root, onebot_root.strip()),
        "name": path.name,
    }
    try:
        result = await caller(action, **kwargs)
    except TimeoutError as exc:
        raise DeliveryError(
            "QQ 文件上传超时，请先确认 QQ 是否已收到文件，再检查 OneBot 连接。"
        ) from exc
    except Exception as exc:
        raise DeliveryError(
            "QQ 文件上传失败，请检查 OneBot 连接、群文件权限和共享目录映射。"
        ) from exc
    _check_upload_result(result)
    if recall:
        return "已通过 QQ 文件上传，此方式无法按消息自动撤回。"
    return "已通过 QQ 文件上传。"
