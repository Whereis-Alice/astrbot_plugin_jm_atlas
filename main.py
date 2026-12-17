"""
JM Atlas - AstrBot JM漫画下载插件

支持搜索、下载禁漫天堂的漫画本子，基于jmcomic库
"""

import asyncio
import json
import re
from pathlib import Path

import astrbot.api.message_components as Comp
from astrbot.api import AstrBotConfig, ToolSet, logger
from astrbot.api.event import AstrMessageEvent, MessageChain, filter
from astrbot.api.provider import ProviderRequest
from astrbot.api.star import Context, Star, StarTools, register

from .core import (
    DownloadQuotaManager,
    JMAuthManager,
    JMBrowser,
    JMConfigManager,
    JMDownloadManager,
    JMPacker,
    SubscriptionManager,
    classify_exception,
)
from .core.constants import SEARCH_MODE_NAMES
from .llm_tools import TOOL_NAMES, AtlasDownloadTool, AtlasLookupTool
from .utils import MessageFormatter, generate_album_filename, send_with_recall
from .utils.delivery import DeliveryError, send_file, supports_direct_upload

# 插件名称常量
PLUGIN_NAME = "astrbot_plugin_jm_atlas"


def is_album_id(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9]{1,16}", value) is not None


def parse_search_query(keyword: str) -> tuple[str, str]:
    keyword = keyword.strip()
    parts = re.split(r"[:：]", keyword, maxsplit=1)
    if len(parts) == 2:
        prefix, term = parts
        for mode in ("tag", "author", "actor", "work"):
            if prefix.lower() in (mode, SEARCH_MODE_NAMES[mode]):
                return mode, term.strip()
        if prefix == "角色":
            return "actor", term.strip()
    return "site", keyword


def lookup_metadata(album: dict) -> dict:
    """限制提供给模型的站点字段和长度。"""
    fields = {
        key: str(album[key])[:160]
        for key in ("id", "title", "author", "pub_date", "update_date")
        if album.get(key)
    }
    fields["tags"] = [str(tag)[:60] for tag in (album.get("tags") or [])[:12]]
    if "photo_count" in album:
        fields["photo_count"] = int(album["photo_count"] or 0)
    if album.get("chapter_titles"):
        fields["chapters"] = [
            {"index": index, "title": str(title)[:100]}
            for index, title in enumerate(album["chapter_titles"][:20], start=1)
        ]
    return fields


