# 04 逐组接通完整稳健性检查

状态 `ready-for-agent`

前置票据 01、02、03

依据[黄金单基金规格](../spec.md)。复用 research/parameters.py、quant_analysis/analysis_plan.py、unified_analysis.py、robustness.py 和 reporting.py。补研究计划样例、必要的参数校验与诊断证据，按规格证据4至6沿用既有计算。每组独立基线，每次执行一个场景。沿用标准分析和本地研究端到端测试。
- [ ] 用离线样例经本地研究 `run --config` 产生独立结果，标准分析 `run`、`report` 验六组均有分期、滚动、抽样、历史冲击、尾部和集中度。对照固定种子及门槛等号，缺样本与不适用分开。
- [ ] 验三项压力及适用参数一次一项，延迟实际改变成交。拒绝参数错配、漏包、串组、基准漂移。核对跳空止损、诊断不否决、硬条件缺证据不放行。
