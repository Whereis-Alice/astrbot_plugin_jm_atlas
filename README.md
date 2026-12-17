<p align="center">
  <img src="logo.png" alt="JM Atlas 插件图标" width="144">
</p>

# JM Atlas

AstrBot 的 JM 漫画搜索、浏览和下载插件。可以用命令查询漫画，也可以让支持工具调用的模型先查资料，再按需求下载整本或指定章节。

## 安装与首次使用

1. 使用 **AstrBot 4.16 或更新的 4.x 版本**。在 WebUI 的插件管理中选择从 GitHub 安装，填入仓库地址。 [JM Atlas 仓库](https://github.com/Whereis-Alice/astrbot_plugin_jm_atlas)
2. 在准备开放的每个会话中向 AstrBot 发送内置命令 `/sid`，复制它返回的完整会话 ID。
3. 在 JM Atlas 的插件配置中找到 **会话白名单**（`session_whitelist`），逐项填入这些 ID 并保存。配置生效后，在该会话发送 `/jmhelp` 或 `/禁漫帮助` 查看用法。

手动安装时，将项目放入 AstrBot 工作目录的 `data/plugins/astrbot_plugin_jm_atlas/`，在 AstrBot 使用的 Python 环境中安装依赖，然后重新加载插件。

```bash
python -m pip install -r data/plugins/astrbot_plugin_jm_atlas/requirements.txt
```

### 会话白名单

白名单默认是空列表，此时命令、LLM 工具和订阅推送均不可用。系统使用 AstrBot 提供的完整会话 ID 逐项匹配。比如 `onebot-main:GroupMessage:123456789` 是一条完整 ID，实际填写时请以 `/sid` 的输出为准。群聊与私聊需要分别添加。AstrBot 开启独立会话模式时，同一个群里的不同用户也可能得到不同 ID。

管理员同样需要先进入白名单。若还要限制会话内哪些用户能用插件，请开启 `admin_only`，并在 `admin_list` 填写允许的用户 ID。普通搜索、下载和订阅无需配置 JM 账号。

## 让模型搜索和下载

模型需要支持函数调用，并在 AstrBot 当前对话中启用插件工具。JM Atlas 的 `enable_llm_tools` 默认开启，可在插件设置中关闭。命令始终使用同一份会话白名单。

| 工具 | 功能 | 参数 |
| --- | --- | --- |
| `jm_atlas_lookup` | 搜索漫画或按 ID 查看标题、作者、章节等文字资料 | `keyword`（关键词）或 `album_id`（漫画 ID），搜索时可加 `page` |
| `jm_atlas_download` | 下载整本或指定章节，并按插件设置向当前会话发送文件 | `album_id`，可加 `chapter_index`（从 1 开始）和 `output_format`（`zip`、`pdf`、`long_img`、`none`） |

可以直接对机器人说：

- “用 JM Atlas 搜一下这个标题，列出候选的 ID 和作者。”
- “查看漫画 123456 有几章，并列出前几章的标题。”
- “看一下搜索结果，下载最符合我描述的那本的第 2 章。”

只想浏览时，可以说明“只查资料”。下载工具和命令共用下载配额、打包和自动清理配置。`output_format` 省略时使用 `pack_format`；设为 `none` 时，下载内容保留在服务器本地。如果大部头漫画经常超时，可先下载单章，或在 AstrBot 调整 `provider_settings.tool_call_timeout`。

## 命令速查

下表使用 `/` 作为 AstrBot 的唤醒前缀。若部署中使用了其他前缀，请按实际配置输入。尖括号里的参数必填，方括号里的参数选填，输入命令时省略括号。

| 用途 | 命令 | 中文用法示例 |
| --- | --- | --- |
| 查看帮助 | `/jmhelp` | `/禁漫帮助` |
| 搜索漫画 | `/jms <关键词> [页码]` | `/禁漫搜 标签：全彩 2` |
| 查看详情 | `/jmi <漫画ID>` | `/禁漫详情 123456` |
| 查看排行榜 | `/jmrank [类型] [分类] [页码]` | `/禁漫排行 本周 韩漫` |
| 推荐浏览 | `/jmrec [分类] [排序] [时间] [页码]` | `/禁漫推荐 韩漫 热门 本周 2` |
| 下载整本 | `/jm <漫画ID>` | `/禁漫下载 123456` |
| 下载单章 | `/jmc <漫画ID> <章节序号>` | `/禁漫章节 123456 2` |
| 下载 PDF | `/jmpdf <漫画ID>` | `/禁漫PDF 123456` 或 `/禁漫pdf 123456` |

`/禁漫搜索` 也可搜索。默认按关键词综合查询，可以加 `标签：`、`作者：`、`角色：` 或 `作品：` 前缀，英文前缀 `tag:`、`author:`、`actor:`、`work:` 也可用。榜单类型支持 `今日`、`本周`、`本月`，对应 `day`、`week`、`month`。发送 `/禁漫推荐 帮助` 查看筛选项。单章下载使用从 1 开始的章节序号。

### 追更订阅

| 用途 | 命令 | 中文别名 |
| --- | --- | --- |
| 从当前章节开始追更 | `/jmsub <漫画ID>` | `/禁漫订阅 <漫画ID>` |
| 查看当前会话的订阅 | `/jmsublist` | `/禁漫订阅列表` |
| 下载尚未领取的新增章节，未订阅时下载整本 | `/jmupdate <漫画ID>` | `/禁漫更新 <漫画ID>` |
| 取消当前会话的订阅 | `/jmunsub <漫画ID>` | `/禁漫取消订阅 <漫画ID>` |

插件在发现新章节后提醒对应会话。完整下载并交付后才更新该会话的领取进度。`subscribe_check_interval` 默认每小时检查一次，设为 `0` 可停用推送。

### 账号和收藏

插件使用一个 JM 账号供该实例的账号功能使用。登录、退出、状态和收藏命令只允许 `admin_list` 中的用户在已加入白名单的私聊中使用。可以在 WebUI 填写 `jm_username` 和 `jm_password`，供收藏功能按需登录。

| 用途 | 命令 | 中文别名 |
| --- | --- | --- |
| 手动登录 | `/jmlogin <用户名> <密码>` | `/禁漫登录 <用户名> <密码>` |
| 退出登录 | `/jmlogout` | `/禁漫退出` |
| 查看登录状态 | `/jmstatus` | `/禁漫状态` |
| 查看收藏夹 | `/jmfav [页码] [收藏夹ID]` | `/禁漫收藏 [页码] [收藏夹ID]` |
| 添加收藏 | `/jmfav add <漫画ID>` | `/禁漫收藏 添加 123456` |
| 取消收藏 | `/jmfav del <漫画ID>` | `/禁漫收藏 取消 123456` |

若 WebUI 仍保存着账号凭据，退出登录后再次访问收藏夹会自动登录。

## 常用设置

| 配置项 | 默认值与用途 |
| --- | --- |
| `session_whitelist` | `[]`。填写允许使用插件的完整会话 ID |
| `enable_llm_tools` | `true`。允许模型使用查询和下载工具 |
| `daily_download_limit` | `0`。每位用户每日下载次数上限，`0` 表示不限额 |
| `max_concurrent_downloads` | `1`。命令、LLM 和追更下载共用的并发任务数，范围 1–5；多余任务会排队 |
| `pack_format` | `zip`。也支持 `pdf`、`long_img`（纵向长图，过长时分段打包）和 `none`（只存本地） |
| `direct_upload_mode` | `auto`。在 aiocqhttp/NapCat 有 OneBot 文件接口时上传真实 QQ 群文件或私聊文件；其他平台发送 AstrBot 文件消息。`event` 始终使用普通文件消息，`onebot` 强制直传 |
| `onebot_shared_download_dir` | AstrBot 看到的共享下载根目录。容器部署时填写宿主机映射到 AstrBot 的目录 |
| `onebot_download_dir` | NapCat/OneBot 看到的同一共享目录路径。两边路径可以不同；两个路径都留空时使用 AstrBot 本地绝对路径 |
| `direct_upload_max_mb` | `0`。OneBot 直传文件大小上限，单位 MB；超过上限会提示错误并保留文件 |
| `pack_password` | 空。设置后加密 ZIP 或 PDF |
| `filename_show_password` | `false`。开启会把密码写入文件名 |
| `download_dir` | 插件数据目录中的 `downloads`。可指定目录 |
| `auto_delete_after_send` | `true`。发送成功后清理用于发送的下载文件 |
| `send_cover_preview` | `false`。可开启命令里的封面预览 |
| `show_download_progress` | `true`。下载时发送阶段进度 |
| `client_type` | `api`。也支持 `html` |
| `client_domain`、`use_proxy`、`proxy_url` | 按需设置站点域名和代理 |
| `cover_recall_enabled`、`auto_recall_enabled` | 默认关闭。封面和普通文件消息可通过 QQ OneBot 撤回；OneBot 真实文件上传不支持按消息撤回，延迟由 `auto_recall_delay` 控制 |

下载和分享前，请确认你有权保存和分发该内容。

## 常见问题

**提示会话未授权。** 在出问题的同一会话运行 `/sid`，核对完整 ID 是否已保存。跨平台、群聊与私聊，以及启用独立会话时的 ID 各自生效。

**命令可用，但模型没调用工具。** 确认当前模型支持函数调用，当前对话允许插件工具，且 `enable_llm_tools` 已打开。可以在提示中明确要求调用 JM Atlas。下载耗时较长时可先尝试单章。

**下载完成，但发不出文件。** 确认消息平台和适配器能发送文件，并检查大小限制。AstrBot 和 NapCat 分容器部署时，请给 NapCat 挂载能读到打包文件的共享卷。普通文件消息应让两边使用相同路径；OneBot 直传可通过下面的路径映射使用不同路径。

**想让 NapCat 直接上传 QQ 文件。** `direct_upload_mode` 默认 `auto`，使用 aiocqhttp/NapCat 时会直接上传 QQ 文件。若 AstrBot 与 NapCat 在同一系统并能读取同一路径，两个映射项均可留空。分容器部署时，把同一宿主机目录挂载到两个容器，例如：

| 配置项 | 示例值 |
| --- | --- |
| 宿主机共享目录 | `D:\astrbot-share\jm`（挂载到两个容器） |
| `download_dir` | `/data/jm`（AstrBot 内的挂载路径） |
| `onebot_shared_download_dir` | `/data/jm` |
| `onebot_download_dir` | `/napcat/jm`（NapCat 内的挂载路径） |

目录必须真实存在且允许 NapCat 读取，`download_dir` 应位于共享根目录内。`onebot` 模式强制使用直传，没有可用接口或路径不可读时会提示失败。上传失败保留文件并返还本次配额；超时后请先检查 QQ 是否已收到文件，再决定是否重试。直传的 QQ 文件不能按普通消息自动撤回。

**PDF 没有发送。** PDF 会在发现坏图、缺页或文件校验失败时停止交付，已下载内容会保留在服务器，修复网络或图片问题后再重试。需要严格生成 PDF 时使用 `/jmpdf <ID>`。

**搜索或下载提示连接失败。** 检查 AstrBot 所在机器或容器的网络，以及 `client_type`、`client_domain` 和代理配置。依赖缺失时，用 AstrBot 的 Python 环境重新安装 `requirements.txt`。

**已经装了 JM-Cosmos II。** 两个插件共用 `/jm` 等命令，请在 AstrBot 中只启用其中一个。JM Atlas 有自己的插件 ID、配置和数据目录，首次安装时请重新设置会话白名单。由 JM Atlas v1.0.0 升级时，`/jmatlas-*` 命令仍可用。

## 许可证与来源

源代码沿用上游的 GNU AGPL v3 许可。 [许可证](LICENSE)

JM Atlas 在 GEMILUXVII 的 JM-Cosmos II 基础上修改，v1.1.0 参考 [CLRedfield/astrbot-plugin-jmdownloader](https://github.com/CLRedfield/astrbot-plugin-jmdownloader) 增加 PDF 下载和 OneBot 文件直传，无需另装该插件。原项目 Copyright © 2025–2026 GEMILUXVII。 [原项目](https://github.com/GEMILUXVII/astrbot_plugin_jm_cosmos)

JM Atlas 的图标以 GEMILUXVII 随原插件发布的吉祥物图为基础，重新设计了书页和地图刻度。 [上游图标](https://github.com/GEMILUXVII/astrbot_plugin_jm_cosmos/blob/821346affe2dec93de02db69496a324872ef1c40/logo.png)

框架由 AstrBot 提供，漫画查询和下载使用 JMComic-Crawler-Python。 [AstrBot](https://github.com/AstrBotDevs/AstrBot) · [JMComic-Crawler-Python](https://github.com/hect0x7/JMComic-Crawler-Python)
