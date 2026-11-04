import hashlib
import hmac
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from aiohttp.test_utils import TestClient, TestServer

from support import FakeEvent

from plugins.astrbot_plugin_github_pr.github import format_webhook, normalize_repository
from plugins.astrbot_plugin_github_pr.main import GitHubPRPlugin, WEBHOOK_PATH
from plugins.astrbot_plugin_github_pr.store import Store


class GitHubPRFormattingTests(unittest.TestCase):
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
        self.assertIn("状态：已提交", opened)
        self.assertIn("feature → main", opened)

        requested = format_webhook(
            "pull_request",
            {
                **payload,
                "action": "review_requested",
                "requested_reviewer": {"login": "reviewer"},
            },
        )
        self.assertIn("请求评审：reviewer", requested)

        merged = format_webhook(
            "pull_request",
            {
                **payload,
                "action": "closed",
                "pull_request": {**payload["pull_request"], "merged": True},
            },
        )
        self.assertIn("状态：已合并", merged)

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
        self.assertIn("PR 评论", message)
        self.assertIn("Looks good", message)
        self.assertIsNone(format_webhook("issue_comment", {**base, "issue": {"number": 9}}))

        review = format_webhook(
            "pull_request_review",
            {
                "repository": base["repository"],
                "pull_request": {"number": 9, "title": "A pull request"},
                "review": {"state": "changes_requested", "body": "Please revise"},
                "sender": {"login": "reviewer"},
                "action": "submitted",
            },
        )
        self.assertIn("要求修改", review)
        self.assertIn("Please revise", review)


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
