# DuckBot 当前架构

项目已从 NoneBot2 迁到 AstrBot，QQ 接入继续使用原有 NapCat。迁移后只有一套应用框架，不运行双框架消息分流。

```text
QQ ↔ NapCat ↔ OneBot v11 反向 WebSocket ↔ AstrBot
                                         ├─ Music Converter / Device Commands / Taboo / Electricity / GitHub PR
                                         ├─ Voice Tool / QQ Interaction Memory
                                         └─ 内置 LLM / Agent（按需配置）
```

五个独立 AstrBot 插件分别提供音乐转换、设备状态、关键词通知、电费查询和 GitHub PR 进度通知，可独立启停、配置日志级别和重载。各插件不互相导入，各自管理 HTTP、存储和渲染资源，不抽取公共基础插件。

Electricity 通过 `/电费` 或 `/elec` 交互选房，每个私聊或群聊只绑定一个房间，不受 LLM 按成员会话隔离影响。普通查询直接调用 InformationProviderApi，插件不保存余额缓存。绑定、报警阈值、检查状态和通知去重状态独立持久化；默认每小时检查低余额，不自动刷新或重试后端请求。未完成的选择流程仅保存在内存，五分钟无操作过期，操作暂不设权限限制。详见[电费插件指南](docs/electricity.md)。

GitHub PR 插件通过带 HMAC-SHA256 校验的 Webhook 接收事件；每个群聊可以绑定一个或多个仓库，绑定关系和投递去重状态持久化。插件通知 PR 新建、请求评审、评论、评审提交、更新和合并，不调用 LLM。详见[GitHub PR 插件指南](docs/github-pr.md)。

确定性功能直接执行代码；Taboo 监控以优先级 100 先于业务命令（50）和音乐转换（0）运行，避免其他插件终止事件后漏掉群消息。优先级配置放在最内层装饰器，符合 AstrBot 4.29.3 首次注册时记录选项的行为。业务命令和音乐转换会禁止本次默认模型调用，普通消息不会被插件统一终止。

Voice Tool 提供 `speak(text)` 并复用当前会话的 TTS provider，失败时向模型返回文字降级说明，音色在 WebUI 管理，详见 [docs/voice-tool.md](docs/voice-tool.md)。QQ Interaction Memory 提供短期互动上下文、被戳当场文字回复，以及独立开关和群白名单的戳/贴表情工具；默认关闭，详见 [docs/qq-interactions.md](docs/qq-interactions.md)。本阶段不增加其他工具/MCP、音乐分享上下文注入、群摘要或历史数据库导入。旧 NoneBot 数据保留在原目录，不覆盖或自动迁移；Taboo 继续使用合并插件原有的 `astrbot/data/plugin_data/astrbot_plugin_duckbot/taboo.sqlite3`，按平台实例隔离。目录名称是数据兼容约定，不代表旧插件仍需加载。群缓存只在内存中保存，每群最多 50 条、通知使用最近 10 条。

AstrBot 在宿主机以 Python 3.12 和固定 SDK v4.29.3 运行，依赖由 `uv.lock` 锁定，systemd 管理生命周期；本地插件以符号链接加载，复用 `astrbot/data`。部署与首次配置见 [docs/deploy.md](docs/deploy.md)。

QQ 接入和核心代码采用独立生命周期：`docker-compose.napcat.yml` 保留项目 `duckbot-napcat`，核心为宿主机 `duckbot-astrbot.service`。NapCat 通过 `duckbot-qq` 网桥网关连接裸机 OneBot 6199，核心重启后自动重连。日常部署由服务器 fast-forward 拉取云端 main，安装锁定依赖并重启核心，不操作 NapCat。核心不再使用 Docker Compose。

新增功能应优先复用 AstrBot 的配置、消息和模型接口。只有明确需要自然语言调用时，才额外注册 Agent 工具；普通命令不应为了执行功能先调用模型。插件依赖同时记录在 `pyproject.toml` 和各自的 `requirements.txt`，更新后刷新 `uv.lock` 并运行单元测试。
