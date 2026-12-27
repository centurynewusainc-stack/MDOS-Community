# Contributing · 参与贡献

[English overview](README.md) · [中文项目说明](README.zh-CN.md) · [Issues](https://github.com/centurynewusainc-stack/MDOS-Community/issues)

## Pick a small task

1. **Reproduce a retrieval edge case.** Write two fictional notes with different deadlines. Add an assertion about which passage should be cited, and show the expected behavior when that document is no longer accessible.
2. **Improve an empty state.** Choose a screen with a disabled model or missing permission. Explain the cause, offer a safe next action and cover the message with a component test.
3. **Document a clean installation.** Record your platform and versions. Verify the two health endpoints, create a test workspace and describe where the setup instructions could be clearer.

Before a substantial change, open an issue describing the user problem, expected result and a small example. Use synthetic data. Follow the [security guide](SECURITY.md) for sensitive reports.

## Test and submit

- Use a focused branch. Keep server behavior in [backend/app](backend/app) and web code in [mainos/src](mainos/src). Follow the [setup instructions](README.md).
- Run `.venv/bin/python run_tests.py` in `backend/`. Run `npm run check`, `npm test` and `npm run build:dev` in `mainos/`. State what remains untested.
- Changes to data access need tests for another workspace, revoked permissions and missing evidence. Schema changes need an Alembic migration and a rollback plan tested on a disposable database.
- In your pull request, describe who benefits, what changed, the checks run and any limitations. Disclose AI assistance, review the resulting code and document the origin and license of any reused material.

## 选一个小任务

1. **复现检索边界。** 写两份截止日期不同的虚构通知，明确应该引用哪段原文，并验证原文失去访问权限后的表现。
2. **改善空状态。** 选择一个模型未启用或权限不足的页面，解释原因，提供安全的下一步，并为提示增加组件测试。
3. **验证从零安装。** 记录操作系统和软件版本，检查两个健康接口，创建测试工作区，指出安装说明里容易卡住的步骤。

较大的改动建议先发 Issue，说清使用场景、预期结果和最小示例。请使用虚构资料。敏感问题请遵循 [安全说明](SECURITY.md)。

## 测试并提交

- 每个分支只解决一个问题。服务端代码在 [backend/app](backend/app)，网页代码在 [mainos/src](mainos/src)。环境准备见 [中文项目说明](README.zh-CN.md)。
- 在 `backend/` 运行 `.venv/bin/python run_tests.py`。在 `mainos/` 运行 `npm run check`、`npm test` 和 `npm run build:dev`，注明尚未验证的部分。
- 涉及数据读取时，覆盖跨工作区、权限收回和证据缺失场景。改动数据库结构时，提供 Alembic 迁移，在一次性数据库验证迁移和回退方案。
- 在 PR 里写明谁会受益、改动、测试与限制。请说明 AI 辅助的范围，自行检查生成内容，并标注复用材料的来源和许可。
