"""
JMComic 配置管理模块
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..jmcomic_loader import import_jmcomic, is_jmcomic_available

if TYPE_CHECKING:
    from jmcomic import JmOption

JMCOMIC_AVAILABLE = is_jmcomic_available()


class JMConfigManager:
    """JMComic 配置管理器"""

    def __init__(self, plugin_config: dict[str, Any] | None, data_dir: Path):
        """
        初始化配置管理器

        Args:
            plugin_config: AstrBot插件配置
            data_dir: 插件数据目录
        """
        self.plugin_config = plugin_config if plugin_config is not None else {}
        self.data_dir = data_dir
        self._option: JmOption | None = None

    @property
    def download_dir(self) -> Path:
        """获取下载目录"""
        dir_path = self.plugin_config.get("download_dir") or "downloads"
        if not os.path.isabs(dir_path):
            dir_path = self.data_dir / dir_path
        else:
            dir_path = Path(dir_path)
        dir_path.mkdir(parents=True, exist_ok=True)
        return dir_path

    @property
    def image_suffix(self) -> str:
        """获取图片格式"""
        return self.plugin_config.get("image_suffix", ".jpg")

    @property
    def client_type(self) -> str:
        """获取客户端类型"""
        return self.plugin_config.get("client_type", "api")

    @property
    def client_domain(self) -> list[str]:
        """自定义域名列表（逗号分隔），留空则由 jmcomic 自动选择"""
        domain_str = self.plugin_config.get("client_domain", "")
        return [d.strip() for d in domain_str.split(",") if d.strip()]

    @property
    def retry_times(self) -> int:
        """请求重试次数，0 表示使用 jmcomic 默认值"""
        return self.plugin_config.get("retry_times", 0)

    @property
    def use_proxy(self) -> bool:
        """是否使用代理"""
        return self.plugin_config.get("use_proxy", False)

    @property
    def proxy_url(self) -> str:
        """获取代理地址"""
        return self.plugin_config.get("proxy_url", "")

    @property
    def max_concurrent_photos(self) -> int:
        """最大并发章节数"""
        return self.plugin_config.get("max_concurrent_photos", 3)

    @property
    def max_concurrent_images(self) -> int:
        """最大并发图片数"""
        return self.plugin_config.get("max_concurrent_images", 5)

    @property
    def pack_format(self) -> str:
        """打包格式"""
        value = str(self.plugin_config.get("pack_format", "zip")).lower()
        return value if value in {"zip", "pdf", "long_img", "none"} else "zip"

    @property
    def pack_password(self) -> str:
        """打包密码"""
        return self.plugin_config.get("pack_password", "")

    @property
    def filename_show_password(self) -> bool:
        """是否在文件名中显示密码提示"""
        return self.plugin_config.get("filename_show_password", False)

    @property
    def auto_delete_after_send(self) -> bool:
        """发送后是否自动删除"""
        return self.plugin_config.get("auto_delete_after_send", True)

    @property
    def send_cover_preview(self) -> bool:
        """是否发送封面预览"""
        return self.plugin_config.get("send_cover_preview", False)

    @property
    def show_download_progress(self) -> bool:
        """是否发送下载进度消息"""
        return self.plugin_config.get("show_download_progress", True)

    @property
    def cover_recall_enabled(self) -> bool:
        """是否启用封面消息自动撤回"""
        return self.plugin_config.get("cover_recall_enabled", False)

    @property
    def admin_only(self) -> bool:
        """是否仅管理员可用"""
        return self.plugin_config.get("admin_only", False)

    @property
    def admin_list(self) -> set:
        """管理员列表"""
        admin_str = self.plugin_config.get("admin_list", "")
        return {a.strip() for a in admin_str.split(",") if a.strip()}

    @property
    def session_whitelist(self) -> set[str]:
        """取配置中完整的 AstrBot 会话 ID。"""
        sessions = self.plugin_config.get("session_whitelist", [])
        if not isinstance(sessions, list):
            return set()
        return {
            value.strip()
            for value in sessions
            if isinstance(value, str) and value.strip()
        }

    @property
    def enable_llm_tools(self) -> bool:
        return self.plugin_config.get("enable_llm_tools", True) is True

    @property
    def search_page_size(self) -> int:
        """搜索结果每页数量"""
        return self.plugin_config.get("search_page_size", 5)

    @property
    def debug_mode(self) -> bool:
        """调试模式"""
        return self.plugin_config.get("debug_mode", False)

    @property
    def jm_username(self) -> str:
        """JM账号用户名"""
        return self.plugin_config.get("jm_username", "")

    @property
    def jm_password(self) -> str:
        """JM账号密码"""
        return self.plugin_config.get("jm_password", "")

    @property
    def auto_recall_enabled(self) -> bool:
        """是否启用自动撤回"""
        return self.plugin_config.get("auto_recall_enabled", False)

    @property
    def auto_recall_delay(self) -> int:
        """自动撤回延迟（秒）"""
        return self.plugin_config.get("auto_recall_delay", 60)

    @property
    def direct_upload_mode(self) -> str:
        """文件交付方式：auto、event 或 onebot。"""
        mode = str(self.plugin_config.get("direct_upload_mode", "auto")).lower()
        return mode if mode in {"auto", "event", "onebot"} else "auto"

    @property
    def onebot_shared_download_dir(self) -> Path | None:
        """NapCat 能读取的共享下载根目录。"""
        raw = str(self.plugin_config.get("onebot_shared_download_dir", "") or "").strip()
        path = Path(raw).expanduser() if raw else None
        if path is not None and not path.is_absolute():
            return self.download_dir / path
        return path

    @property
    def onebot_download_dir(self) -> str:
        """共享目录在 NapCat 或 OneBot 容器中的路径。"""
        return str(self.plugin_config.get("onebot_download_dir", "") or "").strip()

    @property
    def direct_upload_max_mb(self) -> int:
        """直传文件大小上限，0 表示不限制。"""
        try:
            return max(0, int(self.plugin_config.get("direct_upload_max_mb", 0)))
        except (TypeError, ValueError):
            return 0

    @property
    def max_concurrent_downloads(self) -> int:
        """整本、单章及 LLM 下载共享的并发任务数。"""
        try:
            return max(
                1,
                min(5, int(self.plugin_config.get("max_concurrent_downloads", 1))),
            )
        except (TypeError, ValueError):
            return 1

    @property
    def daily_download_limit(self) -> int:
        """每日下载次数限制，0 表示不限制"""
        return self.plugin_config.get("daily_download_limit", 0)

    @property
    def subscribe_check_interval(self) -> int:
        """订阅更新检查间隔（秒），0 表示关闭后台检查"""
        return self.plugin_config.get("subscribe_check_interval", 3600)

    @property
    def cookies_file(self) -> Path:
        """Cookies文件路径"""
        return self.data_dir / "cookies.json"

    def has_credentials(self) -> bool:
        """检查是否配置了登录凭据"""
        return bool(self.jm_username and self.jm_password)

    def is_admin(self, user_id: str) -> bool:
        """检查用户是否是管理员"""
        if not self.admin_only:
            return True  # 如果没开启管理员限制，所有人都有权限
        return str(user_id) in self.admin_list

    def is_session_allowed(self, umo: str) -> bool:
        return umo in self.session_whitelist

    def create_jm_option(self) -> JmOption | None:
        """
        创建 JmOption 配置对象

        Returns:
            JmOption 实例，如果jmcomic未安装则返回None
        """
        jmcomic = import_jmcomic()
        if jmcomic is None:
            return None

        if self._option is not None:
            return self._option

        # 构建配置字典
        option_dict = {
            # 目录规则 Bd/Aid/Pindex：基目录 / 本子ID / 章节序号。
            # 用 Aid 作目录名避免标题特殊字符或过长导致的文件系统问题；必须再带上
            # 章节维度 Pindex，否则多章节本子的各章都会写入同一目录、以相同页码
            # 文件名（00001/00002...）互相覆盖，导致下载/打包不全。
            "dir_rule": {"base_dir": str(self.download_dir), "rule": "Bd/Aid/Pindex"},
            "download": {
                "image": {"suffix": self.image_suffix},
                "threading": {
                    "photo": self.max_concurrent_photos,
                    "image": self.max_concurrent_images,
                },
            },
            "client": {"impl": self.client_type},
        }

        # 自定义域名与重试次数：留空 / 为 0 时交给 jmcomic 默认处理
        if self.client_domain:
            option_dict["client"]["domain"] = self.client_domain
        if self.retry_times > 0:
            option_dict["client"]["retry_times"] = self.retry_times

        # 添加代理配置
        # 修复 #43: Docker 环境下需要显式禁用代理，否则 jmcomic 会使用默认的系统代理
        if self.use_proxy and self.proxy_url:
            option_dict["client"]["postman"] = {
                "meta_data": {"proxies": self.proxy_url}
            }
        else:
            # 显式禁用代理，覆盖 jmcomic 的默认系统代理设置
            option_dict["client"]["postman"] = {"meta_data": {"proxies": {}}}

        # 使用字典构建 JmOption
        self._option = jmcomic.JmModuleConfig.option_class().construct(option_dict)
        return self._option

    def get_option(self) -> JmOption | None:
        """获取或创建 JmOption"""
        if self._option is None:
            self._option = self.create_jm_option()
        return self._option

    def clear_option(self) -> None:
        """丢弃含认证 Cookie 的缓存配置。"""
        self._option = None
