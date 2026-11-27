import re
from dataclasses import dataclass

REPOSITORY_PATTERN = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")
COMMENT_LIMIT = 300


@dataclass(frozen=True)
class Notification:
    repository: str
    number: int | str
    event: str
    actor: str
    body: str
    url: str


def normalize_repository(value: str) -> str:
    value = value.strip()
    if not REPOSITORY_PATTERN.fullmatch(value):
        raise ValueError("仓库格式应为 owner/repo，例如 astrbot/astrbot。")
    return value.casefold()


def format_webhook(event_type: str, data: dict) -> Notification | None:
    """Extract the fields needed for a compact notification."""
    repository = data.get("repository", {}).get("full_name")
    if not isinstance(repository, str) or not repository:
        return None

    actor = (data.get("sender") or {}).get("login")
    action = data.get("action")
    pull_request = data.get("pull_request") or {}

    if event_type == "pull_request":
        return _lifecycle_notification(repository, pull_request, action, actor, data)
    if event_type == "issue_comment" and action == "created":
        pull_request = data.get("issue") or {}
        if not pull_request.get("pull_request"):
            return None
        event = "评论了 PR"
        comment = data.get("comment") or {}
    elif event_type == "pull_request_review_comment" and action == "created":
        event = "评论了代码"
        comment = data.get("comment") or {}
    elif event_type == "pull_request_review" and action == "submitted":
        comment = data.get("review") or {}
        event = {
            "approved": "批准了 PR",
            "changes_requested": "要求修改",
            "commented": "提交了评审意见",
        }.get(comment.get("state"), "已提交评审")
    else:
        return None

    body = " ".join(str(comment.get("body") or "").split())
    if event == "提交了评审意见" and not body:
        return None
    if len(body) > COMMENT_LIMIT:
        body = body[:COMMENT_LIMIT].rstrip() + "…"
    url = comment.get("html_url") or pull_request.get("html_url") or ""
    return Notification(
        repository,
        pull_request.get("number") or "?",
        event,
        actor or (comment.get("user") or {}).get("login") or "未知",
        body,
        url,
    )


def _lifecycle_notification(
    repository: str, pull_request: dict, action: str | None, actor: str | None, data: dict
) -> Notification | None:
    event = {
        "opened": "已提交",
        "reopened": "已重新打开",
        "synchronize": "有新提交",
        "ready_for_review": "已准备好评审",
        "converted_to_draft": "已转为草稿",
        "review_requested": "请求评审",
        "review_request_removed": "已取消评审请求",
        "closed": "已合并" if pull_request.get("merged") else "已关闭",
    }.get(action)
    if event is None:
        return None

    body = ""
    base = (pull_request.get("base") or {}).get("ref")
    if action == "opened":
        body = pull_request.get("title") or "（无标题）"
        head = (pull_request.get("head") or {}).get("ref")
        if head and base:
            body += f"\n{head} → {base}"
    elif event == "已合并" and base:
        body = f"合并到 {base}"
    elif action in {"review_requested", "review_request_removed"}:
        reviewer = data.get("requested_reviewer") or {}
        team = data.get("requested_team") or {}
        requested = reviewer.get("login") or team.get("name") or team.get("slug")
        if requested:
            body = f"评审方：{requested}"

    return Notification(
        repository,
        pull_request.get("number") or "?",
        event,
        actor or (pull_request.get("user") or {}).get("login") or "未知",
        body,
        pull_request.get("html_url") or "",
    )
