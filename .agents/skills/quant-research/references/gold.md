# 黄金单基金离线研究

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
