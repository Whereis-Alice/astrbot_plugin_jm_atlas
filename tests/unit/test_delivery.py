"""OneBot 真实文件上传与普通文件消息的交付行为。"""

import importlib.util
import sys
import types
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest


@pytest.fixture
def delivery():
    """隔离 AstrBot 类型，保留真实文件和实际上传参数构造。"""

    @dataclass
    class File:
        name: str
        file: str

    @dataclass
    class MessageChain:
        chain: list

    astrbot = types.ModuleType("astrbot")
    astrbot.__path__ = []
    api = types.ModuleType("astrbot.api")
    api.__path__ = []
    components = types.ModuleType("astrbot.api.message_components")
    components.File = File
    event = types.ModuleType("astrbot.api.event")
    event.AstrMessageEvent = object
    event.MessageChain = MessageChain
    recall = types.ModuleType("astrbot_plugin_jm_atlas.utils.recall")
    recall.send_with_recall = AsyncMock()
    astrbot.api = api
    api.message_components = components
    modules = {
        "astrbot": astrbot,
        "astrbot.api": api,
        "astrbot.api.message_components": components,
        "astrbot.api.event": event,
        "astrbot_plugin_jm_atlas.utils.recall": recall,
    }
    path = Path(__file__).resolve().parents[2] / "utils" / "delivery.py"
    with patch.dict(sys.modules, modules):
        spec = importlib.util.spec_from_file_location(
            "astrbot_plugin_jm_atlas.utils.delivery", path
        )
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        yield module


@pytest.fixture
def output(tmp_path):
    path = tmp_path / "job" / "漫画.pdf"
    path.parent.mkdir()
    path.write_bytes(b"%PDF-fixture")
    return path


def make_event(*, group_id="123", sender_id="456", platform="aiocqhttp", api=False):
    caller = AsyncMock(return_value={})
    bot = (
        SimpleNamespace(api=SimpleNamespace(call_action=caller))
        if api
        else SimpleNamespace(call_action=caller)
    )
    event = SimpleNamespace(
        get_platform_name=lambda: platform,
        get_group_id=lambda: group_id,
        get_sender_id=lambda: sender_id,
        message_obj=SimpleNamespace(raw_message={"self_id": "789"}),
        bot=bot,
        send=AsyncMock(),
    )
    return event, caller


async def send(delivery, event, path, **kwargs):
    settings = dict(
        direct_upload=True,
        shared_root=None,
        onebot_root="",
        recall=False,
        recall_delay=60,
    )
    settings.update(kwargs)
    return await delivery.send_file(event, path, **settings)


@pytest.mark.asyncio
@pytest.mark.parametrize("api", [False, True])
async def test_uploads_group_file_with_either_sdk_accessor(delivery, output, api):
    event, caller = make_event(api=api)
    assert delivery.supports_direct_upload(event)
    assert "QQ 文件" in await send(delivery, event, output)
    caller.assert_awaited_once_with(
        "upload_group_file", group_id=123, file=str(output.resolve()), name=output.name
    )
    event.send.assert_not_awaited()
    assert output.is_file()


@pytest.mark.asyncio
async def test_uploads_private_file(delivery, output):
    event, caller = make_event(group_id="")
    await send(delivery, event, output)
    caller.assert_awaited_once_with(
        "upload_private_file", user_id=456, file=str(output.resolve()), name=output.name
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "root,expected",
    [
        ("/data/jm-atlas", "/data/jm-atlas/job/漫画.pdf"),
        (
            r"E:\NapCat\downloads",
            str(PureWindowsPath(r"E:\NapCat\downloads\job\漫画.pdf")),
        ),
    ],
)
async def test_maps_file_to_onebot_absolute_root(delivery, output, root, expected):
    event, caller = make_event()
    await send(
        delivery, event, output, shared_root=output.parent.parent, onebot_root=root
    )
    assert caller.call_args.kwargs["file"] == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "root",
    ["relative/downloads", "/data/../private", r"E:\data\..\private", "\x00/data"],
)
async def test_rejects_invalid_onebot_root(delivery, output, root):
    event, caller = make_event()
    with pytest.raises(delivery.DeliveryError, match="绝对路径"):
        await send(
            delivery, event, output, shared_root=output.parent.parent, onebot_root=root
        )
    caller.assert_not_awaited()


