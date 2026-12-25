# 01 迁移前对照

两个客户端各按技能指向执行 --help（查看帮助），原始回执保存在本次工作区 .local/finish 下。共同参数见各命令帮助，正式操作未调用。

|原入口|现有动作及限制|
|---|---|
|run-local-quant-research → scripts/research/local_quant_research/cli.py|run、promote、study、expand、history、verify、read、deliver。按场景或明确来源读写本地。|
|scripts.research.market_data.cli|audit、coverage。校验行情目录和场景。|
|joinquant-archive-sync → jq_sync.py|auth、sync-backtest、sync-active-simulations、list-targets、verify、query、export-csv、paid-log、offline、backtest、self-test。仅用离线帮助和对象核验。|
|analyze-quant-robustness → analyze_quant_robustness.py|run、report、metric、compare。原脚本 analyze-quant-robustness/2，公式 standard-strategy-analysis/1。|
|joinquant-docs-sync → jq_docs_sync.py|preview、sync、verify、self-test。仅查看帮助。|

本地 study show --id gold115 --archive 指向旧验证包 studies 副本，完整。记录摘要 48F20759EA295022094E619837402490D8627F4262D989D9C8ED753936EEFD05 。三份包运行号为 2137ab118f364ea49ec896712c421b83、29d172eb6f42c11a66c27914d9f7628db7d2b195fc34302af13a5a5363e7856f、18fd571b30799cd2330a5912991fd59e758ef94fd3d319c7d6e8cbbcfe27ca52。聚宽 verify --object joinquant/strategies/strategy-001/backtests/115 通过，普通日志 1000 行止于 2022-03-11，期间覆盖未知。项目内策略导入、环境脚本和外部任务核查见设计。

布局测试删除归档检查原本误通过。补必要集合和唯一性后，合法增加通过，漏项、重复及顺序破坏均拒绝。原布局测试 11 项通过。

[旧入口逐级帮助和参数](commands-before.md) 固定于 429ba31。行情以模块方式调用。两端均使用相同脚本。研究登记以 study 的操作名选择问题、关联、批注、审核、查找、保存和读回，输出记录、归档位置或失败原因。聚宽 backtest 的 prepare、rehearse 分别生成本地材料和演练回执。preflight、create、inspect、upload、submit、status、collect 涉及线上，依次核对环境、对象、源码、受理、状态和采集回执，未实跑。paid-log 不属于免费路径。所有线上动作只读取帮助。

损坏副本的 records.json 改为空数组，study show 返回 changed study archive、output_exists=false，未生成替代记录，副本仍为空。切回原件重读 gold115，与首次输出逐字节相同。