@register(
    PLUGIN_NAME,
    "Whereis-Alice",
    "JM漫画下载插件 - 支持搜索、下载禁漫天堂的漫画本子，支持加密PDF/ZIP打包",
    "1.1.0",
    "https://github.com/Whereis-Alice/astrbot_plugin_jm_atlas",
)
class JMAtlasPlugin(Star):
    """AstrBot JM漫画下载插件"""

    def __init__(self, context: Context, config: AstrBotConfig | None = None):
        super().__init__(context)

        logger.info("正在初始化 JM Atlas 插件...")

        # 获取数据目录
        try:
            self.data_dir = StarTools.get_data_dir(PLUGIN_NAME)
            self.data_dir.mkdir(parents=True, exist_ok=True)
            logger.info(f"JM Atlas 数据目录: {self.data_dir}")
        except Exception as e:
            logger.error(f"获取数据目录失败: {e}")
            self.data_dir = Path(__file__).parent / "data"
            self.data_dir.mkdir(parents=True, exist_ok=True)

        # 初始化配置管理器
        self.config_manager = JMConfigManager(config, self.data_dir)

        # 初始化下载管理器
        self.download_manager = JMDownloadManager(self.config_manager)
        self._download_semaphore = asyncio.Semaphore(
            self.config_manager.max_concurrent_downloads
        )

        # 初始化浏览查询器
        self.browser = JMBrowser(self.config_manager)

        # 初始化认证管理器
        self.auth_manager = JMAuthManager(self.config_manager)

        # 初始化下载配额管理器
        self.quota_manager = DownloadQuotaManager(self.data_dir / "quota.db")
        # 顺手清理过期配额数据，避免 quota.db 随时间无限增长
        try:
            self.quota_manager.cleanup_old_data()
        except Exception as e:
            logger.debug(f"清理过期配额数据失败（忽略）: {e}")

        # 初始化订阅管理器
        self.subscription_manager = SubscriptionManager(
            self.data_dir / "subscriptions.db"
        )

        # 调试模式
        self._subscription_task: asyncio.Task | None = None
        self._active_updates: set[tuple[str, str]] = set()
        self.debug_mode = self.config_manager.debug_mode
        if self.debug_mode:
            logger.warning("JM Atlas 调试模式已启用")

    async def initialize(self) -> None:
        """注册工具并启动订阅检查。"""
        tools = (
            AtlasLookupTool(lookup=self._lookup_for_llm),
            AtlasDownloadTool(download=self._download_for_llm),
        )
        self.context.add_llm_tools(*tools)
        for tool in tools:
            tool.handler_module_path = __name__

        if self.config_manager.subscribe_check_interval > 0:
            self._subscription_task = asyncio.create_task(self._subscription_loop())
        logger.info("JM Atlas 插件初始化完成")

    def _check_permission(self, event: AstrMessageEvent | None) -> tuple[bool, str]:
        if event is None or not self.config_manager.is_session_allowed(
            event.unified_msg_origin
        ):
            return False, "❌ 当前会话未加入 JM Atlas 白名单"
        if not self.config_manager.is_admin(event.get_sender_id()):
            return False, MessageFormatter.format_error("permission")
        return True, ""

    def _check_account_permission(self, event: AstrMessageEvent) -> tuple[bool, str]:
        allowed, error = self._check_permission(event)
        if not allowed:
            return False, error
        if (
            event.get_group_id()
            or str(event.get_sender_id()) not in self.config_manager.admin_list
        ):
            return False, "❌ 共享 JM 账号与收藏只对插件管理员的白名单私聊开放"
        return True, ""

    def _llm_permission(self, event: AstrMessageEvent | None) -> tuple[bool, str]:
        allowed, error = self._check_permission(event)
        if not allowed:
            return False, error
        if not self.config_manager.enable_llm_tools:
            return False, "JM Atlas 的 LLM 工具已关闭"
        return True, ""

    @filter.on_llm_request()
    async def filter_llm_tools(
        self, event: AstrMessageEvent, request: ProviderRequest
    ) -> None:
        """从无权限的模型请求中移除本插件工具，保留其他插件工具。"""
        if request.func_tool and not self._llm_permission(event)[0]:
            tools = [
                tool for tool in request.func_tool.tools if tool.name not in TOOL_NAMES
            ]
            request.func_tool = ToolSet(tools) if tools else None

    def _make_progress_callback(
        self, event: AstrMessageEvent, *, for_llm: bool = False
    ):
        """构建下载进度回调（受配置开关控制），未启用时返回 None"""
        if not self.config_manager.show_download_progress:
            return None

        async def _on_progress(done: int, total: int, unit: str = "图片") -> None:
            permission = self._llm_permission if for_llm else self._check_permission
            if not permission(event)[0]:
                return
            try:
                await event.send(
                    MessageChain(
                        [
                            Comp.Plain(
                                MessageFormatter.format_download_progress(
                                    "下载中", done, total, unit
                                )
                            )
                        ]
                    )
                )
            except Exception as send_err:
                logger.debug(f"发送下载进度失败: {send_err}")

        return _on_progress

    def _reserve_quota(self, event: AstrMessageEvent) -> tuple[bool, str, bool]:
        """
        下载前原子预留配额（管理员与不限额时跳过）。

        Returns:
            (是否放行, 拒绝消息, 是否已预留配额)
        """
        user_id = event.get_sender_id()
        limit = self.config_manager.daily_download_limit
        is_admin = str(user_id) in self.config_manager.admin_list
        if limit <= 0 or is_admin:
            return True, "", False

        reserved, used, total = self.quota_manager.reserve(user_id, limit)
        if not reserved:
            if used < total:
                return False, "❌ 暂时无法检查下载配额，请稍后重试", False
            return (
                False,
                f"❌ 今日下载次数已达上限 ({used}/{total})\n请明天再试",
                False,
            )
        return True, "", True

    def _refund_quota(self, event: AstrMessageEvent, reserved: bool) -> None:
        """下载失败时返还已预留的配额"""
        if reserved:
            self.quota_manager.refund(event.get_sender_id())

    @filter.command("jmhelp", alias={"禁漫帮助", "jmatlas-help"})
    async def help_command(self, event: AstrMessageEvent):
        """显示帮助信息"""
        allowed, error = self._check_permission(event)
        yield event.plain_result(MessageFormatter.format_help() if allowed else error)

    @filter.command("jm", alias={"禁漫下载", "jmatlas-download"})
    async def download_album_command(self, event: AstrMessageEvent, album_id: str = ""):
        """下载整本漫画。用法：/jm <漫画ID>"""
        allowed, error = self._check_permission(event)
        if not allowed:
            yield event.plain_result(error)
            return
        if not is_album_id(album_id):
            yield event.plain_result("❌ 请提供数字漫画 ID。用法：/jm <漫画ID>")
            return

        await event.send(MessageChain([Comp.Plain(f"⏳ 开始处理本子 {album_id}，请稍候...")]))
        if self.config_manager.send_cover_preview:
            await self._send_download_preview(event, album_id)
        _, message = await self._download_and_deliver(event, album_id)
        yield event.plain_result(message)

    @filter.command("jmpdf", alias={"禁漫PDF", "禁漫pdf", "jm-pdf"})
    async def download_pdf_command(self, event: AstrMessageEvent, album_id: str = ""):
        """将整本漫画打包为 PDF。用法：/jmpdf <漫画ID>"""
        allowed, error = self._check_permission(event)
        if not allowed:
            yield event.plain_result(error)
            return
        if not is_album_id(album_id):
            yield event.plain_result("❌ 请提供数字漫画 ID。用法：/jmpdf <漫画ID>")
            return

        await event.send(
            MessageChain([Comp.Plain(f"⏳ 开始处理本子 {album_id} 的 PDF 下载，请稍候...")])
        )
        _, message = await self._download_and_deliver(
            event, album_id, output_format="pdf"
        )
        yield event.plain_result(message)

    async def _send_download_preview(
        self, event: AstrMessageEvent, album_id: str
    ) -> None:
        if not self._check_permission(event)[0]:
            return
        try:
            detail = await self.browser.get_album_detail(album_id)
            if not detail:
                return
            path = await self.browser.get_album_cover(
                album_id, self.config_manager.download_dir / "covers"
            )
            chain = MessageChain(
                [Comp.Plain(MessageFormatter.format_album_info(detail))]
            )
            if path and path.exists():
                chain.chain.insert(0, Comp.Image(file=str(path)))
            if self.config_manager.cover_recall_enabled:
                await send_with_recall(
                    event, chain, self.config_manager.auto_recall_delay
                )
            else:
                await event.send(chain)
        except Exception as exc:
            logger.debug(f"下载前预览失败: {exc}")

    @filter.command("jmc", alias={"禁漫章节", "jmatlas-chapter"})
    async def download_photo_command(
        self, event: AstrMessageEvent, album_id: str = "", chapter_index: str = ""
    ):
        """下载指定章节。用法：/jmc <漫画ID> <章节序号>"""
        allowed, error = self._check_permission(event)
        if not allowed:
            yield event.plain_result(error)
            return
        if (
            not is_album_id(album_id)
            or not is_album_id(chapter_index)
            or int(chapter_index) < 1
        ):
            yield event.plain_result("❌ 用法：/jmc <数字漫画ID> <从1开始的章节序号>")
            return

        await event.send(
            MessageChain([Comp.Plain(f"⏳ 开始处理本子 {album_id} 的第 {chapter_index} 章...")])
        )
        _, message = await self._download_and_deliver(
            event, album_id, int(chapter_index)
        )
        yield event.plain_result(message)

    async def _download_and_deliver(
        self,
        event: AstrMessageEvent,
        album_id: str,
        chapter_index: int | None = None,
        *,
        skip_photos: int = 0,
        for_llm: bool = False,
        output_format: str | None = None,
    ) -> tuple[bool, str]:
        """所有下载入口共用并发限制，排队期间不占用配额。"""
        permission = self._llm_permission if for_llm else self._check_permission
        allowed, error = permission(event)
        if not allowed:
            return False, error
        raw_format = (
            output_format
            if output_format is not None
            else self.config_manager.pack_format
        )
        selected_format = raw_format.lower() if isinstance(raw_format, str) else ""
        if selected_format not in {
            "zip",
            "pdf",
            "long_img",
            "none",
        }:
            return False, "❌ 输出格式无效，可选 zip、pdf、long_img 或 none"
        if (
            selected_format != "none"
            and self.config_manager.direct_upload_mode == "onebot"
            and not supports_direct_upload(event)
        ):
            return (
                False,
                "❌ 已强制使用 OneBot 直传，但当前会话没有可用的 aiocqhttp/NapCat 接口",
            )
        if self._download_semaphore.locked():
            await event.send(
                MessageChain(
                    [Comp.Plain(f"⏳ 本子 {album_id} 已加入下载队列，请稍候...")]
                )
            )
        async with self._download_semaphore:
            return await self._download_and_deliver_job(
                event,
                album_id,
                chapter_index,
                skip_photos=skip_photos,
                for_llm=for_llm,
                output_format=selected_format,
            )

    async def _download_and_deliver_job(
        self,
        event: AstrMessageEvent,
        album_id: str,
        chapter_index: int | None = None,
        *,
        skip_photos: int = 0,
        for_llm: bool = False,
        output_format: str | None = None,
    ) -> tuple[bool, str]:
        """下载、打包并向当前会话发送。完整交付后才提交配额和章节进度。"""
        allowed, error = (
            self._llm_permission(event) if for_llm else self._check_permission(event)
        )
        if not allowed:
            return False, error

        selected_format = output_format or self.config_manager.pack_format

        ok, denial, reserved = self._reserve_quota(event)
        if not ok:
            return False, denial

        completed = False
        delivery_notice = ""
        try:
            progress = self._make_progress_callback(event, for_llm=for_llm)
            if chapter_index is None:
                result = await self.download_manager.download_album(
                    album_id, progress, skip_photos
                )
            else:
                chapter = await self.browser.get_photo_id_by_index(
                    album_id, chapter_index
                )
                if chapter is None:
                    return False, f"❌ 第 {chapter_index} 章不存在，请先查询章节数"
                result = await self.download_manager.download_photo(
                    str(chapter[0]), progress
                )

            if not result.success or result.save_path is None:
                logger.warning(f"下载 {album_id} 失败: {result.error_message}")
                return False, "❌ 下载失败，请检查编号、站点连通性或管理员日志"

            if selected_format == "pdf" and not result.all_success:
                return False, "❌ 部分图片或章节下载失败，已停止生成 PDF，已下载内容保留在服务器"

            packer = JMPacker(selected_format, self.config_manager.pack_password)
            output_name = generate_album_filename(
                album_id=album_id,
                password=self.config_manager.pack_password,
                chapter_idx=chapter_index,
                show_password=self.config_manager.filename_show_password,
            )
            packed = await asyncio.to_thread(
                packer.pack, result.save_path, output_name, result.work_dir
            )
            if not packed.success or packed.output_path is None:
                logger.warning(f"漫画 {album_id} 打包失败: {packed.error_message}")
                return False, "❌ 打包失败，已保留已下载图片，请查看管理员日志"

            allowed, error = (
                self._llm_permission(event)
                if for_llm
                else self._check_permission(event)
            )
            if not allowed:
                return False, error

            if packed.format != "none":
                direct_mode = self.config_manager.direct_upload_mode
                if direct_mode == "onebot" and not supports_direct_upload(event):
                    raise DeliveryError(
                        "已强制使用 OneBot 直传，但当前会话没有可用的 aiocqhttp/NapCat 接口。"
                    )
                direct_upload = direct_mode == "onebot" or (
                    direct_mode == "auto" and supports_direct_upload(event)
                )
                delivery_notice = await send_file(
                    event,
                    packed.output_path,
                    direct_upload=direct_upload,
                    shared_root=self.config_manager.onebot_shared_download_dir,
                    onebot_root=self.config_manager.onebot_download_dir,
                    max_size_mb=self.config_manager.direct_upload_max_mb,
                    recall=self.config_manager.auto_recall_enabled,
                    recall_delay=self.config_manager.auto_recall_delay,
                )

            completed = result.all_success
            if (
                packed.format != "none"
                and self.config_manager.auto_delete_after_send
                and result.work_dir is not None
            ):
                await asyncio.to_thread(JMPacker.cleanup, result.work_dir)

            if for_llm:
                status = (
                    "已保存到服务器" if packed.format == "none" else "已发送至当前会话"
                )
                scope = (
                    f"第 {chapter_index} 章" if chapter_index is not None else "整本"
                )
                notice = "（部分图片或章节下载失败）" if not result.all_success else ""
                suffix = f" {delivery_notice}" if delivery_notice else ""
                return completed, f"漫画 {album_id} {scope}：{status}{notice}。{suffix}"
            message = MessageFormatter.format_download_result(result, packed)
            if delivery_notice:
                message += f"\n{delivery_notice}"
            return completed, message
        except DeliveryError as exc:
            logger.warning(f"漫画 {album_id} 文件交付失败: {exc}")
            return False, f"❌ 文件交付失败：{exc}\n已保留本地文件，未扣除本次配额。"
        except Exception as exc:
            logger.exception(f"下载或发送漫画 {album_id} 失败: {exc}")
            return False, "❌ 下载或文件发送失败，请查看管理员日志"
        finally:
            if not completed:
                self._refund_quota(event, reserved)

    async def _lookup_for_llm(
        self,
        event: AstrMessageEvent | None,
        keyword: object,
        album_id: object,
        page: object,
    ) -> str:
        allowed, error = self._llm_permission(event)
        if not allowed:
            return error
        if (keyword is None) == (album_id is None):
            return "请在 keyword（搜索）和 album_id（详情）中填写一项。"

        try:
            if album_id is not None:
                if not is_album_id(album_id):
                    return "album_id 必须是数字漫画 ID 字符串。"
                detail = await self.browser.get_album_detail(album_id)
                payload = (
                    {"album": lookup_metadata(detail)} if detail else {"album": None}
                )
            else:
                if not isinstance(keyword, str) or not 1 <= len(keyword.strip()) <= 200:
                    return "keyword 必须包含 1–200 个字符。"
                if type(page) is not int or page < 1:
                    return "page 必须是大于 0 的整数。"
                mode, term = parse_search_query(keyword)
                if not term:
                    return "搜索词不能为空。"
                albums = await self.browser.search_albums(term, page, mode)
                limit = max(1, min(20, self.config_manager.search_page_size))
                payload = {
                    "page": page,
                    "albums": [lookup_metadata(album) for album in albums[:limit]],
                }
            return json.dumps(payload, ensure_ascii=False)
        except Exception as exc:
            logger.warning(f"LLM 查询 JM 失败: {exc}")
            return "查询失败，请检查编号或站点连通性。"

    async def _download_for_llm(
        self,
        event: AstrMessageEvent | None,
        album_id: object,
        chapter_index: object,
        output_format: object = None,
    ) -> str:
        allowed, error = self._llm_permission(event)
        if not allowed:
            return error
        if not is_album_id(album_id):
            return "album_id 必须是数字漫画 ID 字符串。"
        if chapter_index is not None and (
            type(chapter_index) is not int or chapter_index < 1
        ):
            return "chapter_index 必须是从 1 开始的整数。"
        if output_format is not None and (
            not isinstance(output_format, str)
            or output_format not in {"zip", "pdf", "long_img", "none"}
        ):
            return "output_format 必须是 zip、pdf、long_img 或 none。"
        _, message = await self._download_and_deliver(
            event,
            album_id,
            chapter_index,
            for_llm=True,
            output_format=output_format,
        )
        return message

    @filter.command("jms", alias={"禁漫搜", "jmatlas-search", "禁漫搜索"})
    async def search_command(
        self, event: AstrMessageEvent, keyword: str = "", page: int = 1
    ):
        """
        搜索漫画

        用法: /jms <关键词> [页码]
        支持标签、作者、角色、作品，也可用 tag:/author:/actor:/work:。
        示例: /jms 标签名
        示例: /jms tag:全彩 2
        """
        # 权限检查
        has_perm, error_msg = self._check_permission(event)
        if not has_perm:
            yield event.plain_result(error_msg)
            return

        if not keyword:
            yield event.plain_result(
                "❌ 请提供搜索关键词\n用法: /jms <关键词> [页码]\n"
                "可用前缀：标签：、作者：、角色：、作品：\n"
                "示例：/禁漫搜 标签：全彩 2"
            )
            return

        raw_query = str(keyword).strip()
        if not raw_query:
            yield event.plain_result("❌ 搜索关键词不能为空")
            return

        # 解析搜索类型前缀（tag:/author:/actor:/work:），默认综合搜索
        mode, search_term = parse_search_query(raw_query)

        if not search_term:
            yield event.plain_result("❌ 搜索关键词不能为空")
            return

        # 验证页码
        try:
            page = int(page)
            if page < 1:
                page = 1
        except (ValueError, TypeError):
            page = 1

        try:
            mode_name = SEARCH_MODE_NAMES.get(mode, "综合")
            yield event.plain_result(
                f"🔍 正在搜索[{mode_name}]: {search_term} (第{page}页)..."
            )

            results = await self.browser.search_albums(search_term, page, mode)

            # 限制结果数量
            page_size = self.config_manager.search_page_size
            results = results[:page_size]

            # 使用原始查询串（含前缀）以便翻页提示可复用
            result_msg = MessageFormatter.format_search_results(
                results, raw_query, page
            )
            yield event.plain_result(result_msg)

        except Exception as e:
            logger.error(f"搜索失败: {e}")
            etype, emsg = classify_exception(e)
            yield event.plain_result(MessageFormatter.format_error(etype, emsg))

    @filter.command("jmi", alias={"禁漫详情", "jmatlas-info"})
    async def info_command(self, event: AstrMessageEvent, album_id: str = ""):
        """
        查看本子详情

        用法: /jmi <ID>
        示例: /jmi 123456
        """
        # 权限检查
        has_perm, error_msg = self._check_permission(event)
        if not has_perm:
            yield event.plain_result(error_msg)
            return

        if not album_id:
            yield event.plain_result(
                "❌ 请提供本子ID\n用法: /jmi <ID>\n示例: /jmi 123456"
            )
            return

        album_id = str(album_id).strip()
        if not is_album_id(album_id):
            yield event.plain_result(MessageFormatter.format_error("invalid_id"))
            return

        try:
            yield event.plain_result(f"📖 正在获取本子 {album_id} 的详情...")

            detail = await self.browser.get_album_detail(album_id)

            if not detail:
                yield event.plain_result(MessageFormatter.format_error("not_found"))
                return

            # 根据配置决定是否发送封面图片
            if self.config_manager.send_cover_preview:
                cover_dir = self.config_manager.download_dir / "covers"
                cover_path = await self.browser.get_album_cover(album_id, cover_dir)

                if cover_path and cover_path.exists():
                    # 构建封面消息链
                    from astrbot.api.event import MessageChain

                    cover_chain = MessageChain(
                        [
                            Comp.Image(file=str(cover_path)),
                            Comp.Plain(MessageFormatter.format_album_info(detail)),
                        ]
                    )

                    # 根据配置决定是否对封面消息自动撤回
                    if self.config_manager.cover_recall_enabled:
                        await send_with_recall(
                            event,
                            cover_chain,
                            self.config_manager.auto_recall_delay,
                        )
                    else:
                        yield event.chain_result(cover_chain.chain)
                else:
                    yield event.plain_result(MessageFormatter.format_album_info(detail))
            else:
                yield event.plain_result(MessageFormatter.format_album_info(detail))

        except Exception as e:
            logger.error(f"获取详情失败: {e}")
            etype, emsg = classify_exception(e)
            yield event.plain_result(MessageFormatter.format_error(etype, emsg))

    @filter.command("jmrank", alias={"禁漫排行", "jmatlas-rank"})
    async def ranking_command(
        self,
        event: AstrMessageEvent,
        arg1: str = None,
        arg2: str = None,
        arg3: str = None,
    ):
        """
        查看排行榜

        用法: /jmrank [day/week/month] [分类] [页码]
        示例: /jmrank week hanman 1
        """
        # 权限检查
        has_perm, error_msg = self._check_permission(event)
        if not has_perm:
            yield event.plain_result(error_msg)
            return

        from .core.browser import JMBrowser

        categories = JMBrowser.get_category_list()
        localized_args = {
            MessageFormatter.CATEGORY_NAMES[category].lower(): category
            for category in categories
        }
        localized_args.update(
            {
                "今日": "day",
                "本周": "week",
                "本月": "month",
                "日": "day",
                "周": "week",
                "月": "month",
            }
        )

        # 智能解析参数：榜单类型 / 分类 / 页码，顺序任意
        ranking_type = "week"
        category = "all"
        page = 1

        for arg in (arg1, arg2, arg3):
            if arg is None:
                continue
            arg_lower = str(arg).lower().strip()
            arg_lower = localized_args.get(arg_lower, arg_lower)
            if arg_lower in ("day", "week", "month"):
                ranking_type = arg_lower
            elif arg_lower.isdigit():
                page = max(1, int(arg_lower))
            elif arg_lower in categories:
                category = arg_lower
            else:
                yield event.plain_result(
                    f"❌ 无效参数: {arg}\n"
                    "用法: /jmrank [day/week/month] [分类] [页码]\n"
                    "示例：/禁漫排行 本周 韩漫"
                )
                return

        try:
            type_names = {"day": "日", "week": "周", "month": "月"}
            type_name = type_names.get(ranking_type, "周")
            cat_name = MessageFormatter.CATEGORY_NAMES.get(category, category)
            cat_prefix = "" if category == "all" else f"{cat_name}·"
            yield event.plain_result(
                f"🏆 正在获取{cat_prefix}{type_name}排行榜第{page}页..."
            )

            if ranking_type == "day":
                results = await self.browser.get_day_ranking(page, category)
            elif ranking_type == "week":
                results = await self.browser.get_week_ranking(page, category)
            else:
                results = await self.browser.get_month_ranking(page, category)

            # 限制结果数量
            page_size = self.config_manager.search_page_size
            results = results[:page_size]

            result_msg = MessageFormatter.format_ranking_results(
                results, ranking_type, page, category
            )
            yield event.plain_result(result_msg)

        except Exception as e:
            logger.error(f"获取排行榜失败: {e}")
            etype, emsg = classify_exception(e)
            yield event.plain_result(MessageFormatter.format_error(etype, emsg))

    @filter.command("jmrec", alias={"禁漫推荐", "jmatlas-recommend"})
    async def recommend_command(
        self,
        event: AstrMessageEvent,
        arg1: str = None,
        arg2: str = None,
        arg3: str = None,
        arg4: str = None,
    ):
        """
        推荐浏览 - 按分类/排序/时间浏览漫画

        用法: /jmrec [分类] [排序] [时间] [页码]
        示例: /jmrec hanman hot week 1
        """
        # 权限检查
        has_perm, error_msg = self._check_permission(event)
        if not has_perm:
            yield event.plain_result(error_msg)
            return

        # 支持的参数值
        from .core.browser import JMBrowser

        categories = JMBrowser.get_category_list()
        orders = JMBrowser.get_order_list()
        times = JMBrowser.get_time_list()
        localized_args = {
            MessageFormatter.CATEGORY_NAMES[name].lower(): name for name in categories
        }
        localized_args.update(
            {MessageFormatter.ORDER_NAMES[name]: name for name in orders}
        )
        localized_args.update(
            {MessageFormatter.TIME_NAMES[name]: name for name in times}
        )

        # 默认值
        category = "all"
        order_by = "hot"
        time_range = "week"
        page = 1

        # 追踪哪些参数类型已被显式设置
        category_set = False
        order_set = False
        time_set = False

        # 如果第一个参数是 help，显示帮助
        if arg1 and arg1.lower() in ("help", "帮助"):
            yield event.plain_result(MessageFormatter.format_recommend_help())
            return

        # 智能解析参数（按顺序：分类 -> 排序 -> 时间 -> 页码）
        args = [arg1, arg2, arg3, arg4]
        for arg in args:
            if arg is None:
                continue

            arg_lower = str(arg).lower().strip()
            arg_lower = localized_args.get(arg_lower, arg_lower)

            # 尝试解析为页码（纯数字）
            if arg_lower.isdigit():
                page = int(arg_lower)
                if page < 1:
                    page = 1
                continue

            # 尝试匹配分类
            if arg_lower in categories:
                if category_set:
                    yield event.plain_result(
                        f"❌ 检测到重复的分类参数: {arg}\n"
                        f"当前已设置分类为: {category}\n"
                        f"💡 每种类型只能指定一个参数"
                    )
                    return
                category = arg_lower
                category_set = True
                continue

            # 尝试匹配排序
            if arg_lower in orders:
                if order_set:
                    yield event.plain_result(
                        f"❌ 检测到重复的排序参数: {arg}\n"
                        f"当前已设置排序为: {order_by}\n"
                        f"💡 每种类型只能指定一个参数"
                    )
                    return
                order_by = arg_lower
                order_set = True
                continue

            # 尝试匹配时间
            if arg_lower in times:
                if time_set:
                    yield event.plain_result(
                        f"❌ 检测到重复的时间参数: {arg}\n"
                        f"当前已设置时间为: {time_range}\n"
                        f"💡 每种类型只能指定一个参数"
                    )
                    return
                time_range = arg_lower
                time_set = True
                continue

            # 未知参数，显示帮助提示
            yield event.plain_result(
                f"❌ 未知参数: {arg}\n💡 使用 /jmrec help 查看帮助"
            )
            return

        try:
            # 显示加载提示
            cat_name = MessageFormatter.CATEGORY_NAMES.get(category, category)
            order_name = MessageFormatter.ORDER_NAMES.get(order_by, order_by)
            time_name = MessageFormatter.TIME_NAMES.get(time_range, time_range)
            yield event.plain_result(
                f"🎯 正在获取 {cat_name} · {time_name}{order_name} 第{page}页..."
            )

            # 获取推荐内容
            results = await self.browser.get_category_albums(
                category=category,
                order_by=order_by,
                time_range=time_range,
                page=page,
            )

            # 限制结果数量
            page_size = self.config_manager.search_page_size
            results = results[:page_size]

            # 格式化并发送结果
            result_msg = MessageFormatter.format_recommend_results(
                results, category, order_by, time_range, page
            )
            yield event.plain_result(result_msg)

        except Exception as e:
            logger.error(f"获取推荐内容失败: {e}")
            if self.debug_mode:
                import traceback

                logger.error(traceback.format_exc())
            etype, emsg = classify_exception(e)
            yield event.plain_result(MessageFormatter.format_error(etype, emsg))

    @filter.command("jmlogin", alias={"禁漫登录", "jmatlas-login"})
    async def login_command(
        self, event: AstrMessageEvent, username: str = "", password: str = ""
    ):
        """
        登录JM账号（仅限私聊）

        用法: /jmlogin <用户名> <密码>
        示例: /jmlogin myuser mypass
        """
        # 权限检查
        has_perm, error_msg = self._check_account_permission(event)
        if not has_perm:
            yield event.plain_result(error_msg)
            return

        # 参数检查
        if not username or not password:
            yield event.plain_result(
                "❌ 请提供用户名和密码\n用法: /jmlogin <用户名> <密码>\n示例: /jmlogin myuser mypass"
            )
            return

        try:
            yield event.plain_result("🔐 正在登录...")

            success, message = await self.auth_manager.login(username, password)

            if success:
                yield event.plain_result(f"✅ {message}")
            else:
                yield event.plain_result(f"❌ {message}")

        except Exception as e:
            logger.error(f"登录失败: {type(e).__name__}")
            yield event.plain_result("❌ 登录失败，请检查账号配置和站点连通性")

    @filter.command("jmlogout", alias={"禁漫退出", "jmatlas-logout"})
    async def logout_command(self, event: AstrMessageEvent):
        """
        登出JM账号

        用法: /jmlogout
        """
        # 权限检查
        has_perm, error_msg = self._check_account_permission(event)
        if not has_perm:
            yield event.plain_result(error_msg)
            return

        success, message = self.auth_manager.logout()

        if success:
            yield event.plain_result(f"✅ {message}")
        else:
            yield event.plain_result(f"❌ {message}")

    @filter.command("jmstatus", alias={"禁漫状态", "jmatlas-status"})
    async def status_command(self, event: AstrMessageEvent):
        """
        查看登录状态

        用法: /jmstatus
        """
        # 权限检查
        has_perm, error_msg = self._check_account_permission(event)
        if not has_perm:
            yield event.plain_result(error_msg)
            return

        status = self.auth_manager.get_login_status()

        if status["logged_in"]:
            yield event.plain_result(f"✅ 已登录\n👤 用户名: {status['username']}")
        else:
            yield event.plain_result(
                "❌ 当前未登录\n💡 使用 /jmlogin <用户名> <密码> 登录"
            )

    @filter.command("jmfav", alias={"禁漫收藏", "jmatlas-favorites"})
    async def favorites_command(
        self, event: AstrMessageEvent, arg1: str = None, arg2: str = None
    ):
        """
        查看我的收藏 / 收藏 / 取消收藏本子

        用法:
          /jmfav [页码] [收藏夹ID]   查看收藏
          /jmfav add <本子ID>        收藏指定本子
          /jmfav del <本子ID>        取消收藏指定本子
        示例: /jmfav 1
        示例: /jmfav add 123456
        示例: /jmfav del 123456
        """
        # 权限检查
        has_perm, error_msg = self._check_account_permission(event)
        if not has_perm:
            yield event.plain_result(error_msg)
            return

        # 检查登录状态
        logged_in, login_msg = await self.auth_manager.ensure_logged_in()
        if not logged_in:
            yield event.plain_result(f"❌ {login_msg}\n💡 请先使用 /jmlogin 登录")
            return

        client = self.auth_manager.get_client()

        # 子命令：收藏 / 取消收藏本子
        sub = str(arg1).lower().strip() if arg1 is not None else ""
        sub = {"添加": "add", "取消": "del", "删除": "del"}.get(sub, sub)
        if sub in ("add", "del", "remove"):
            is_add = sub == "add"
            album_id = str(arg2).strip() if arg2 is not None else ""
            if not is_album_id(album_id):
                verb = "add" if is_add else "del"
                yield event.plain_result(
                    f"❌ 请提供有效的本子ID\n用法: /jmfav {verb} <本子ID>\n"
                    f"示例: /jmfav {verb} 123456"
                )
                return

            if is_add:
                yield event.plain_result(f"⭐ 正在收藏本子 {album_id}...")
                success, msg = await self.browser.add_favorite(client, album_id)
                fail_prefix = "收藏失败"
            else:
                yield event.plain_result(f"🗑️ 正在取消收藏本子 {album_id}...")
                success, msg = await self.browser.remove_favorite(client, album_id)
                fail_prefix = "取消收藏失败"

            if success:
                yield event.plain_result(f"✅ {msg}")
            else:
                yield event.plain_result(f"❌ {fail_prefix}: {msg}")
            return

        # 默认：查看收藏夹
        page = 1
        folder_id = "0"
        if arg1 is not None:
            try:
                page = max(1, int(arg1))
            except (ValueError, TypeError):
                page = 1
        if arg2 is not None:
            folder_id = str(arg2).strip() or "0"

        try:
            yield event.plain_result(f"⭐ 正在获取收藏夹第{page}页...")

            albums, folders = await self.browser.get_favorites(
                client, page, folder_id, self.auth_manager.current_user or ""
            )

            result_msg = MessageFormatter.format_favorites(albums, folders, page)
            yield event.plain_result(result_msg)

        except Exception as e:
            logger.error(f"获取收藏夹失败: {e}")
            etype, emsg = classify_exception(e)
            yield event.plain_result(MessageFormatter.format_error(etype, emsg))

    # ==================== 订阅功能 ====================

    @filter.command("jmsub", alias={"禁漫订阅", "jmatlas-subscribe"})
    async def subscribe_command(self, event: AstrMessageEvent, album_id: str = ""):
        """
        订阅本子更新

        用法: /jmsub <ID>
        """
        has_perm, error_msg = self._check_permission(event)
        if not has_perm:
            yield event.plain_result(error_msg)
            return

        if not album_id:
            yield event.plain_result("❌ 请提供本子ID\n用法: /jmsub <ID>")
            return

        album_id = str(album_id).strip()
        if not is_album_id(album_id):
            yield event.plain_result(MessageFormatter.format_error("invalid_id"))
            return

        umo = event.unified_msg_origin
        if self.subscription_manager.exists(umo, album_id):
            yield event.plain_result(f"ℹ️ 本会话已订阅本子 {album_id}")
            return

        yield event.plain_result(f"🔔 正在订阅本子 {album_id}...")

        try:
            detail = await self.browser.get_album_detail(album_id)
        except Exception as e:
            logger.error(f"订阅时获取详情失败: {e}")
            etype, emsg = classify_exception(e)
            yield event.plain_result(MessageFormatter.format_error(etype, emsg))
            return
        if not detail:
            yield event.plain_result(MessageFormatter.format_error("not_found"))
            return

        title = detail.get("title", "")
        count = int(detail.get("photo_count", 0) or 0)
        ok = self.subscription_manager.add(
            umo, album_id, event.get_sender_id(), title, count
        )
        if ok:
            yield event.plain_result(
                f"✅ 已订阅【{album_id}】{title}\n"
                f"当前章节: {count}\n"
                f"有更新会在本会话提醒"
            )
        else:
            yield event.plain_result("❌ 订阅失败，请稍后重试")

    @filter.command("jmunsub", alias={"禁漫取消订阅", "jmatlas-unsubscribe"})
    async def unsubscribe_command(self, event: AstrMessageEvent, album_id: str = ""):
        """
        取消订阅

        用法: /jmunsub <ID>
        """
        has_perm, error_msg = self._check_permission(event)
        if not has_perm:
            yield event.plain_result(error_msg)
            return

        if not album_id:
            yield event.plain_result("❌ 请提供本子ID\n用法: /jmunsub <ID>")
            return

        album_id = str(album_id).strip()
        umo = event.unified_msg_origin
        if self.subscription_manager.remove(umo, album_id):
            yield event.plain_result(f"✅ 已取消订阅本子 {album_id}")
        else:
            yield event.plain_result(f"ℹ️ 本会话未订阅本子 {album_id}")

    @filter.command("jmsublist", alias={"禁漫订阅列表", "jmatlas-subscriptions"})
    async def subscription_list_command(self, event: AstrMessageEvent):
        """
        查看本会话的订阅列表

        用法: /jmsublist
        """
        has_perm, error_msg = self._check_permission(event)
        if not has_perm:
            yield event.plain_result(error_msg)
            return

        subs = self.subscription_manager.list_for(event.unified_msg_origin)
        yield event.plain_result(MessageFormatter.format_subscriptions(subs))

    @filter.command("jmupdate", alias={"禁漫更新", "jmatlas-update"})
    async def update_command(self, event: AstrMessageEvent, album_id: str = ""):
        """下载订阅后的新章节。用法：/jmupdate <漫画ID>"""
        allowed, error = self._check_permission(event)
        if not allowed:
            yield event.plain_result(error)
            return
        if not is_album_id(album_id):
            yield event.plain_result("❌ 用法：/jmupdate <数字漫画ID>")
            return

        key = event.unified_msg_origin, album_id
        if key in self._active_updates:
            yield event.plain_result("⏳ 本会话已在检查或下载这本漫画的更新")
            return
        self._active_updates.add(key)
        try:
            skip = self.subscription_manager.get_last_count(*key)
            if skip is None:
                await event.send(
                    MessageChain([Comp.Plain(f"本会话尚未订阅 {album_id}，开始处理整本下载...")])
                )
                _, message = await self._download_and_deliver(event, album_id)
                yield event.plain_result(message)
                return

            detail = await self.browser.get_album_detail(album_id)
            if not detail:
                yield event.plain_result(MessageFormatter.format_error("not_found"))
                return
            current = int(detail.get("photo_count") or 0)
            if current <= skip:
                yield event.plain_result(
                    f"✅ 本子 {album_id} 暂无新章节（当前 {current} 章）"
                )
                return

            await event.send(
                MessageChain([Comp.Plain(f"📥 开始处理新增的 {current - skip} 章下载...")])
            )
            completed, message = await self._download_and_deliver(
                event, album_id, skip_photos=skip
            )
            if completed:
                self.subscription_manager.update_count(*key, current)
            yield event.plain_result(message)
        except Exception as exc:
            logger.warning(f"检查更新失败: {exc}")
            yield event.plain_result("❌ 检查更新失败，请稍后重试")
        finally:
            self._active_updates.discard(key)

    # ==================== 订阅后台检查 ====================

    async def _subscription_loop(self) -> None:
        """后台定时检查订阅本子是否有新章节"""
        await asyncio.sleep(30)  # 启动缓冲，避免与初始化争抢
        while True:
            interval = self.config_manager.subscribe_check_interval
            if interval <= 0:
                logger.info("订阅检查间隔为 0，停止后台检查")
                return
            try:
                await self._check_subscriptions_once()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.error(f"订阅检查出错: {e}")
            await asyncio.sleep(max(60, interval))

    async def _check_subscriptions_once(self) -> None:
        """检查所有订阅一次，发现更新则通知对应会话"""
        if not JMBrowser.is_available():
            return

        subs = self.subscription_manager.list_all()
        if not subs:
            return

        for sub in subs:
            umo, album_id, user_id = sub["umo"], sub["album_id"], sub["user_id"]
            if not self.config_manager.is_session_allowed(
                umo
            ) or not self.config_manager.is_admin(user_id):
                continue
            try:
                detail = await self.browser.get_album_detail(album_id)
                if not detail:
                    continue
                current = int(detail.get("photo_count", 0) or 0)
                last = sub["notified_count"]
                if current > last:
                    title = detail.get("title") or sub.get("title") or ""
                    sent = await self._notify_update(
                        umo, album_id, user_id, title, last, current
                    )
                    if sent:
                        self.subscription_manager.mark_notified(umo, album_id, current)
            except Exception as e:
                logger.debug(f"检查订阅 {sub.get('album_id')} 失败: {e}")
            await asyncio.sleep(2)  # 轻微限速，降低风控风险

    async def _notify_update(
        self, umo: str, album_id: str, user_id: str, title: str, last: int, current: int
    ) -> bool:
        """向订阅会话推送更新通知"""
        if not self.config_manager.is_session_allowed(
            umo
        ) or not self.config_manager.is_admin(user_id):
            return False
        if not self.subscription_manager.exists(umo, album_id):
            return False

        text = (
            f"🔔 订阅更新\n"
            f"【{album_id}】{title}\n"
            f"章节: {last} → {current}\n"
            f"💡 /jmupdate {album_id} 获取新章节，或 /jm {album_id} 下载全部"
        )
        return await self.context.send_message(umo, MessageChain([Comp.Plain(text)]))

    async def terminate(self) -> None:
        """插件卸载时取消后台任务"""
        task = getattr(self, "_subscription_task", None)
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:
                pass
        logger.info("JM Atlas 插件已卸载")
