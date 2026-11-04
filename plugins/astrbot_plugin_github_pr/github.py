import re

REPOSITORY_PATTERN = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")
COMMENT_LIMIT = 300


def normalize_repository(value: str) -> str:
    value = value.strip()
    if not REPOSITORY_PATTERN.fullmatch(value):
        raise ValueError("仓库格式应为 owner/repo，例如 astrbot/astrbot。")
    return value.casefold()


def format_webhook(event_type: str, data: dict) -> str | None:
    """Render only PR lifecycle events worth notifying a bound group about."""
    repository = data.get("repository", {}).get("full_name")
    if not isinstance(repository, str) or not repository:
        return None

    if event_type == "pull_request":
        pull_request = data.get("pull_request") or {}
        action = data.get("action")
        messages = {
            "opened": "已提交",
            "reopened": "已重新打开",
            "synchronize": "有新提交",
            "ready_for_review": "已准备好评审",
            "converted_to_draft": "已转为草稿",
        }
        if action == "review_requested":
            reviewer = data.get("requested_reviewer") or {}
            team = data.get("requested_team") or {}
            requested = reviewer.get("login") or team.get("name") or team.get("slug")
            status = f"请求评审：{requested}" if requested else "请求评审"
        elif action == "review_request_removed":
            reviewer = data.get("requested_reviewer") or {}
            team = data.get("requested_team") or {}
            requested = reviewer.get("login") or team.get("name") or team.get("slug")
            status = f"已取消评审请求：{requested}" if requested else "已取消评审请求"
        elif action == "closed":
            status = "已合并" if pull_request.get("merged") else "已关闭"
        else:
            status = messages.get(action)
        if status is None:
            return None
        return _pull_request_message(
            repository,
            pull_request,
            status,
            data.get("sender", {}).get("login"),
        )

    if event_type == "issue_comment":
        issue = data.get("issue") or {}
        if not issue.get("pull_request") or data.get("action") != "created":
            return None
        comment = data.get("comment") or {}
        return _comment_message(
            repository,
            issue,
            "PR 评论",
            comment,
            data.get("sender", {}).get("login"),
        )

    if event_type == "pull_request_review_comment":
        if data.get("action") != "created":
            return None
        return _comment_message(
            repository,
            data.get("pull_request") or {},
            "代码行评论",
            data.get("comment") or {},
            data.get("sender", {}).get("login"),
        )

    if event_type == "pull_request_review":
        if data.get("action") != "submitted":
            return None
        review = data.get("review") or {}
        state = {
            "approved": "已批准",
            "changes_requested": "要求修改",
            "commented": "已提交评审意见",
        }.get(review.get("state"), "已提交评审")
        return _comment_message(
            repository,
            data.get("pull_request") or {},
            state,
            review,
            data.get("sender", {}).get("login"),
        )

    return None


def _pull_request_message(repository: str, pull_request: dict, status: str, actor: str | None):
    number = pull_request.get("number") or "?"
    title = pull_request.get("title") or "（无标题）"
    author = (pull_request.get("user") or {}).get("login") or actor or "未知"
    base = (pull_request.get("base") or {}).get("ref")
    head = (pull_request.get("head") or {}).get("ref")
    branches = f"\n分支：{head} → {base}" if head and base else ""
    url = pull_request.get("html_url") or ""
    return (
        f"🔔 GitHub PR 进度\n仓库：{repository}\nPR #{number}：{title}\n"
        f"状态：{status}\n提交者：{author}{branches}\n{url}"
    ).rstrip()


def _comment_message(
    repository: str, pull_request: dict, event_name: str, comment: dict, actor: str | None
):
    number = pull_request.get("number") or "?"
    title = pull_request.get("title") or "（无标题）"
    author = actor or (comment.get("user") or {}).get("login") or "未知"
    body = " ".join(str(comment.get("body") or "").split())
    if len(body) > COMMENT_LIMIT:
        body = body[:COMMENT_LIMIT].rstrip() + "…"
    excerpt = f"\n内容：{body}" if body else ""
    url = comment.get("html_url") or pull_request.get("html_url") or ""
    return (
        f"🔔 GitHub PR 进度\n仓库：{repository}\nPR #{number}：{title}\n"
        f"事件：{event_name}\n用户：{author}{excerpt}\n{url}"
    ).rstrip()
