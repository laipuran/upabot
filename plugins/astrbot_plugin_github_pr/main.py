import hashlib
import hmac
import json
from pathlib import Path

from aiohttp import web
from astrbot.api.event import AstrMessageEvent, MessageChain, filter
from astrbot.api.star import Context, Star
from astrbot.core.platform.message_session import MessageSession
from astrbot.core.platform.message_type import MessageType
from astrbot.core.utils.astrbot_path import get_astrbot_data_path

from .github import format_webhook, normalize_repository
from .store import Store

WEBHOOK_PORT = 8080
WEBHOOK_PATH = "/github/webhook"


class GitHubPRPlugin(Star):
    def __init__(self, context: Context, config):
        super().__init__(context)
        self.secret = str(config.get("webhook_secret", "")).strip()
        self.store = Store(
            Path(get_astrbot_data_path())
            / "plugin_data"
            / "astrbot_plugin_github_pr"
            / "github_pr.sqlite3"
        )
        self.app = web.Application(client_max_size=25 * 1024 * 1024)
        self.app.router.add_get("/healthz", self.health)
        self.app.router.add_post(WEBHOOK_PATH, self.receive_webhook)
        self.runner: web.AppRunner | None = None

    async def initialize(self):
        if not self.secret:
            raise ValueError(
                "请先在 GitHub PR 插件配置中设置 webhook_secret；未设置时不会启动 Webhook。"
            )
        await self.store.initialize()
        self.runner = web.AppRunner(self.app, access_log=None)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "0.0.0.0", WEBHOOK_PORT)
        try:
            await site.start()
        except BaseException:
            await self.runner.cleanup()
            self.runner = None
            raise
        self.logger.info("GitHub PR webhook listening on port %s", WEBHOOK_PORT)

    async def terminate(self):
        if self.runner is not None:
            await self.runner.cleanup()
            self.runner = None

    async def health(self, request: web.Request):
        return web.Response(text="ok")

    async def receive_webhook(self, request: web.Request):
        body = await request.read()
        signature = request.headers.get("X-Hub-Signature-256", "")
        expected = "sha256=" + hmac.new(
            self.secret.encode(), body, hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(signature, expected):
            return web.Response(status=401, text="Invalid signature")

        delivery_id = request.headers.get("X-GitHub-Delivery", "")
        if not delivery_id:
            return web.Response(status=400, text="Missing delivery ID")
        try:
            data = json.loads(body)
        except (UnicodeDecodeError, json.JSONDecodeError):
            return web.Response(status=400, text="Invalid JSON")
        if not isinstance(data, dict):
            return web.Response(status=400, text="Invalid payload")

        event_type = request.headers.get("X-GitHub-Event", "")
        message = format_webhook(event_type, data)
        if message is None:
            return web.Response(text="Ignored")
        repository = data.get("repository", {}).get("full_name", "")
        try:
            repo = normalize_repository(repository)
        except ValueError:
            return web.Response(text="Ignored")

        failed = False
        for platform, group_id in await self.store.targets(repo):
            target = str(MessageSession(platform, MessageType.GROUP_MESSAGE, group_id))
            if await self.store.was_delivered(delivery_id, target):
                continue
            try:
                sent = await self.context.send_message(
                    target, MessageChain().message(message)
                )
                if not sent:
                    raise RuntimeError(f"AstrBot could not route message to {target}")
                await self.store.mark_delivered(delivery_id, target)
            except Exception:
                failed = True
                self.logger.exception("Could not deliver GitHub notification to %s", target)
        if failed:
            return web.Response(status=503, text="One or more notifications failed")
        return web.Response(text="OK")

    @filter.platform_adapter_type(filter.PlatformAdapterType.AIOCQHTTP)
    @filter.command("gh", priority=50)
    async def command(self, event: AstrMessageEvent):
        if event.get_sender_id() == event.get_self_id():
            return
        event.should_call_llm(True)
        event.stop_event()
        group_id = event.get_group_id()
        if not group_id:
            await event.send(event.plain_result("请在群聊中管理仓库绑定。"))
            return

        parts = event.message_str.split()
        arguments = parts[1:] if parts and parts[0].lower() in {"gh", "/gh"} else parts
        action = arguments[0].lower() if arguments else "help"
        try:
            if action == "bind" and len(arguments) == 2:
                repo = normalize_repository(arguments[1])
                created = await self.store.bind(event.get_platform_id(), group_id, repo)
                reply = f"已绑定 {repo}。" if created else f"本群已绑定 {repo}。"
            elif action == "unbind" and len(arguments) == 2:
                repo = normalize_repository(arguments[1])
                removed = await self.store.unbind(event.get_platform_id(), group_id, repo)
                reply = f"已解绑 {repo}。" if removed else f"本群未绑定 {repo}。"
            elif action == "list" and len(arguments) == 1:
                repos = await self.store.repositories(event.get_platform_id(), group_id)
                reply = "本群绑定的仓库：\n" + "\n".join(repos) if repos else "本群尚未绑定仓库。"
            else:
                reply = (
                    "GitHub PR 通知命令：\n"
                    "/gh bind owner/repo - 绑定仓库\n"
                    "/gh unbind owner/repo - 解绑仓库\n"
                    "/gh list - 查看本群绑定"
                )
        except ValueError as exc:
            reply = str(exc)
        except Exception:
            self.logger.exception("GitHub repository binding command failed")
            reply = "仓库绑定操作失败，请稍后重试。"
        await event.send(event.plain_result(reply))
