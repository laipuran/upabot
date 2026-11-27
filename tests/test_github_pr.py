import hashlib
import hmac
import json
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from aiohttp.test_utils import TestClient, TestServer
from astrbot.core.platform.sources.aiocqhttp.aiocqhttp_message_event import AiocqhttpMessageEvent
from PIL import Image
from support import FakeEvent

from plugins.astrbot_plugin_github_pr.github import format_webhook, normalize_repository
from plugins.astrbot_plugin_github_pr.image_gen import render_label
from plugins.astrbot_plugin_github_pr.main import WEBHOOK_PATH, GitHubPRPlugin
from plugins.astrbot_plugin_github_pr.store import Store


class GitHubPRFormattingTests(unittest.TestCase):
    def test_labels_fit_a_mobile_thumbnail(self):
        for event, reference, actor in (
            ("批准了 PR", "impl_os#24", "Badnuker"),
            ("已取消评审请求", "owner/" + "long-repository-" * 6 + "#123456", "reviewer[bot]"),
        ):
            with self.subTest(reference=reference):
                try:
                    label = render_label(event, reference, actor)
                except OSError as exc:
                    self.skipTest(f"Chinese font unavailable: {exc}")
                with Image.open(BytesIO(label)) as image:
                    self.assertLessEqual(image.width, 2.5 * image.height)

    def test_repository_names_are_normalized_and_urls_are_rejected(self):
        self.assertEqual(normalize_repository("AstrBot/AstrBot "), "astrbot/astrbot")
        with self.assertRaises(ValueError):
            normalize_repository("https://github.com/astrbot/astrbot")

    def test_pull_request_lifecycle_events(self):
        payload = {
            "repository": {"full_name": "astrbot/astrbot"},
            "pull_request": {
                "number": 12,
                "title": "Add feature",
                "html_url": "https://github.com/astrbot/astrbot/pull/12",
                "user": {"login": "author"},
                "head": {"ref": "feature"},
                "base": {"ref": "main"},
            },
            "sender": {"login": "maintainer"},
        }
        opened = format_webhook("pull_request", {**payload, "action": "opened"})
        self.assertEqual(opened.event, "已提交")
        self.assertEqual(opened.body, "Add feature\nfeature → main")

        requested = format_webhook(
            "pull_request",
            {
                **payload,
                "action": "review_requested",
                "requested_reviewer": {"login": "reviewer"},
            },
        )
        self.assertEqual(requested.event, "请求评审")
        self.assertEqual(requested.body, "评审方：reviewer")

        merged = format_webhook(
            "pull_request",
            {
                **payload,
                "action": "closed",
                "pull_request": {**payload["pull_request"], "merged": True},
            },
        )
        self.assertEqual(merged.event, "已合并")
        self.assertEqual(merged.actor, "maintainer")
        self.assertEqual(merged.body, "合并到 main")

        closed = format_webhook("pull_request", {**payload, "action": "closed"})
        self.assertEqual(closed.event, "已关闭")
        self.assertEqual(closed.body, "")

        merged_without_base = format_webhook(
            "pull_request",
            {
                **payload,
                "action": "closed",
                "pull_request": {**payload["pull_request"], "merged": True, "base": None},
            },
        )
        self.assertEqual(merged_without_base.event, "已合并")
        self.assertEqual(merged_without_base.body, "")

    def test_comments_reviews_and_non_pr_issues(self):
        base = {
            "repository": {"full_name": "astrbot/astrbot"},
            "issue": {
                "number": 9,
                "title": "A pull request",
                "pull_request": {"url": "https://api.github.com/pulls/9"},
            },
            "comment": {"body": "Looks good", "html_url": "https://example.test/comment/1"},
            "sender": {"login": "reviewer"},
            "action": "created",
        }
        message = format_webhook("issue_comment", base)
        self.assertEqual(message.event, "评论了 PR")
        self.assertEqual(message.body, "Looks good")
        self.assertEqual(message.url, "https://example.test/comment/1")
        self.assertIsNone(format_webhook("issue_comment", {**base, "issue": {"number": 9}}))

        base = {
            "repository": base["repository"],
            "pull_request": {"number": 9, "title": "A pull request"},
            "sender": {"login": "reviewer"},
            "action": "submitted",
        }
        for state, body, expected_event in (
            ("changes_requested", "", "要求修改"),
            ("approved", None, "批准了 PR"),
            ("commented", "Please revise", "提交了评审意见"),
            ("commented", " \n\t", None),
        ):
            with self.subTest(state=state, body=body):
                review = format_webhook(
                    "pull_request_review", {**base, "review": {"state": state, "body": body}}
                )
                if expected_event is None:
                    self.assertIsNone(review)
                else:
                    self.assertEqual(review.event, expected_event)
                    self.assertEqual(review.body, body or "")


class GitHubPRPluginTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.secret = "test-webhook-secret"
        self.context = Mock()
        self.context.send_message = AsyncMock(return_value=True)
        with patch(
            "plugins.astrbot_plugin_github_pr.main.get_astrbot_data_path",
            return_value=self.temp.name,
        ):
            self.plugin = GitHubPRPlugin(self.context, {"webhook_secret": self.secret})
        self.plugin.store = Store(Path(self.temp.name) / "github_pr.sqlite3")
        await self.plugin.store.initialize()
        self.client = TestClient(TestServer(self.plugin.app))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    def signed_headers(self, body, delivery="delivery-1", event="pull_request"):
        signature = hmac.new(self.secret.encode(), body, hashlib.sha256).hexdigest()
        return {
            "X-GitHub-Event": event,
            "X-GitHub-Delivery": delivery,
            "X-Hub-Signature-256": "sha256=" + signature,
        }

    @staticmethod
    def pull_request_payload():
        return {
            "action": "opened",
            "repository": {"full_name": "AstrBot/AstrBot"},
            "pull_request": {
                "number": 7,
                "title": "Add webhook notices",
                "html_url": "https://github.com/AstrBot/AstrBot/pull/7",
                "user": {"login": "author"},
            },
            "sender": {"login": "author"},
        }

    async def test_webhook_routes_to_bound_groups_and_deduplicates_retries(self):
        await self.plugin.store.bind("qq", "101", "astrbot/astrbot")
        await self.plugin.store.bind("qq", "202", "astrbot/astrbot")
        await self.plugin.store.bind("qq", "202", "astrbot/other")
        body = json.dumps(self.pull_request_payload()).encode()
        headers = self.signed_headers(body)

        response = await self.client.post(WEBHOOK_PATH, data=body, headers=headers)
        self.assertEqual(response.status, 200)
        self.assertEqual(
            [call.args[0] for call in self.context.send_message.await_args_list],
            ["qq:GroupMessage:101", "qq:GroupMessage:202"],
        )

        response = await self.client.post(WEBHOOK_PATH, data=body, headers=headers)
        self.assertEqual(response.status, 200)
        self.assertEqual(self.context.send_message.await_count, 2)

    async def test_invalid_signature_is_rejected(self):
        response = await self.client.post(
            WEBHOOK_PATH,
            data=json.dumps(self.pull_request_payload()),
            headers={
                "X-GitHub-Event": "pull_request",
                "X-GitHub-Delivery": "bad-signature",
                "X-Hub-Signature-256": "sha256=invalid",
            },
        )
        self.assertEqual(response.status, 401)
        self.context.send_message.assert_not_awaited()

    async def test_image_and_comment_use_one_onebot_message_and_disambiguate_repositories(self):
        await self.plugin.store.bind("qq", "101", "astrbot/astrbot")
        await self.plugin.store.bind("qq", "101", "other/astrbot")
        await self.plugin.store.bind("qq", "202", "astrbot/astrbot")
        url = "https://github.com/AstrBot/AstrBot/pull/7#discussion_r1"
        payload = {
            **self.pull_request_payload(),
            "action": "created",
            "comment": {"body": "Consider a rename.", "html_url": url},
        }
        body = json.dumps(payload).encode()
        headers = self.signed_headers(body, event="pull_request_review_comment")
        with patch(
            "plugins.astrbot_plugin_github_pr.main.render_label", return_value=b"label"
        ) as render:
            response = await self.client.post(WEBHOOK_PATH, data=body, headers=headers)
        self.assertEqual(response.status, 200)
        self.assertEqual(
            [call.args for call in render.call_args_list],
            [
                ("评论了代码", "AstrBot/AstrBot#7", "author"),
                ("评论了代码", "AstrBot#7", "author"),
            ],
        )

        bot = Mock(send_group_msg=AsyncMock())
        chain = self.context.send_message.await_args_list[0].args[1]
        await AiocqhttpMessageEvent.send_message(bot, chain, is_group=True, session_id="101")
        bot.send_group_msg.assert_awaited_once()
        message = bot.send_group_msg.await_args.kwargs["message"]
        self.assertEqual([segment["type"] for segment in message], ["image", "text"])
        self.assertEqual(message[1]["data"]["text"], f"Consider a rename.\n{url}")

    async def test_missing_font_preserves_a_plain_text_notification(self):
        await self.plugin.store.bind("qq", "101", "astrbot/astrbot")
        body = json.dumps(self.pull_request_payload()).encode()
        with patch("plugins.astrbot_plugin_github_pr.main.render_label", side_effect=OSError):
            response = await self.client.post(
                WEBHOOK_PATH, data=body, headers=self.signed_headers(body)
            )
        self.assertEqual(response.status, 200)
        chain = self.context.send_message.await_args.args[1].chain
        self.assertEqual(len(chain), 1)
        self.assertEqual(
            chain[0].text,
            "AstrBot#7 · author 已提交\nAdd webhook notices\nhttps://github.com/AstrBot/AstrBot/pull/7",
        )

    async def test_retry_only_resends_failed_targets(self):
        await self.plugin.store.bind("qq", "101", "astrbot/astrbot")
        await self.plugin.store.bind("qq", "202", "astrbot/astrbot")
        self.context.send_message.side_effect = [True, False, True]
        body = json.dumps(self.pull_request_payload()).encode()
        headers = self.signed_headers(body, delivery="partial-failure")

        response = await self.client.post(WEBHOOK_PATH, data=body, headers=headers)
        self.assertEqual(response.status, 503)
        response = await self.client.post(WEBHOOK_PATH, data=body, headers=headers)
        self.assertEqual(response.status, 200)
        self.assertEqual(
            [call.args[0] for call in self.context.send_message.await_args_list],
            ["qq:GroupMessage:101", "qq:GroupMessage:202", "qq:GroupMessage:202"],
        )

    async def test_group_command_binds_a_single_repository(self):
        event = FakeEvent("gh bind AstrBot/AstrBot", group="303")
        await self.plugin.command(event)
        self.assertIn("已绑定 astrbot/astrbot", event.replies[0])
        self.assertEqual(await self.plugin.store.repositories("qq", "303"), ["astrbot/astrbot"])

        list_event = FakeEvent("gh list", group="303")
        await self.plugin.command(list_event)
        self.assertIn("astrbot/astrbot", list_event.replies[0])

        remove_event = FakeEvent("gh unbind astrbot/astrbot", group="303")
        await self.plugin.command(remove_event)
        self.assertEqual(await self.plugin.store.repositories("qq", "303"), [])
