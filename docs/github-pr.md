# GitHub PR 通知

GitHub PR 插件由 `scripts/install-host.sh` 安装到现有 AstrBot，使用 GitHub Webhook 实时接收事件，并按群聊绑定关系发送通知。每个群可以绑定一个或多个仓库，同一仓库也可以通知多个群。

## 配置 Webhook

1. 部署插件后，在 AstrBot WebUI 的 GitHub PR 插件配置中设置随机的 `webhook_secret`。插件配置文件位于 `astrbot/data/config/astrbot_plugin_github_pr_config.json`。未设置密钥时插件不会启动。
2. 保存配置后，在插件管理页重载 GitHub PR 插件；也可以重启 AstrBot 核心：

   ```bash
   sudo systemctl restart duckbot-astrbot
   ```

3. 配置 HTTPS 反向代理，将公网路径 `/github/webhook` 转发到 `http://127.0.0.1:8080/github/webhook`。插件监听宿主机 8080 端口；使用防火墙限制该端口的直接访问，只允许反向代理访问。不要将未加密的 Webhook 端口直接暴露到公网。
4. 在每个 GitHub 仓库打开 **Settings → Webhooks → Add webhook**：
   - Payload URL：`https://你的域名/github/webhook`
   - Content type：`application/json`
   - Secret：与 AstrBot 插件中的 `webhook_secret` 完全相同
   - 选择 **Pull requests**、**Issue comments**、**Pull request reviews** 和 **Pull request review comments** 事件

所有仓库可以共用一个 Webhook Secret。GitHub 添加 Webhook 时会发送 `ping`；插件验证签名后会正常应答，不会转发这条测试事件。配置生效后，可在服务器运行 `curl http://127.0.0.1:8080/healthz` 检查服务。

## 群聊绑定

在目标群聊使用以下命令。仓库名称必须是 `owner/repo`，不接受仓库 URL。

```text
/gh bind owner/repo       绑定仓库
/gh unbind owner/repo     解绑仓库
/gh list                  查看本群绑定
/gh help                  查看帮助
```

绑定、解绑和列表按 AstrBot 平台实例及群号隔离，保存在 `astrbot/data/plugin_data/astrbot_plugin_github_pr/github_pr.sqlite3`。命令目前允许群成员使用；如需限制操作权限，应在可信群内启用。

## 通知内容

插件通知 PR 新建、重新打开、新提交、请求或取消评审、准备评审、转草稿、关闭或合并；也会通知 PR 对话评论、代码行评论和评审。没有正文的普通评审不会转发；批准和要求修改即使没有正文也会转发。普通 Issue 的评论不会转发。

群聊收到一条由小图标签和纯文字组成的消息。标签显示事件、`repo#编号` 和触发事件的用户；群里绑定了同名仓库时会显示 `owner/repo#编号`。评论正文（最多 300 个字符）和 GitHub 链接保留为文字。新建 PR 时显示标题和 `源分支 → 目标分支`；合并时只显示 `合并到 目标分支`。宿主机缺少 Noto Sans CJK 或文泉驿微米黑时，标签会回退为纯文字。

Webhook 使用 HMAC-SHA256 校验，并按 GitHub delivery ID 和目标群记录成功投递状态，GitHub 重放同一 delivery 时不会重复发送已成功的群消息。若某个目标发送失败，接口返回错误状态，已成功的其他目标会保留去重记录。
