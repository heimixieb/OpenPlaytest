# 安全政策

[English](../../SECURITY.md) | **简体中文**

## 受支持的版本

安全修复会应用到 `main` 分支的最新版本和最新的发行标签。

## 安全模型与防护措施

OpenPlaytest 的设计用途严格限定为**开发者自有游戏的质量保障、CI 回归流水线，以及已获授权的本地或沙箱环境**：

- **RPC 仅使用环回接口**：所有 L2 引擎适配器（`godot4`、`unity`、`unreal5`）都只绑定 `127.0.0.1`，禁止绑定 `0.0.0.0`。每次运行都要求提供非空的共享令牌（`OPENPLAYTEST_ADAPTER_TOKEN`）。
- **构建和启用条件**：Godot 4 需要 Debug 构建、`OPENPLAYTEST_ADAPTER_ENABLED=1` 和非空的 `OPENPLAYTEST_ADAPTER_TOKEN`。Unity 需要 Editor 或 Development 构建、`OPENPLAYTEST_ADAPTER_ENABLED=1` 和非空的 `OPENPLAYTEST_ADAPTER_TOKEN`。Unreal Engine 5 需要非 Shipping 构建、`OPENPLAYTEST_ADAPTER_ENABLED=1` 或 `-OpenPlaytestAdapter` 二选一（含 Play In Editor），以及非空的 `OPENPLAYTEST_ADAPTER_TOKEN`。手动启动时由操作者在游戏或编辑器的启动环境中设置变量，由 OpenPlaytest 启动游戏时通过 `[runner.env]` 传入。OpenPlaytest 使用同一个令牌。正式打包时应排除测试适配器。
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