@pytest.mark.asyncio
async def test_rejects_file_outside_shared_root(delivery, output, tmp_path):
    event, caller = make_event()
    with pytest.raises(delivery.DeliveryError, match="不在共享"):
        await send(
            delivery,
            event,
            output,
            shared_root=tmp_path / "other",
            onebot_root="/data/jm",
        )
    caller.assert_not_awaited()


@pytest.mark.asyncio
async def test_mapping_requires_both_roots(delivery, output):
    event, caller = make_event()
    with pytest.raises(delivery.DeliveryError, match="同时配置"):
        await send(delivery, event, output, onebot_root="/data/jm")
    caller.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response",
    [None, {}, {"file_id": "abc"}, {"status": "ok", "retcode": 0, "data": None}],
)
async def test_accepts_data_only_or_success_envelope(delivery, output, response):
    event, caller = make_event()
    caller.return_value = response
    assert "QQ 文件" in await send(delivery, event, output)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response",
    [{"status": "failed", "retcode": 100}, {"retcode": 1}, {"status": "async"}, False],
)
async def test_failure_does_not_resend_or_delete_file(delivery, output, response):
    event, caller = make_event()
    caller.return_value = response
    with pytest.raises(delivery.DeliveryError):
        await send(delivery, event, output)
    event.send.assert_not_awaited()
    assert output.is_file()


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [TimeoutError(), RuntimeError("fixture")])
async def test_api_exception_does_not_resend(delivery, output, error):
    event, caller = make_event()
    caller.side_effect = error
    with pytest.raises(delivery.DeliveryError, match="上传"):
        await send(delivery, event, output)
    caller.assert_awaited_once()
    event.send.assert_not_awaited()
    assert output.is_file()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "group_id,sender_id", [("invalid", "456"), ("", "other"), ("0", "456")]
)
async def test_requires_numeric_qq_target(delivery, output, group_id, sender_id):
    event, caller = make_event(group_id=group_id, sender_id=sender_id)
    with pytest.raises(delivery.DeliveryError, match="有效的 QQ"):
        await send(delivery, event, output)
    caller.assert_not_awaited()


@pytest.mark.asyncio
async def test_checks_file_size_before_upload(delivery, output):
    output.write_bytes(b"x" * (1024 * 1024 + 1))
    event, caller = make_event()
    with pytest.raises(delivery.DeliveryError, match="超过直传大小"):
        await send(delivery, event, output, max_size_mb=1)
    caller.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "direct_upload,platform", [(False, "aiocqhttp"), (True, "telegram")]
)
async def test_uses_generic_file_message_when_not_onebot_direct(
    delivery, output, direct_upload, platform
):
    event, caller = make_event(platform=platform)
    assert await send(delivery, event, output, direct_upload=direct_upload) == ""
    event.send.assert_awaited_once()
    sent = event.send.call_args.args[0].chain[0]
    assert sent.name == output.name
    assert sent.file == str(output.resolve())
    caller.assert_not_awaited()


@pytest.mark.asyncio
async def test_generic_send_retains_recall_behavior(delivery, output):
    event, _ = make_event()
    assert (
        await send(
            delivery, event, output, direct_upload=False, recall=True, recall_delay=25
        )
        == ""
    )
    delivery.send_with_recall.assert_awaited_once()
    assert delivery.send_with_recall.call_args.args[2] == 25


@pytest.mark.asyncio
async def test_direct_send_explains_recall_limit(delivery, output):
    event, _ = make_event()
    assert "无法按消息自动撤回" in await send(delivery, event, output, recall=True)
    delivery.send_with_recall.assert_not_awaited()


@pytest.mark.asyncio
async def test_reports_missing_onebot_caller(delivery, output):
    event, caller = make_event()
    event.bot = object()
    assert not delivery.supports_direct_upload(event)
    with pytest.raises(delivery.DeliveryError, match="没有文件上传接口"):
        await send(delivery, event, output)
    event.send.assert_not_awaited()


@pytest.mark.asyncio
async def test_rejects_missing_file(delivery, output):
    event, caller = make_event()
    output.unlink()
    with pytest.raises(delivery.DeliveryError, match="无法读取"):
        await send(delivery, event, output)
    caller.assert_not_awaited()
