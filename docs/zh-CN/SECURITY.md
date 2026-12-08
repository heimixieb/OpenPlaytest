# 安全政策

[English](../../SECURITY.md) | **简体中文**

## 受支持的版本

安全修复会应用到 `main` 分支的最新版本和最新的发行标签。

## 安全模型与防护措施

OpenPlaytest 的设计用途严格限定为**开发者自有游戏的质量保障、CI 回归流水线，以及已获授权的本地或沙箱环境**：

- **RPC 仅使用环回接口**：所有 L2 引擎适配器（`godot4`、`unity`、`unreal5`）都只绑定 `127.0.0.1`，禁止绑定 `0.0.0.0`。每次运行都要求提供共享密钥（`OPENPLAYTEST_ADAPTER_TOKEN`）。
- **在发行构建中排除适配器**：适配器受调试或非发行构建标志（`#if !UE_BUILD_SHIPPING`、`DEVELOPMENT_BUILD`、`OS.is_debug_build()`）约束，并且必须通过环境变量 `OPENPLAYTEST_ADAPTER_ENABLED=1` 显式启用。
- **发行防护（`openplaytest guardrail`）**：内置静态扫描器可在分发前拦截意外包含测试适配器、调试端口或测试框架令牌的 release/shipping 制品。
- **禁止绕过反作弊机制或未经授权的自动化**：严禁使用 OpenPlaytest 对正式运营的第三方网络游戏执行自动化操作或抓取数据，也不得违反其服务条款。

### 插件动态导入与代码执行信任边界

OpenPlaytest 会动态导入 `runner.plugin`、`adapter.plugin` 和 `capture.plugin` 指定的 Python 模块，并执行模块代码。`openplaytest validate --load-plugins` 同样会触发这些导入并执行模块代码。模块代码拥有当前 Python 进程的全部权限。

仅加载来自可信来源的插件。对于不可信拉取请求中的配置，使用默认的 `openplaytest validate` 进行静态校验，切勿加上 `--load-plugins`。

## 报告安全漏洞

如果你发现安全漏洞，例如适配器模板意外暴露到网络、运行器存在命令注入，或发行防护可被绕过，请按以下步骤报告：

1. **请勿**在公开的 GitHub Issue 中披露漏洞利用细节。
2. 通过 [GitHub Security Advisories](https://github.com/heimixieb/OpenPlaytest/security/advisories/new) 私下报告。
3. 请注明受影响的文件、复现步骤和潜在影响。

我们力争在 72 小时内确认收到报告，并在核实后尽快发布修复。
