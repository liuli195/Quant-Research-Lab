# 历史36项任务逐项核对

[返回审查首页](spec.md) · [旧需求](https://github.com/liuli195/Quant-Research-Lab/blob/3354220b550e31305ae5c6cb94ed3c1e6e25c1ed/openspec/changes/build-turtle-etf-joinquant-backtest-workflow/proposal.md) · [旧设计](https://github.com/liuli195/Quant-Research-Lab/blob/3354220b550e31305ae5c6cb94ed3c1e6e25c1ed/openspec/changes/build-turtle-etf-joinquant-backtest-workflow/design.md) · [原任务逐行查看](https://github.com/liuli195/Quant-Research-Lab/blob/3354220b550e31305ae5c6cb94ed3c1e6e25c1ed/openspec/changes/build-turtle-etf-joinquant-backtest-workflow/tasks.md)

> 本表保留最初对照时的 36 项及原始分类。按本轮审查稿，2.2～2.4 和 3.8 由助手按需指定候选，工具只展开、核验及对比显式清单。2.5 保留单次云端提交安全和恢复。2.6、6.1、6.3 沿用明确目标归档及按需核对。2.1、2.7、7.1～7.3 覆盖独立动作和离线网页演练。1.4 的真实平台验证交给 08。不再要求开发固定阶段的计划管理程序。详见[任务 07](issues/07-orchestration.md)。

旧任务文件对象为 `e7eee8a508199d0b46e35e64c654bc643a285993`。原36项全部未勾选，随[历史提交](https://github.com/liuli195/Quant-Research-Lab/commit/d4e84f78bede1130c959722fc9438282a2473b0f)移出。下表按初次盘点时满足旧要求所需的主要动作归类。每个编号可直达原文，证据字母见文末。

- **复用 5 项**。原工具或数据能承担核心动作，只需按指定条件调用或校验。
- **改造 18 项**。有可用基础，还需补接口、配置、条件或验收。
- **新建 13 项**。需要新增能力或取得此前不存在的独立正式实验记录。其中 4.3、4.4、5.1～5.5 共七项为延期的正式执行，不能算七个新工具。
- 归类不表示旧实验已执行。仅指向票12的任务均延期，涉及上线的票08须另批。原编号与新票号是两套编号。

## 1 身份与正式口径（4项）

| 原编号 | 原验收目标 | 结论 | 已有证据及边界 | 本次安排 | 承接 |
|---|---|---|---|---|---|
| [1.1](https://github.com/liuli195/Quant-Research-Lab/blob/3354220b550e31305ae5c6cb94ed3c1e6e25c1ed/openspec/changes/build-turtle-etf-joinquant-backtest-workflow/tasks.md#L3) | 锁定海龟本地编号、云端名称和详情页 | 改造 | A、H 已有策略登记，海龟默认代码仍是占位 | 先绑定多因子与 115；海龟正式身份待单独复核 | [票02](issues/02-sources.md)、[票12](issues/12-turtle.md) |
| [1.2](https://github.com/liuli195/Quant-Research-Lab/blob/3354220b550e31305ae5c6cb94ed3c1e6e25c1ed/openspec/changes/build-turtle-etf-joinquant-backtest-workflow/tasks.md#L4) | 冻结区间、截止日、滚动末季 | 改造 | B、K 有回测日期和行情版本，缺统一截点 | 明确首尾交易日、预热期及各独立窗口最后可用季度 | [票01](issues/01-contract.md)、[票09](issues/09-experiments.md) |
| [1.3](https://github.com/liuli195/Quant-Research-Lab/blob/3354220b550e31305ae5c6cb94ed3c1e6e25c1ed/openspec/changes/build-turtle-etf-joinquant-backtest-workflow/tasks.md#L5) | 审计两个人民币总回报基准 | 复用 | C 已有指数、汇率、来源和覆盖校验 | 沿用已通过的基准集，逐段核对分红、汇率和日期覆盖 | [票03](issues/03-analysis.md) |
| [1.4](https://github.com/liuli195/Quant-Research-Lab/blob/3354220b550e31305ae5c6cb94ed3c1e6e25c1ed/openspec/changes/build-turtle-etf-joinquant-backtest-workflow/tasks.md#L6) | 确定提交与恢复入口及人工确认 | 改造 | A 仅覆盖认证、选取、归档，已有线上操作经验 | 明确许可对象、费用上限、失败停点与未知提交回查 | [票07](issues/07-orchestration.md)、[票08](issues/08-cloud.md) |

## 2 通用回测组织（7项）

| 原编号 | 原验收目标 | 结论 | 已有证据及边界 | 本次安排 | 承接 |
|---|---|---|---|---|---|
| [2.1](https://github.com/liuli195/Quant-Research-Lab/blob/3354220b550e31305ae5c6cb94ed3c1e6e25c1ed/openspec/changes/build-turtle-etf-joinquant-backtest-workflow/tasks.md#L10) | 创建独立通用聚宽回测入口和布局测试 | 新建 | A 是归档入口，G 是本地研究，未找到持久的正式回测入口 | 先验布局与策略解耦，再建唯一入口，复用当前发布规则 | [票07](issues/07-orchestration.md) |
| [2.2](https://github.com/liuli195/Quant-Research-Lab/blob/3354220b550e31305ae5c6cb94ed3c1e6e25c1ed/openspec/changes/build-turtle-etf-joinquant-backtest-workflow/tasks.md#L11) | 校验场景清单和非法目标 | 改造 | A 已拒绝模糊目标，E、F 能校验场景与计划 | 补提交所需字段、空目标、敏感字段与多场景顺序检查 | [票01](issues/01-contract.md)、[票07](issues/07-orchestration.md) |
| [2.3](https://github.com/liuli195/Quant-Research-Lab/blob/3354220b550e31305ae5c6cb94ed3c1e6e25c1ed/openspec/changes/build-turtle-etf-joinquant-backtest-workflow/tasks.md#L12) | 稳定场景指纹、同名冲突和重用 | 改造 | E、G 已有身份摘要和结果冲突保护 | 分开经济条件与执行版本，重跑分配新运行号 | [票01](issues/01-contract.md)、[票07](issues/07-orchestration.md) |
| [2.4](https://github.com/liuli195/Quant-Research-Lab/blob/3354220b550e31305ae5c6cb94ed3c1e6e25c1ed/openspec/changes/build-turtle-etf-joinquant-backtest-workflow/tasks.md#L13) | 按阶段及清单生成确定计划 | 新建 | G 只运行单场景，F 只验证分析计划 | 固定依赖和顺序，先复用合格历史结果，明确未执行项 | [票07](issues/07-orchestration.md) |
| [2.5](https://github.com/liuli195/Quant-Research-Lab/blob/3354220b550e31305ae5c6cb94ed3c1e6e25c1ed/openspec/changes/build-turtle-etf-joinquant-backtest-workflow/tasks.md#L14) | 追加式记录与中断恢复 | 新建 | A 有同步进度，不能证明云端提交是否被接受 | 记录提交前意图、远端编号及恢复结果，状态不明禁止自动重提 | [票07](issues/07-orchestration.md) |
| [2.6](https://github.com/liuli195/Quant-Research-Lab/blob/3354220b550e31305ae5c6cb94ed3c1e6e25c1ed/openspec/changes/build-turtle-etf-joinquant-backtest-workflow/tasks.md#L15) | 通过公开入口交接归档并验证覆盖 | 改造 | A 可同步和验证具体对象，F 检查场景齐全 | 连接提交记录与明确目标，区分部分、失败、合格 | [票07](issues/07-orchestration.md)、[票08](issues/08-cloud.md) |
| [2.7](https://github.com/liuli195/Quant-Research-Lab/blob/3354220b550e31305ae5c6cb94ed3c1e6e25c1ed/openspec/changes/build-turtle-etf-joinquant-backtest-workflow/tasks.md#L16) | 发布通用回测说明与命令参考 | 新建 | A、G 有各自文档，均未定义正式提交入口 | 记录操作、停止及恢复语义，策略规则留在项目配置 | [票07](issues/07-orchestration.md) |

## 3 场景清单（8项）

| 原编号 | 原验收目标 | 结论 | 已有证据及边界 | 本次安排 | 承接 |
|---|---|---|---|---|---|
| [3.1](https://github.com/liuli195/Quant-Research-Lab/blob/3354220b550e31305ae5c6cb94ed3c1e6e25c1ed/openspec/changes/build-turtle-etf-joinquant-backtest-workflow/tasks.md#L20) | 建立调度、费用及次日执行的功能样本 | 改造 | B 有真实信号和成交，H 有本地策略示例 | 先做 115 历史复现，再用独立云端功能样本验证新入口 | [票05](issues/05-strategy.md)、[票06](issues/06-parity.md)、[票08](issues/08-cloud.md) |
| [3.2](https://github.com/liuli195/Quant-Research-Lab/blob/3354220b550e31305ae5c6cb94ed3c1e6e25c1ed/openspec/changes/build-turtle-etf-joinquant-backtest-workflow/tasks.md#L21) | 三策略同区间、同费用、150万元基线 | 改造 | B 是10万元，H 为海龟本地计划，不能拼成共同基线 | 保留原150万元比较方案待三策略就绪，禁止覆盖115条件 | [票12](issues/12-turtle.md) |
| [3.3](https://github.com/liuli195/Quant-Research-Lab/blob/3354220b550e31305ae5c6cb94ed3c1e6e25c1ed/openspec/changes/build-turtle-etf-joinquant-backtest-workflow/tasks.md#L22) | 配置沪深300和纳斯达克100人民币总回报 | 复用 | C 的两条基准和 F 的独立输入已具备 | 引用现有版本，按日期与研究对象对齐，不拼接旧收益 | [票03](issues/03-analysis.md) |
| [3.4](https://github.com/liuli195/Quant-Research-Lab/blob/3354220b550e31305ae5c6cb94ed3c1e6e25c1ed/openspec/changes/build-turtle-etf-joinquant-backtest-workflow/tasks.md#L23) | 生成海龟六个单参数变体 | 改造 | H 有基线和覆盖方式，移动止损研究并非原六组 | 保留入场40/60日、止损1.5/2.5倍波幅、协方差半衰期120/30日，延期 | [票12](issues/12-turtle.md) |
| [3.5](https://github.com/liuli195/Quant-Research-Lab/blob/3354220b550e31305ae5c6cb94ed3c1e6e25c1ed/openspec/changes/build-turtle-etf-joinquant-backtest-workflow/tasks.md#L24) | 三个固定时期和季度移动三年窗口 | 改造 | F 已能对既有收益切窗，窗口内独立账户另需执行 | 区分切片分析和从头建仓，冻结每个窗口的账户与预热期 | [票09](issues/09-experiments.md)、[票12](issues/12-turtle.md) |
| [3.6](https://github.com/liuli195/Quant-Research-Lab/blob/3354220b550e31305ae5c6cb94ed3c1e6e25c1ed/openspec/changes/build-turtle-etf-joinquant-backtest-workflow/tasks.md#L25) | 删除11只单基金和6个资产组的17种方案 | 改造 | H 有资产组，F 可分析结果，无法靠删持仓行重演 | 海龟延期，逐一重跑并验证仅删除指定资产或组 | [票12](issues/12-turtle.md) |
| [3.7](https://github.com/liuli195/Quant-Research-Lab/blob/3354220b550e31305ae5c6cb94ed3c1e6e25c1ed/openspec/changes/build-turtle-etf-joinquant-backtest-workflow/tasks.md#L26) | 生成五组费用、滑点与延迟场景 | 改造 | G、H 有费用及延迟处理与测试 | 冻结五组差异，延迟执行只用原信号，执行成交用当时可见信息 | [票09](issues/09-experiments.md)、[票12](issues/12-turtle.md) |
| [3.8](https://github.com/liuli195/Quant-Research-Lab/blob/3354220b550e31305ae5c6cb94ed3c1e6e25c1ed/openspec/changes/build-turtle-etf-joinquant-backtest-workflow/tasks.md#L27) | 冻结完整场景集合与顺序 | 改造 | F 校验计划和结果集合，G 校验单次运行 | 提交前展开清单，检查摘要、重复、顺序、敏感信息 | [票07](issues/07-orchestration.md) |

## 4 功能与基线（5项）

| 原编号 | 原验收目标 | 结论 | 已有证据及边界 | 本次安排 | 承接 |
|---|---|---|---|---|---|
| [4.1](https://github.com/liuli195/Quant-Research-Lab/blob/3354220b550e31305ae5c6cb94ed3c1e6e25c1ed/openspec/changes/build-turtle-etf-joinquant-backtest-workflow/tasks.md#L31) | 在聚宽真实验证新入口功能场景 | 新建 | B 能做历史比对，旧测试未走拟建入口 | 须另批独立小样本，核对源码、时点、成交和费用，失败停止 | [票08](issues/08-cloud.md) |
| [4.2](https://github.com/liuli195/Quant-Research-Lab/blob/3354220b550e31305ae5c6cb94ed3c1e6e25c1ed/openspec/changes/build-turtle-etf-joinquant-backtest-workflow/tasks.md#L32) | 归档功能场景并回填正式运行身份 | 改造 | A 已有明确目标和完整性验证 | 调用原入口并把实际编号、状态、摘要回填新运行记录 | [票08](issues/08-cloud.md) |
| [4.3](https://github.com/liuli195/Quant-Research-Lab/blob/3354220b550e31305ae5c6cb94ed3c1e6e25c1ed/openspec/changes/build-turtle-etf-joinquant-backtest-workflow/tasks.md#L33) | 运行150万元海龟正式基线 | 新建 | H 仅有本地实现和占位云端代码 | 延期，先通过海龟自身研究门槛、部署复核与授权 | [票12](issues/12-turtle.md) |
| [4.4](https://github.com/liuli195/Quant-Research-Lab/blob/3354220b550e31305ae5c6cb94ed3c1e6e25c1ed/openspec/changes/build-turtle-etf-joinquant-backtest-workflow/tasks.md#L34) | 同条件重跑多因子及动态调仓 | 新建 | A、B 有历史结果，未证明符合三策略同条件 | 延期，独立提交并保留原策略规则、同资金和同区间证据 | [票12](issues/12-turtle.md) |
| [4.5](https://github.com/liuli195/Quant-Research-Lab/blob/3354220b550e31305ae5c6cb94ed3c1e6e25c1ed/openspec/changes/build-turtle-etf-joinquant-backtest-workflow/tasks.md#L35) | 取得并归档两条总回报序列 | 复用 | C 已保存基准与汇率证据，现有区间覆盖115 | 核对源摘要、分红和汇率，超出覆盖区间再单独补充 | [票03](issues/03-analysis.md) |

## 5 改变交易路径的场景（5项）

| 原编号 | 原验收目标 | 结论 | 已有证据及边界 | 本次安排 | 承接 |
|---|---|---|---|---|---|
| [5.1](https://github.com/liuli195/Quant-Research-Lab/blob/3354220b550e31305ae5c6cb94ed3c1e6e25c1ed/openspec/changes/build-turtle-etf-joinquant-backtest-workflow/tasks.md#L39) | 正式运行六组海龟参数邻域 | 新建 | H 的本地实验不能替代正式六组 | 延期，每组单变量核对并记录独立详情链接 | [票12](issues/12-turtle.md) |
| [5.2](https://github.com/liuli195/Quant-Research-Lab/blob/3354220b550e31305ae5c6cb94ed3c1e6e25c1ed/openspec/changes/build-turtle-etf-joinquant-backtest-workflow/tasks.md#L40) | 正式运行三个固定历史时期 | 新建 | F 的历史切片不能证明独立建仓 | 延期，分开账户，核对实际首尾交易日 | [票12](issues/12-turtle.md) |
| [5.3](https://github.com/liuli195/Quant-Research-Lab/blob/3354220b550e31305ae5c6cb94ed3c1e6e25c1ed/openspec/changes/build-turtle-etf-joinquant-backtest-workflow/tasks.md#L41) | 按批运行并恢复全部滚动窗口 | 新建 | F 可分析窗口，缺各窗口云端执行证据 | 延期，每个季度窗口必须有明确结果或失败状态 | [票12](issues/12-turtle.md) |
| [5.4](https://github.com/liuli195/Quant-Research-Lab/blob/3354220b550e31305ae5c6cb94ed3c1e6e25c1ed/openspec/changes/build-turtle-etf-joinquant-backtest-workflow/tasks.md#L42) | 正式运行17组资产删除实验 | 新建 | H 提供分组，未找到17组正式记录 | 延期，逐组核对资产集合与独立回测编号 | [票12](issues/12-turtle.md) |
| [5.5](https://github.com/liuli195/Quant-Research-Lab/blob/3354220b550e31305ae5c6cb94ed3c1e6e25c1ed/openspec/changes/build-turtle-etf-joinquant-backtest-workflow/tasks.md#L43) | 正式运行五组成本及延迟实验 | 新建 | G 有本地支持，缺聚宽对应场景结果 | 延期，核对实际费用和原信号时点，平台不支持则标明 | [票12](issues/12-turtle.md) |

## 6 归档覆盖（3项）

| 原编号 | 原验收目标 | 结论 | 已有证据及边界 | 本次安排 | 承接 |
|---|---|---|---|---|---|
| [6.1](https://github.com/liuli195/Quant-Research-Lab/blob/3354220b550e31305ae5c6cb94ed3c1e6e25c1ed/openspec/changes/build-turtle-etf-joinquant-backtest-workflow/tasks.md#L47) | 按明确目标同步各类场景 | 复用 | A 已支持指定页内编号或详情链接 | 每项调用现有同步，不猜最新，不新建抓取器；批量续跑交给07 | [票07](issues/07-orchestration.md) |
| [6.2](https://github.com/liuli195/Quant-Research-Lab/blob/3354220b550e31305ae5c6cb94ed3c1e6e25c1ed/openspec/changes/build-turtle-etf-joinquant-backtest-workflow/tasks.md#L48) | 对每个归档执行完整性检查 | 复用 | A 已支持完整、部分和失败检查，B 是通过样本 | 沿用原判定，另查实验所需证据，部分结果不得冒充完整结果 | [票02](issues/02-sources.md)、[票08](issues/08-cloud.md) |
| [6.3](https://github.com/liuli195/Quant-Research-Lab/blob/3354220b550e31305ae5c6cb94ed3c1e6e25c1ed/openspec/changes/build-turtle-etf-joinquant-backtest-workflow/tasks.md#L49) | 完成场景到归档的对应和覆盖报告 | 改造 | F 有结果集合检查，A 有单对象状态 | 把预期、完成、失败、缺失、额外和冲突逐一列明 | [票07](issues/07-orchestration.md)、[票10](issues/10-archive.md) |

## 7 发布验证（4项）

| 原编号 | 原验收目标 | 结论 | 已有证据及边界 | 本次安排 | 承接 |
|---|---|---|---|---|---|
| [7.1](https://github.com/liuli195/Quant-Research-Lab/blob/3354220b550e31305ae5c6cb94ed3c1e6e25c1ed/openspec/changes/build-turtle-etf-joinquant-backtest-workflow/tasks.md#L53) | 检查技能目录、相对链接和发布文件 | 改造 | I 已有现用布局测试，旧脚本要求已过时 | 沿用现行布局验收，新增入口纳入检查，不恢复旧初始化工具 | [票07](issues/07-orchestration.md) |
| [7.2](https://github.com/liuli195/Quant-Research-Lab/blob/3354220b550e31305ae5c6cb94ed3c1e6e25c1ed/openspec/changes/build-turtle-etf-joinquant-backtest-workflow/tasks.md#L54) | 覆盖清单、顺序、去重、恢复等单元测试 | 改造 | I 有归档和本地基础测试，缺正式提交状态测试 | 扩充边界和故障用例，纳入完整检查并核对实际收集数 | [票07](issues/07-orchestration.md)、[票11](issues/11-reuse.md) |
| [7.3](https://github.com/liuli195/Quant-Research-Lab/blob/3354220b550e31305ae5c6cb94ed3c1e6e25c1ed/openspec/changes/build-turtle-etf-joinquant-backtest-workflow/tasks.md#L55) | 从发布入口进行离线全链路自检 | 新建 | I 有分段测试，未覆盖新入口 | 固定输入演练预检、未知回执、恢复、复用与覆盖失败 | [票07](issues/07-orchestration.md) |
| [7.4](https://github.com/liuli195/Quant-Research-Lab/blob/3354220b550e31305ae5c6cb94ed3c1e6e25c1ed/openspec/changes/build-turtle-etf-joinquant-backtest-workflow/tasks.md#L56) | 真实业务流程、仓库完整验证和规格校验 | 改造 | I 有现行验证，未跑拟建正式主流程 | 按现行规格流程验收，分别列真实线上、离线及未验证项 | [票08](issues/08-cloud.md)、[票11](issues/11-reuse.md) |

## 证据索引

| 标号 | 依据 | 配套校验或对照 |
|---|---|---|
| A | [聚宽归档、明确目标、结果校验](../../../.agents/skills/joinquant-archive-sync/SKILL.md) | [查看对照](../../../tests/joinquant_sync/test_archive.py) |
| B | [第115次聚宽正式回测](../../../joinquant/strategies/strategy-001/backtests/115/manifest.json) | [查看对照](../../../joinquant/strategies/strategy-001/backtests/115/code.py) |
| C | [总回报基准、汇率及覆盖](../../../scripts/research/market_data/benchmark_sets.py) | [查看对照](../../../tests/local_quant_research/test_benchmark_set_contract.py) |
| D | [三来源读取与模拟快照](../../../scripts/research/analysis_data/manifest.py) | [查看对照](../../../tests/local_quant_research/test_analysis_data_views.py) |
| E | [结果包校验与存储](../../../scripts/research/result_package.py) | [查看对照](../../../tests/local_quant_research/test_result_package.py) |
| F | [标准分析和计划覆盖](../../../.agents/skills/analyze-quant-robustness/scripts/quant_analysis/analysis_plan.py) | [查看对照](../../../tests/quant_analysis/test_standard_analysis_e2e.py) |
| G | [本地单场景、恢复与归档边界](../../../.agents/skills/run-local-quant-research/SKILL.md) | [查看对照](../../../scripts/research/local_quant_research/archive.py) |
| H | [海龟项目与云端占位代码](../../../joinquant/strategies/strategy-003/research/project-run.json) | [查看对照](../../../joinquant/strategies/strategy-003/default_code.py) |
| I | [技能布局和仓库验证](../../../tests/test_skill_layout.py) | [查看对照](../../../.build-and-verify/config.json) |
| K | [行情快照与经济收益](../../../scripts/research/market_data/query.py) | [查看对照](../../../scripts/research/market_data/economic_returns.py) |

D 说明即使通用读取已支持三来源，也不能据此将 6.3 判为完成。现有四表和跨端验证差异详见[数据标准](data-standard.md)与[验收样本](parity.md)。旧入口和过时校验要求以[后续规格修正](../2026-07-20-align-local-research-specs/proposal.md)为准。
