# AGENTS.md

面向协作者与编码助手的精简开发说明（`astrbot_plugin_asmr_companion`）。

## 常用验证命令

```bash
git diff --check
python tools/check_tracked_privacy.py --selftest
python tools/check_tracked_privacy.py
python -m pytest -q
node --test tests/test_webui_asmr_companion.cjs
python tools/build_release.py --output /tmp/astrbot_plugin_asmr_companion.zip
```

## 测试建议

- 优先复用现有测试；修 Bug 补 1 个精准回归用例，新功能补 1–3 个核心行为测试。
- 涉及鉴权/签名、密钥脱敏、路径校验、FFmpeg/SQLite 并发或 SSOT 契约时按具体风险补齐测试；请勿为凑数写纯 mock 测试或削弱既有断言。

## 仓库约定

- 只改本次任务相关文件，避免无关格式化或顺手大改；不要提交 `*_SUMMARY.md`、`REPORT.md`、`data/`、`dist/`、`*.db` 等临时产物。
- 严禁提交真实 API Key、Token、私网 IP、聊天日志或本机绝对路径。
- 遵循 AstrBot 商店静态约束：插件代码零 `logging`、零 `print()`、零 `__del__`、不在 `async def` 内做阻塞 I/O；`asmr_companion/core/` 不依赖 `astrbot`；发版 ZIP 保持 `< 16 MiB` 并维护 MIT / `THIRD_PARTY_NOTICES.md` 署名。
