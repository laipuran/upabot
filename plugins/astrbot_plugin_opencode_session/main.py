"""为 opencode Go 注入稳定的 x-opencode-session 请求头。

opencode Go 要求每个对话在请求头里带一个稳定的会话 ID
(https://opencode.ai/docs/console/go/#where-can-i-use-it)。
AstrBot 本来就为每个对话带了 x-astrbot-conversation-id，这里把它
同步写一份到 x-opencode-session；拿不到对话 ID 时退回到固定值。
"""

import uuid

from astrbot.api.star import Context, Star

_HEADER = "x-opencode-session"
_FALLBACK = str(uuid.uuid5(uuid.NAMESPACE_URL, "astrbot:opencode-go:fallback"))


def _make_wrapper(orig):
    def wrapper(conversation_id=None):
        headers = orig(conversation_id)
        headers[_HEADER] = str(conversation_id) if conversation_id else _FALLBACK
        return headers

    return wrapper


class OpenCodeSessionPlugin(Star):
    def __init__(self, context: Context):
        super().__init__(context)
        self._patch()

    def _patch(self):
        try:
            from astrbot.core.provider.sources import (
                openai_responses_source,
                openai_source,
            )
        except Exception:
            self.logger.exception("加载 opencode session hook 失败")
            return

        for mod in (openai_source, openai_responses_source):
            fn = getattr(mod, "build_conversation_headers", None)
            if fn is None or getattr(fn, "_opencode_session_wrapped", False):
                continue
            wrapped = _make_wrapper(fn)
            wrapped._opencode_session_wrapped = True
            mod.build_conversation_headers = wrapped
            self.logger.info(
                "已为 %s 注入 x-opencode-session 请求头", mod.__name__
            )
