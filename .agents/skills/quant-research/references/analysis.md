---
name: quant-research
description: Use when 用户或 Agent 需要对标准结果包运行量化分析、深度归因或稳健性复核，无论结果包由谁产生或存放在哪里。
---

# 标准量化分析流程

本 Skill（技能）是标准量化分析的唯一公开入口。它只读取显式提供的标准结果包，交付绩效、风险、深度归因证据和稳健性报告；实现位于本 Skill 的 `scripts\\quant_analysis`（量化分析）目录。

## 独立计算

下方同一入口支持 `metric --package 路径 --metric 指标`（单项计算）和 `compare --package 路径 --other 路径 --table 表名`（对照一张表）。用 `--help` 查看选择。超额收益和 `benchmark_coverage`（基准覆盖）需要独立基准。超额收益默认要求日期完整一致。显式指定 `--intersection`（按共同日期分段）时，从首个共同收盘日开始，双方分别累计至每个共同收盘日。首日只作起点，返回区间数量及未作为端点的策略日期。分年度时须单独指定起止日期。分期可选起止日或按年，单基金贡献限定完整期间。用 `--out` 另存新文件。只返回证据，不选优、不改变审核状态。

## 完整分析的输入与停止条件

- 要求一个或多个完整的标准结果包、一个分析计划和一个独立基准清单。结果包可使用绝对路径或相对路径；生产者、父目录和文件名不参与分析身份或计算。
- 结果包必须自带策略、场景、冻结参数、共同事实和内容摘要。结果包参数必须与分析计划中的对应场景完全一致。
- 结果包、分析计划、基准或摘要缺失、漂移、重复或无法验证时停止并报告具体原因；不猜测 `latest`（最新）对象，也不扫描目录补选结果包。
- `evidence_insufficient`（证据不足）是分析结论，不是启动上游补数的理由。

## 固定调用

从仓库根目录仅使用项目 `.venv`（虚拟环境）执行本 Skill 的 `run`（运行）命令。`--repository`（仓库目录）只确定本地交付目录，不参与分析身份；分析计划与其声明的基线配置作为同一计划包传入：

```powershell
& .\.venv\Scripts\python.exe .agents\skills\quant-research\scripts\analyze_quant_robustness.py run `
  --repository . `
  --package <标准结果包目录> `
  --analysis-plan <分析计划.json> `
  --benchmark-manifest <基准集目录\manifest.json>
```

多个场景重复提供 `--package`（结果包）参数，每个场景一个结果包。

读取输出的 `analysis_id`（分析标识）后，用本 Skill 的 `report`（报告）命令生成交付：

```powershell
& .\.venv\Scripts\python.exe .agents\skills\quant-research\scripts\analyze_quant_robustness.py report `
  --repository . `
  --workspace .local\standard-strategy-analysis\<analysis_id>
```

返回 `deterministic-analysis.json`（确定性分析）、`standard-strategy-analysis-report.md`（标准分析报告）和 `recommendation.json`（建议），并分别说明通过、失败与证据不足数量。

## 只读边界

不得启动、提交、同步或修改任何研究、回测、模拟交易或结果包；不得联网、认证、读取凭证或调用本地回测（本地量化研究）来代替本流程。正式回测和模拟交易仍只在 JoinQuant（聚宽）云端运行，是否进入该阶段必须由用户另行确认。

## 模拟交易的收盘范围

先用本地研究入口核验和读表，查看 coverage（日期范围和各表缺件）。收盘收益完整时，累计收益、回撤可以独立计算，以返回的实际起止和区间数为准。未证实期初且首日非零时，首日只作计算基点。明确指定日期时用年-月-日，不跨出可用期间。

仓位指标只检查所选期间的余额，逐表比较只检查所选表。完整分析需要全期余额和持仓。缺件提示列出表和日期。可选完整子区间或等待新快照，禁止填零、延用前值或把早间观察当作收盘。平台风险数未证实同期间时仅保留在来源。旧包仍按原身份查阅，没有新版覆盖说明时须从原件重新交付才能分析。历史压力区间只覆盖部分日期时标为证据不足。
