# 架构决策记录（ADR）

每个重要的技术决定都写一篇 ADR：当时的背景、考虑过哪些选项、最后选了什么、要承担什么后果。以后回头看"当初为什么这么做"，翻这里就行。

| 编号 | 决策 | 状态 |
|---|---|---|
| [0001](0001-repository-structure.md) | 仓库结构：一个平台 + 一个引擎 | ✅ 已采纳（2026-11-03） |
| [0002](0002-agent-framework.md) | Agent 框架：PydanticAI 2 + 自研轻量编排 | ✅ 已采纳（2026-11-03） |
| [0003](0003-control-room-ui.md) | 控制台技术栈：Next.js + shadcn/ui，先用 Streamlit 过渡 | ✅ 已采纳（2026-11-03） |
| [0004](0004-mt5-deployment.md) | MT5 部署：Windows VPS 跑 Gateway，开发和 CI 用 Wine | ✅ 已采纳（2026-11-03） |
| [0005](0005-config-validation.md) | 配置：保留 7 个 YAML，加类型校验和环境变量覆盖 | ✅ 已采纳（2026-11-03） |
| [0006](0006-defer-domain-models.md) | 领域模型推迟到阶段 2，和 Broker 接口一起设计 | ✅ 已采纳（2026-11-03） |
| [0007](0007-gateway-and-testing-without-windows.md) | MT5 Gateway 用 REST + 长轮询；没有 Windows 时用模拟交易服务器验证 | ✅ 已采纳（2026-11-03） |
| [0008](0008-risk-kernel-rules.md) | 风控内核的几条硬规则（止损必填、低于最小手数不做、按 min(余额, 净值) 定手数……） | ✅ 已采纳（2026-11-03） |
| [0009](0009-phase1-dashboard-stack.md) | TECHI Phase 1 dashboard: React + Vite SPA served by FastAPI (amends 0003) | ✅ Accepted (2026-11-14) |
| [0010](0010-execution-authorization-boundary.md) | One execution authorization boundary, locked in code for Phase 1 | ✅ Accepted (2026-11-14) |
| [0011](0011-operator-confirmed-ai-analysis.md) | Operator-confirmed AI analysis with one call per agent | ✅ Accepted (2026-11-14) |
| [0012](0012-demo-only-read-only-gateway-link.md) | DEMO-only, read-only gateway link over a private network | ✅ Accepted (2026-11-14) |
| [0013](0013-freshness-simulation-integrity-provenance.md) | Explicit market-data freshness, simulation integrity and run provenance | 📝 Proposed (2026-11-14) |
| [0014](0014-cloud-first-deployment.md) | Cloud-first deployment on one Linode VM with Docker Compose | ✅ Accepted (2026-11-14; architecture only, not implementation) |
| [0015](0015-local-security-foundation.md) | Phase 3.2a local security foundation: operator auth + TOTP, credential store (file KEK), safe CLI execution | 📝 Proposed (2026-11-15) |
| [0016](0016-mt5-wine-demo-gateway.md) | MetaTrader 5 under Wine for DEMO accounts, containerized in the single on-premises Ubuntu VM (Revision 2; after a passed PoC) | 📝 Proposed (2026-11-16) |
| [0017](0017-on-premises-deployment.md) | On-premises deployment on one Ubuntu VM on a Microsoft Hyper-V host, office LAN only (Revision 2; supersedes 0014 as the site on acceptance) | 📝 Proposed (2026-11-16) |
| [0018](0018-ui-managed-credentials.md) | UI-managed credentials for AI providers and MT5 DEMO accounts | ✅ Accepted (2026-11-17, as recorded in the ADR file; index row added in A2a.1 Stage 5) |
| [0019](0019-market-only-strategy-research.md) | Market-only Strategy Research: an in-sample research snapshot as a separate source; live analyses are not research when the hold-out covers them | ✅ Accepted (2026-11-25) |
| [0020](0020-single-mt5-strategy-router.md) | Single-MT5 Strategy Router: an append-only assignment record with qualification and broker-compatibility validation; only `disabled` while the execution locks hold | ✅ Accepted (2026-11-25; record only, no other mode) |
| [0021](0021-automated-demo-execution.md) | Automated execution of approved ensemble signals on the MT5 DEMO account (renumbered from draft 0019) | 📝 Proposed (2026-11-18) |
| [0022](0022-multi-terminal-execution.md) | Multi-terminal, multi-account execution architecture: one gateway per terminal, explicit routing, fail closed, global locks first (D-1..D-8) | 📝 Proposed (2026-12-02) |
| [0023](0023-two-terminals-two-engines.md) | Two MT5 terminals, one per engine: Intraday PAPER reads `primary`, Scalping Experimental PAPER reads `ea-scalping`; no failover, no third terminal | ✅ Accepted (2026-12-19, OD-47; development only) |

## 怎么写一篇新的 ADR

复制下面的模板，编号顺延，文件名用英文短语：

```markdown
# ADR-000N：标题

- 状态：提议中 / 已采纳 / 已废弃（被 ADR-000M 取代）
- 日期：YYYY-MM-DD

## 背景
为什么现在要做这个决定，约束条件是什么。

## 选项
1. ……
2. ……

## 决定
选了哪个，一两句话说清楚理由。

## 后果
好处、代价、以后要注意什么。
```

拍板的方式很简单：把"状态"改成"已采纳"，写上日期，在 PR 里说一句就行。
