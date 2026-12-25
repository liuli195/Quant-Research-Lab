---
name: quant-research
description: Use when 用户或 Agent 需要基于仓库项目配置与共享行情快照执行或复核一次本地量化研究场景。
---

# 本地量化研究流程

只编排一次通用本地研究调用。共享脚本负责校验配置、行情身份、单场景结果和摘要；Skill（技能）不解释策略字段，不复制项目逻辑，不读取复数分析计划。输出固定为唯一 archive-ready（可归档）结果包，不由配置声明，无需二次重算或改写。

## 按需调用

复用下方命令行入口。用 `--help` 查看参数。以下动作均不会自动运行回测。

- `expand`（参数预览）用 `--baseline` 和可重复的 `--axis`，数值列表或起点、终点、步长用冒号分开。仅 `--product` 展开全组合。指定 `--select` 与 `--out` 才保存一个场景。将路径填入单次配置的 `scenario_config`。
- `history`（历史查询）用 `--config` 核对项目历史，可用 `--package` 限定结果。仅精确匹配可复用。主动重跑在新配置指定独立 `execution_id`。
- `verify`（核验）、`read`（分页取表）、`deliver`（交付）使用 `--source`，模拟原件还要给 `--snapshot`。交付聚宽原件要有对应 `--config`。只写新位置。
- `study`（研究记录）用 `question` 登记问题，`link` 引用结果，`show` 或 `find` 双向查询，`note` 和 `review` 追加结论和审核，修订用 `--revises` 指向旧记录。不得写凭证。
- `study archive --id 研究编号 --include 另一编号 --archive 新路径`（保存可搬移的研究）。父目录须已存在。可省略或重复指定其他研究。相同结果只存一份，模拟回执不能作为正式证据。搬移后在查询、反查、笔记和审核命令上加 `--archive 档案路径`。追加修订保留原件。缺外部行情仍可查证，行情存在也需另验运行环境。
- 独立回测交付时另传 `--execution 执行凭据文件`。先核实原研究和策略，再校验回执、源码变化与实际参数。交付后显式关联。旧回测没有这些凭据时继续使用原有严格核验。
- 行情入口 `.\.venv\Scripts\python.exe .agents/skills/quant-research/scripts/research/market_data/cli.py coverage --root 行情目录 --config 运行配置`（核对开收盘价）。默认仅覆盖快照可见日期，另传 `--calendar 日期列表文件` 核对整个交易日缺失。

## 执行前提

- 从仓库根目录运行项目 `.venv`（虚拟环境），不回退系统 Python（编程语言），不静默安装依赖。
- 配置必须声明共享 `snapshot_id`（快照标识）、一个场景和仓库内路径。
- 配置或快照缺失时停止，不猜测路径、不改用旧快照、不缩减资产范围。

## 固定流程

1. 校验行情快照：只读取配置声明的 `snapshot_id`，验证共享行情中心的 `market-data.parquet`、来源、范围、字段、价格口径和内容摘要；查询只使用内存 DuckDB（嵌入式分析数据库），不创建持久数据库。
2. 校验单场景配置：拒绝候选数组、场景数组、分析计划和流程内循环，只接受一个项目场景。
3. 运行共享场景：由通用 CLI（命令行接口）生成私有子进程协议；共享运行时在同一全新进程内分别完成一次冷启动和一次预热执行。
4. 校验单场景结果：重新读取唯一结果目录，核对状态、运行身份、输入摘要、性能证据、临时产物清理和输出摘要。
5. 固化运行证据：通过后原子写入不可变清单；相同输入和相同输出复用既有运行，摘要冲突则失败。
6. 可选晋升：公开 `promote` 只把完整结果包逐字节复制到 `joinquant/strategies/<strategy_id>/research/archives/<analysis_id>/`；它不重算结果，也不写入聚宽正式 `backtests/` 或 `simulations/`。
7. 返回调用者：完整运行固定输出 `next_action=return_to_caller`。复数场景由主 agent（代理）多次调用本 Skill，不在 Skill 内聚合、分析、报告或推荐。结果包内报告只复述可复核的机械执行事实，不承担策略分析、推荐或人工批准。

统一公开命令：

