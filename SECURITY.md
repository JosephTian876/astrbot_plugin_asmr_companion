# Security Policy / 安全策略

## 支持的版本

当前仅对 `main` 分支及最新发布版本提供安全修复。

## 如何报告安全漏洞

如果你发现涉及 API 密钥脱敏绕过、WebUI 媒体签名鉴权、`ffmpeg_path` / `.sofa` 路径校验或权限边界的安全漏洞，请**不要**在公开 Issue 或 Pull Request 中直接披露细节。

请通过 GitHub Private Security Advisory 私密上报：

- https://github.com/JosephTian876/astrbot_plugin_asmr_companion/security/advisories/new

上报时请尽量包含复现步骤、影响范围与受影响版本号；切勿附带真实生产密钥。

## 公开反馈脱敏提醒

在普通公开 Issue / PR 中提交日志、截图或配置片段前，请务必移除或脱敏所有 API Key（如 TTS / T2A / Freesound 密钥）、访问令牌、Cookie、私网 IP、本机用户路径与私人对话内容。
