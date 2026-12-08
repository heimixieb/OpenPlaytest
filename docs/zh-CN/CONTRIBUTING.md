# 为 OpenPlaytest 做贡献

[English](../../CONTRIBUTING.md) | **简体中文**

感谢你有意为 **OpenPlaytest** 做贡献！欢迎提交缺陷报告、引擎适配器、哨兵改进、文档修正和拉取请求。

## 搭建开发环境

OpenPlaytest 的核心基于 **Python 3.10+，无需第三方依赖**。通过 `dev` 可选依赖组安装开发工具（`pytest`、`ruff`）：

```bash
git clone https://github.com/heimixieb/OpenPlaytest.git
cd OpenPlaytest
python -m pip install -e ".[dev]"
```

## 提交 PR 前的检查清单

推送前，请在本地运行以下检查：

```bash
# 1. Lint & style (Ruff)
ruff check src tests examples deploy

# 2. Full test suite (pytest & stdlib unittest)
python -m pytest -v
python -m unittest discover -s tests -v

# 3. End-to-end synthetic demo & multi-client stress smoke
openplaytest demo --out runs/local-demo
openplaytest stress --demo --clients 2 --out runs/local-stress

# 4. Release guardrail check
openplaytest guardrail src/openplaytest/adapters/godot4   # expected exit 1 (adapter detected)
```

如果修改了任何交互式 HTML 仪表板（`core/report.py`、`core/stress_report.py`、`core/diff_report.py`），请在真实浏览器中分别检查 **Dark** 和 **Light** 主题下生成的 HTML，并在 PR 中附上截图。

## 架构与核心原则

1. **核心无强制第三方依赖**：缺少可选集成（`pillow`、`mss`、`mcp`、`httpx`、`imageio`）时，核心功能应能正常运行。
2. **引擎适配器必须确保发行安全**：每个 L2 适配器模板（`godot4`、`unity`、`unreal5`）都必须仅绑定 `127.0.0.1`，要求使用共享令牌，从 release/shipping 构建中排除，并在 `src/openplaytest/guardrail.py` 中提供对应的检测规则。
3. **保持协议一致**：新的引擎适配器应实现[协议规范](PROTOCOL.md)中记录的全部 8 个 `openplaytest-rpc/1.0` 方法。
4. **预期用途**：贡献内容须聚焦于自动化游戏质量保障、CI 回归测试，以及开发者自有或已获授权的沙箱环境。

## 拉取请求流程

- 每个 PR 应聚焦于明确的改动范围，并为新增行为提供单元测试或集成测试。
- 如果功能或修复对用户可见，请更新 [`CHANGELOG.md`](../../CHANGELOG.md) 中的 `## [Unreleased]` 小节。
- 提交改动时，请使用仓库的 PR 模板。