```powershell
.\.venv\Scripts\python.exe .agents\skills\quant-research\scripts\research\local_quant_research\cli.py run --config <path>

.\.venv\Scripts\python.exe .agents\skills\quant-research\scripts\research\local_quant_research\cli.py promote `
  --strategy-id <strategy_id> `
  --run-id <run_id> `
  --analysis-id <analysis_id>
```

## 结果判断

- `complete`（完整）：配置、快照、项目进程、单场景性能门禁、固定结果包和证据摘要全部通过，然后返回调用者。
- `evidence_insufficient`（证据不足）：执行前缺少身份、快照、范围或声明输入，包括缺失单场景配置。
- `failed`（失败）：既有证据被篡改或摘要不一致，或执行、输出、180 秒门槛、确定性、清理、原子固化任一环节失败。

只接受这三种最终状态。缺失证据与既有证据损坏必须严格区分。

## 模拟交易交付

沿用 deliver（交付）、verify（核验）、read（读表）。指定归档当前快照和匹配的来源配置。查看 coverage（覆盖说明）中的来源截止、研究起止、排除日和缺件。最后一天收益未到 15 时，只保留在原件。每日使用最后收盘收益、余额和最后一组持仓，保留区间内盘中订单与事件。核验成功才发布，失败可用相同目标重试。新快照另选目标，旧包没有覆盖承诺。

## 边界

- 本地结果只属于探索性研究，不代表正式回测、稳健性通过或实盘准入。正式回测和模拟交易只在 JoinQuant（聚宽）云端运行。
- 不读取、打印或保存账号、密码、Cookie（浏览器凭证）或 Token（访问令牌）。需要认证或远端数据时，调用仓库已有的专用能力。
- 不在 Skill（技能）目录沉淀行情、策略代码或运行结果；共用能力保留在仓库脚本，项目能力保留在项目目录。
- 策略分析、Vibe-Trading（AI 研究助理）、完整报告、推荐和人工确认属于独立流程，不在本 Skill 内调用。

## 黄金单基金离线研究

仅在明确授权研究时，使用下列新场景。保留旧配置和旧结果。每个场景单独使用现有 `run --config`（运行配置）、`verify --source`（验包）、`read --source --table`（按表查证）命令。不要在分析命令里触发交易。

1. 从已核查本地批次通过现有 `create_snapshot`（创建快照）选择单一 518880.XSHG，未复权，含停牌行和完整日行情。先用行情 `coverage`（覆盖核查）及独立交易日列表核验。原项目快照不可沿用。使用现有项目运行配置结构，显式替换快照编号、选择条件和场景文件。实验行情从2013-07-29至2025-12-31，禁止混入后续日期。出现未核实的拆分或分红时停止。
2. 场景基础字段如下。另填 `calendar`（含预热的完整交易日数组）和 `next_session`（末日后的首个交易日，只给日期）。日期为年月日短横线格式。只在真实研究中使用约定的100万元。
```json
{
  "project_id": "strategy-001", "scenario_id": "baseline",
  "gold_group": "G02", "phase": "experiment", "frequency": "day",
  "start_date": "2014-01-01", "end_date": "2025-12-31", "initial_cash": 1000000,
  "commission": 0.0001, "minimum_fee": 5, "one_way_slippage": 0.0005,
  "execution": {"additional_delay_days": 0},
  "universe": [{"security": "518880.XSHG", "asset_group": "gold"}]
}
```
3. G00持有、G01原规则、G02单均线、G03多均线用001原入口，带原基线的 `parameters`（参数），沿用第115次源码声明，删除纳指拆分字段。G01按基金代码提取原参数，排名在单只时没有区分作用，历史不足的窗口写入事件。G04突破、G05均线入场用003原入口，项目编号改为 `strategy-003`，不带原组合设置，增加 `"turtle":{"entry_days":55,"exit_days":20,"stop_n":2.0,"add_n":0.5}`（突破日数、退出日数、止损及加仓倍数）。其余相同。
4. 单独授权期外验证后，锁定原始基线结果包。新快照保留相同历史并延至核实的完整收盘日，更新日历与下一交易日。填 `prior_sha256`（原包清单中的 package_sha256，即内容摘要）和 `validation_start`（验证起日，2026-01-01）。`phase`（阶段）设为 `carry`（连续重放）时保留原起日，设为 `independent`（独立起步）时将起日改为验证起日。独立组只继承行情，除持有组外首日收盘才开始确认交易。每种方式单独验包，勿直接将连续重放全期收益当作期外表现。
