# 新旧命令对照

以下新路径相对本技能。项目根下默认使用 .venv/Scripts/python.exe。旧动作及参数不变，查看 --help 获取完整用法。

|旧入口|新入口|
|---|---|
|scripts/research/local_quant_research/cli.py|scripts/research/local_quant_research/cli.py（包内）|
|python -m scripts.research.market_data.cli|scripts/research/market_data/cli.py|
|joinquant-archive-sync/scripts/jq_sync.py|scripts/jq_sync.py|
|analyze-quant-robustness/scripts/analyze_quant_robustness.py|scripts/analyze_quant_robustness.py|
|joinquant-docs-sync/scripts/jq_docs_sync.py|文档包路径不变|

离线日志升级材料生成脚本 scripts/prepare_jq_audit.py 也迁入研究包同名相对路径。

两端分别通过 .agents/skills/quant-research 和 .claude/skills/quant-research 使用同一份实现。原 run-local-quant-research 的说明归入本地研究。依赖见各包 requirements.txt。不保留旧脚本。

- 行情保留 audit、coverage。
- 本地保留 run、promote、study（question、link、show、find、note、review、archive）、expand、history、verify、read、deliver。
- 聚宽保留 auth、sync-backtest、sync-active-simulations、list-targets、verify、query、export-csv、paid-log、offline、backtest、self-test。
- offline 的 prepare、preflight、upload、submit、status、recover、download、verify、coverage 只使用本地样本，模拟页面动作需要断网临时浏览器。纯数据动作不启动浏览器或读取凭证。
- backtest 保留 prepare、rehearse、preflight、create、inspect、upload、submit、status、collect。真实操作须另批。
- 分析保留 run、report、metric、compare。文档包保留 preview、sync、verify、self-test。
