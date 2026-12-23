## Summary

<!-- 用最小视图说明改动：背景 / 改动点 / 影响范围 -->

Closes #

## Evidence

- **Before:** <!-- 修复前现象 / 失败输出 -->
- **After:** <!-- 修复后输出 -->

自动验证：
- [ ] `uv run --project server pytest` 全绿（离线测试输出已附）

契约与数据检查（如适用）：
- [ ] 若改动报告结构，`agents/prompts.py` 与 `agents/runner.py` 已同步更新，且报告不出现源码路径与行号
- [ ] 若改动 schema 或涉及清理，已确认具备 `data/` 备份步骤
- [ ] 未引入前端框架 / Node 构建 / mock 框架
- [ ] 相关 `docs/` 已同步，无 `.env` / 密钥入库

## Merge Danger

**Door:** <two-way | one-way>

**Blast Radius:** <影响范围简述>

## Code Review（PR 前必审）

- [ ] Standards 轴（对照 [CODING_STANDARDS.md](../CODING_STANDARDS.md)）
- [ ] Spec 轴（对照关联 Issue）
- 若因客观原因跳过，注明未审查项及原因：
