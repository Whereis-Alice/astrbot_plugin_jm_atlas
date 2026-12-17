"""Run directly with the real AstrBot SDK; network and QQ uploads are simulated.

python tests/sdk_smoke.py
"""

import asyncio
import os
import sys
import tempfile
import types
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch


async def check(root: Path) -> None:
    from astrbot.api import ToolSet
    from astrbot.api.event import AstrMessageEvent, MessageChain
    from astrbot.api.platform import AstrBotMessage, MessageMember, MessageType
    from astrbot.core.agent.run_context import ContextWrapper
    from astrbot.core.astr_agent_context import AstrAgentContext
    from astrbot.core.platform.platform_metadata import PlatformMetadata
    from astrbot.core.star.context import Context
    from astrbot.core.star.filter.command import CommandFilter
    from astrbot.core.star.star_handler import star_handlers_registry
    from PIL import Image

    from astrbot_plugin_jm_atlas.core.downloader import DownloadResult
    from astrbot_plugin_jm_atlas.core.packer import validate_pdf
    from astrbot_plugin_jm_atlas.main import JMAtlasPlugin

    def make_event(raw_text="", platform="aiocqhttp", sender="7"):
        message = AstrBotMessage()
        message.type = MessageType.GROUP_MESSAGE
        message.message = []
        message.sender = MessageMember(user_id=sender, nickname="fixture")
        message.group_id = "42"
        event = AstrMessageEvent(
            raw_text, message, PlatformMetadata(platform, "fixture", platform), "42"
        )
        event.is_at_or_wake_command = True
        event.send = AsyncMock()
        event.bot = SimpleNamespace(call_action=AsyncMock(return_value=None))
        return event

    allowed = make_event()
    blocked = make_event(platform="other")
    config = {
        "session_whitelist": [allowed.unified_msg_origin],
        "subscribe_check_interval": 0,
        "show_download_progress": False,
        "daily_download_limit": 20,
        "pack_format": "zip",
    }
    context = object.__new__(Context)
    context.provider_manager = SimpleNamespace(llm_tools=ToolSet())
    data_dir = root / "plugin-data"
    with patch("astrbot_plugin_jm_atlas.main.StarTools.get_data_dir", return_value=data_dir):
        plugin = JMAtlasPlugin(context, config)
    await plugin.initialize()
    try:
        filters = {
            item.command_name: item
            for metadata in star_handlers_registry.star_handlers_map.values()
            if metadata.handler_full_name.startswith("astrbot_plugin_jm_atlas.")
            for item in metadata.event_filters
            if isinstance(item, CommandFilter)
        }
        for name in ("jmpdf", "禁漫PDF", "禁漫pdf"):
            event = make_event(name + " 123456")
            assert filters["jmpdf"].filter(event, None), name
            assert event.get_extra("parsed_params") == {"album_id": "123456"}

        jobs = []
        async def stage(*args):
            work = plugin.config_manager.download_dir / f"fixture-{len(jobs)}"
            images = work / "images"
            images.mkdir(parents=True)
            Image.new("RGB", (8, 8), "#446688").save(images / "1.png")
            result = DownloadResult(True, "123456", "fixture", "fixture", 1, 1, images, work_dir=work)
            jobs.append(result)
            return result

        plugin.download_manager.download_album = AsyncMock(side_effect=stage)
        bindings = lambda event: ContextWrapper(AstrAgentContext(context=context, event=event))
        download = next(tool for tool in context.provider_manager.llm_tools.tools if tool.name == "jm_atlas_download")

        for invalid in ([], {}, 3, "invalid"):
            assert "output_format" in await download.call(bindings(allowed), album_id="123456", output_format=invalid)
        assert "白名单" in await download.call(bindings(blocked), album_id="123456", output_format="pdf")
        plugin.download_manager.download_album.assert_not_awaited()
        replies = [reply async for reply in plugin.download_pdf_command(blocked, "123456")]
        assert "白名单" in replies[0].chain[0].text
        plugin.download_manager.download_album.assert_not_awaited()

        uploaded = []
        async def upload(action, **kwargs):
            path = Path(kwargs["file"])
            assert action == "upload_group_file" and kwargs["group_id"] == 42
            assert set(kwargs) == {"group_id", "file", "name"}
            assert validate_pdf(path) == (True, "")
            uploaded.append(path)
            return None

        allowed.bot.call_action.side_effect = upload
        replies = [reply async for reply in plugin.download_pdf_command(allowed, "123456")]
        assert len(replies) == 1 and "QQ 文件" in replies[0].chain[0].text
        assert not jobs[-1].work_dir.exists()
        assert plugin.quota_manager.get_used_count("7") == 1

        config["auto_delete_after_send"] = False
        assert "已发送" in await download.call(bindings(allowed), album_id="123456", output_format="pdf")
        assert jobs[-1].work_dir.exists()
        assert plugin.quota_manager.get_used_count("7") == 2

        allowed.bot.call_action.side_effect = RuntimeError("simulated upload failure")
        assert "交付失败" in await download.call(bindings(allowed), album_id="123456", output_format="pdf")
        assert jobs[-1].work_dir.exists() and list(jobs[-1].work_dir.glob("*.pdf"))
        assert plugin.quota_manager.get_used_count("7") == 2

        calls = allowed.bot.call_action.await_count
        async def partial(*args):
            result = await stage()
            result.all_success = False
            return result
        plugin.download_manager.download_album.side_effect = partial
        assert "部分" in await download.call(bindings(allowed), album_id="123456", output_format="pdf")
        assert allowed.bot.call_action.await_count == calls
        assert plugin.quota_manager.get_used_count("7") == 2

        async def corrupt(*args):
            result = await stage()
            (result.save_path / "2.png").write_bytes(b"invalid image")
            return result
        plugin.download_manager.download_album.side_effect = corrupt
        assert "打包失败" in await download.call(bindings(allowed), album_id="123456", output_format="pdf")
        assert allowed.bot.call_action.await_count == calls
        assert plugin.quota_manager.get_used_count("7") == 2

        plugin.download_manager.download_album.side_effect = stage
        config["onebot_shared_download_dir"] = str(plugin.config_manager.download_dir)
        config["onebot_download_dir"] = "/napcat/jm"
        allowed.bot.call_action.side_effect = None
        assert "已发送" in await download.call(bindings(allowed), album_id="123456", output_format="pdf")
        assert allowed.bot.call_action.call_args.kwargs["file"].startswith("/napcat/jm/")
        config["onebot_shared_download_dir"] = ""
        config["onebot_download_dir"] = ""

        config["session_whitelist"].append(blocked.unified_msg_origin)
        config["direct_upload_mode"] = "onebot"
        before = len(jobs)
        assert "OneBot" in await download.call(bindings(blocked), album_id="123456", output_format="pdf")
        assert len(jobs) == before
        config["direct_upload_mode"] = "event"

        entered, release = asyncio.Event(), asyncio.Event()
        async def slow(*args):
            entered.set()
            await release.wait()
            return await stage()
        plugin.download_manager.download_album.side_effect = slow
        first = asyncio.create_task(plugin._download_and_deliver(allowed, "123456"))
        await entered.wait()
        used = plugin.quota_manager.get_used_count("7")
        second = asyncio.create_task(plugin._download_and_deliver(allowed, "123456"))
        await asyncio.sleep(0)
        assert plugin.quota_manager.get_used_count("7") == used
        second.cancel()
        try:
            await second
        except asyncio.CancelledError:
            pass
        assert plugin.quota_manager.get_used_count("7") == used
        third = asyncio.create_task(plugin._download_and_deliver(allowed, "123456"))
        await asyncio.sleep(0)
        config["session_whitelist"].remove(allowed.unified_msg_origin)
        release.set()
        assert not (await first)[0]
        assert "白名单" in (await third)[1]
        assert plugin.quota_manager.get_used_count("7") == used - 1
        print("SDK smoke passed: commands, whitelist, LLM formats, PDF, uploads, quota, queue, cancellation")
    finally:
        await plugin.terminate()


if __name__ == "__main__":
    repository = Path(__file__).resolve().parents[1]
    package = types.ModuleType("astrbot_plugin_jm_atlas")
    package.__path__ = [str(repository)]
    sys.modules[package.__name__] = package
    previous = Path.cwd()
    with tempfile.TemporaryDirectory(
        prefix="jm-atlas-sdk-", ignore_cleanup_errors=True
    ) as task_dir:
        os.chdir(task_dir)
        try:
            asyncio.run(check(Path(task_dir)))
        finally:
            os.chdir(previous)
