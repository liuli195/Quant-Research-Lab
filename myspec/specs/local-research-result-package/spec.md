# local-research-result-package Specification

## Purpose

TBD - created by archiving change refactor-local-research-three-layer-architecture. Update Purpose after archive.

## Requirements

### Requirement: 共享结果包必须定义后端中立的核心事实

`local-research-package/2` MUST 是 `standard-strategy-analysis-data` 定义的标准结果包契约版本，不得定义第二套分析交接契约。共享 writer MUST 按该契约生成结果、资金、持仓和订单四张核心事实表，并允许策略通过版本化扩展增加归因等证据。核心 writer 不得导入具体策略动作码，策略扩展不得改变核心表的字段含义。

#### Scenario: 海龟策略生成结果包

- **WHEN** 海龟执行完成并提供策略轨迹
- **THEN** 共享 writer 从 ExecutionLedger 生成符合标准结果包契约的四张核心表，并把海龟归因作为独立扩展写入清单

#### Scenario: 最小策略不提供归因

- **WHEN** 第二个测试策略只提供核心执行账本而没有策略扩展
- **THEN** 共享 writer 仍生成合法完整的标准结果包，并明确声明没有对应扩展
### Requirement: 策略扩展必须使用有边界的 Arrow 契约
每个 `ResultExtension.table` MUST 只包含扁平 `string`、`bool`、`int64` 或 `float64` 列。浮点缺失值 MUST 使用 Arrow null，不得使用 NaN。dictionary、list、struct、map、union、run-end encoded 及其他类型 MUST 在冷/热比较前以 `result_contract_failed` 拒绝；共享层不得实现递归 Arrow 类型解释器或任意类型逻辑哈希。

#### Scenario: 比较合法扩展
- **WHEN** 冷启动和预热产生相同的扁平扩展表
- **THEN** 共享层先调用 `Table.validate(full=True)`、比较精确 Schema，再用 `Table.equals(check_metadata=True)` 判断相等

#### Scenario: 拒绝越界扩展
- **WHEN** 扩展包含 NaN、嵌套、字典编码或其他未允许类型
- **THEN** 系统在冷/热确定性比较和 Parquet 写入前返回 `failed` 与 `result_contract_failed`
### Requirement: 账本视图和事实数据只能物化一次
ExecutionLedger MUST 对 orders、assets、cash 和 value 使用只读惰性缓存；共享 writer MUST 直接消费这些视图并只执行一次公共事实转换、一次 Parquet 固化和一次回读。内部 writer MUST 复用这次回读事实完成 Schema、唯一键、跨表勾稽、报告和最终清单；公开 validator MUST 只从磁盘读取并供复用、晋升和外部查询。运行路径不得通过 JSON、字典或 Arrow 往返重新构造账本，不得在多层重复复制完整矩阵，也不得通过 `preloaded_*` 参数或 provisional/final 两套完整包维护第二条校验路径。

#### Scenario: 多个消费者读取净值
- **WHEN** 性能摘要、结果 writer 和策略归因都需要组合净值
- **THEN** 它们复用同一个缓存视图，不分别调用 vectorbt 生成或复制完整净值数组

#### Scenario: 策略不需要某类轨迹
- **WHEN** Strategy Module 未声明某个策略审计字段
- **THEN** 执行底层不为该字段分配行数乘证券数的稠密矩阵
### Requirement: 结果包必须可验证并原子发布
系统 MUST 为每个数据集记录路径、状态、行数、时间范围、Schema 版本和 SHA256，并在暂存目录完成写入、回读、跨表校验和核心事实摘要后原子发布。核心事实确定性使用 NumPy 数组摘要；扩展确定性使用精确 Schema 与 `Table.equals(check_metadata=True)`；文件完整性使用最终 Parquet 字节的 SHA256。任何校验或发布失败 MUST 清理暂存目录且不得留下可被识别为完整的结果。

#### Scenario: 成功固化结果包
- **WHEN** 四张核心表和全部声明扩展通过 Schema、摘要和跨表勾稽
- **THEN** 系统原子发布数据文件和清单，并把运行标记为 `complete`

#### Scenario: 回读事实不一致
- **WHEN** Parquet 回读后的核心事实摘要、扩展表或文件摘要与内存事实和最终清单不同
- **THEN** 系统返回 `failed`，删除暂存结果且不覆盖既有完整运行
### Requirement: 结果包必须记录诚实的日常性能证据
结果包内 `performance.json` MUST 记录从 writer 启动到最终 evidence/report/manifest 写入前的 `prefinalization_seconds` 及各阶段耗时，不得宣称包含尚未发生的自身写入或父进程发布。日常 cold/warm 检查 MUST 使用 writer 返回时的完整耗时，覆盖策略执行、核心事实、策略扩展、Parquet 写入、回读校验、摘要和最终元数据写入。系统不得为发布性能比较恢复 provisional/final 双包、第二次元数据写入或旁路清单；发布级性能差异只在外部验证报告中列示并由用户人工确认。

#### Scenario: 抽取共享 writer
- **WHEN** 原策略 writer 迁移到共享结果包
- **THEN** 包内预最终化和日常 writer 返回耗时使用明确边界，并能区分执行、事实转换、扩展和文件阶段
### Requirement: 共享分析必须只读取标准结果包

本地研究、聚宽归档或其他生产流程 MUST 先生成同一标准结果包契约；analysis_data MUST 只通过该契约读取共同事实。标准结果包 MUST 在包内保留来源身份、数据集状态和公式版本，但分析读取路径不得按本地、聚宽、执行引擎或遗留来源清单分支，也不得静默补全来源差异。

#### Scenario: 比较本地研究和聚宽回测

- **WHEN** 分析流程同时打开由本地研究和聚宽正式回测生成的有效标准结果包
- **THEN** 它通过同一标准结果包读取路径查询共同事实，同时保留每个包声明的来源身份和数据集状态

#### Scenario: 使用 vectorbt 统计交叉校验

- **WHEN** 分析流程调用 vectorbt returns 或 stats 复核收益指标
- **THEN** 结果被标记为交叉校验，不静默替换现有 Alpha、Information Ratio、CVaR 或其他公式版本
### Requirement: 交付结果保留原始证据与实际执行条件

本地结果、聚宽回测和指定时点的模拟结果 MUST（必须）经校验后交付。交付时保留原始身份与参数依据，不修改来源。独立云端执行按提交回执、实际源码和隔离标识核对，已确认执行不能因下载地址变化重复计数。

#### Scenario: 隔离后的回测源码与原策略不同

- **WHEN** 调用方提供本次执行凭据和原始归档
- **THEN** 按已声明参数、通知和日志设置重建预期源码。无法解释的交易代码改动、目标或回执不匹配均拒绝。缺少新版凭据的旧结果保留原核验规则。

#### Scenario: 项目回测未开启逐行性能分析

- **WHEN** 申请交付绑定了实际历史场次的项目回测，唯一例外是来源未提供逐行性能明细
- **THEN** 重新核验原归档、执行源码及完整归因记录。只有确认未开启逐行性能分析且归档校验通过时，才按该例外交付，并随包保留可核对的运行参数和原始证据。开启后漏采、来源不明或资料损坏不得按此例外放行。
