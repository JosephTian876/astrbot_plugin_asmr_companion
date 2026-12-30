感谢贡献！本仓库采用 [MIT License](https://github.com/JosephTian876/astrbot_plugin_asmr_companion/blob/main/LICENSE)，提交 PR 即表示同意按该协议共享你的改动。常用命令与仓库约定可参考 [AGENTS.md](https://github.com/JosephTian876/astrbot_plugin_asmr_companion/blob/main/AGENTS.md)。

## 改动说明

<!-- 简述解决了什么问题或新增了什么功能，如有相关 Issue 可写 Fixes #123。 -->

## 验证情况

- [ ] `git diff --check` 与 `python tools/check_tracked_privacy.py`
- [ ] `python -m pytest -q`
- [ ] `node --test tests/test_webui_asmr_companion.cjs`（如涉及页面或 Web API）
- [ ] `python tools/build_release.py`（发版包 `< 16 MiB` 且 AST 合规，不适用可留空）

## 隐私与兼容（可选）

- 是否涉及 `_conf_schema.json` / `catalog-ssot.js` / SQLite / CEP 兼容变化：
- 确认未包含真实密钥、Token、本机路径或本地运行产物；如引入第三方素材已同步 `THIRD_PARTY_NOTICES.md`。
