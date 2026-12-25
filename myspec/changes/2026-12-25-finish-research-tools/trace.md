# 旧规划对照与研究边界

[本次八票](spec.md) · [原 36 项及逐行来源](../2026-12-24-unify-quant-research/legacy-map.md) · [后续 17 票](../2026-12-24-unify-quant-research/spec.md)

## 三阶段

1. 本次只交付工具和离线验收。保留原有快照和归档，使用副本验证。
2. 正式研究准备。按明确清单从保留的验证包找回历史关联，核对当前模拟归档与旧引用，旧记录照原编号保存。区分模拟版本、行情版本和基准版本。核实 19 只基金快照、两条基准各自截止日，按原条件重跑第 115 次本地对照，再核实当前模拟代码适用范围，走通一次完整最小研究。不能把旧版本可比结论自动延伸至当前策略。
3. 承接原第 09 票，多因子轮动正式研究。助手和用户商定假设、样本内外区间及参数，固定对照后执行。正式云端动作单独授权。

## 七组共 36 项

编号左侧为旧规划，右侧两位数为本次票号，带井号为远端问题。研究去向不表示已经执行。

|原编号|现状与去向|
|---|---|
|1.1|海龟身份与详情页待核实 → [#59](https://github.com/liuli195/Quant-Research-Lab/issues/59)|
|1.2|历史区间和末季待冻结 → [#59](https://github.com/liuli195/Quant-Research-Lab/issues/59)、[#60](https://github.com/liuli195/Quant-Research-Lab/issues/60)|
|1.3|已有双基准，日期和来源核对 → 03、04|
|1.4|提交与恢复沿用原实现 → 02、06、08|
|2.1|通用回测动作已有，补发现与独立运行 → 02、08|
|2.2|沿用场景与目标校验 → 06|
|2.3|身份和冲突已有，防迁移误复用 → 01、02|
|2.4|按用户决定取消固定计划器，复用参数展开和助手清单 → 06|
|2.5|保留执行记录和受理未知保护 → 06|
|2.6|沿用交付和对象检查，补集合核对 → 06|
|2.7|补齐命令说明与停止条件 → 08|
|3.1|多因子有历史样本，海龟调度待验 → [#59](https://github.com/liuli195/Quant-Research-Lab/issues/59)|
|3.2|三策略共同起点待建 → [#60](https://github.com/liuli195/Quant-Research-Lab/issues/60)|
|3.3|两组人民币总回报已有，补对齐 → 03|
|3.4|六组海龟参数 → [#59](https://github.com/liuli195/Quant-Research-Lab/issues/59)|
|3.5|三时期与季度滚动三年 → [#59](https://github.com/liuli195/Quant-Research-Lab/issues/59)|
|3.6|11 只基金和 6 组资产删除 → [#59](https://github.com/liuli195/Quant-Research-Lab/issues/59)|
|3.7|五组费用滑点延迟 → [#59](https://github.com/liuli195/Quant-Research-Lab/issues/59)|
|3.8|通用清单检查 → 06，真实清单冻结 → [#59](https://github.com/liuli195/Quant-Research-Lab/issues/59)|
|4.1|原入口已有多因子线上功能证据，新包仅离线 → 08，海龟另验 → [#59](https://github.com/liuli195/Quant-Research-Lab/issues/59)|
|4.2|原归档和回填沿用 → 06，海龟正式交付 → [#59](https://github.com/liuli195/Quant-Research-Lab/issues/59)|
|4.3|海龟 150 万元正式基线 → [#59](https://github.com/liuli195/Quant-Research-Lab/issues/59)|
|4.4|另两策略同条件复跑 → [#60](https://github.com/liuli195/Quant-Research-Lab/issues/60)|
|4.5|已有两条序列，导入保护 → 04，共同区间 → [#60](https://github.com/liuli195/Quant-Research-Lab/issues/60)|
|5.1|六组参数正式运行 → [#59](https://github.com/liuli195/Quant-Research-Lab/issues/59)|
|5.2|三个固定时期正式运行 → [#59](https://github.com/liuli195/Quant-Research-Lab/issues/59)|
|5.3|滚动窗口运行与恢复 → [#59](https://github.com/liuli195/Quant-Research-Lab/issues/59)|
|5.4|17 组删除实验 → [#59](https://github.com/liuli195/Quant-Research-Lab/issues/59)|
|5.5|五组成本延迟实验 → [#59](https://github.com/liuli195/Quant-Research-Lab/issues/59)|
|6.1|单目标已有，研究对应 → 06，远端批量另见 [#8](https://github.com/liuli195/Quant-Research-Lab/issues/8)|
|6.2|沿用对象完整性检查 → 06，分数据集补取另见 [#9](https://github.com/liuli195/Quant-Research-Lab/issues/9)|
|6.3|明确场景覆盖 → 06，远端全集仍需 [#7](https://github.com/liuli195/Quant-Research-Lab/issues/7)|
|7.1|技能、链接、分发 → 01、02、08|
|7.2|清单顺序、冲突与恢复 → 01、06、07|
|7.3|从两个入口离线验收 → 08|
|7.4|完整验证和规格预览 → 08，线上新包验收须另批|

## 后续 17 票逐项复核

|原票|可复用部分与剩余范围|
|---|---|
|01|场景、身份与来源约定沿用，新包防误复用见 02。|
|02|聚宽及本地结果读取沿用，跨包复核见 05。|
|03|共同指标沿用，保留原值和差异见 05。|
|04|行情和拆分处理沿用，选版、导入见 03、04。|
|05|多因子历史实现沿用，新快照验证留第二阶段。|
|06|历史逐项对照逻辑沿用，补公开入口见 05。|
|07|参数展开、研究登记、归档交付沿用，见 06、07。|
|08|旧聚宽入口已有功能实测，压缩包修正后复核沿用已有材料，迁移后仅离线验收。|
|09|未做正式研究，第三阶段。|
|10|已有长期档案，补齐分析附件和独立恢复见 07。|
|11|动态调仓短回放和海龟配置沿用，见 08。自主计算信号留 [#58](https://github.com/liuli195/Quant-Research-Lab/issues/58)。|
|12|海龟实验及三策略比较延期，见 [#59](https://github.com/liuli195/Quant-Research-Lab/issues/59)、[#60](https://github.com/liuli195/Quant-Research-Lab/issues/60)。|
|13|复用云端关联与验真，补集合核对见 06。|
|14|复用日志覆盖披露，接入对照见 05。|
|15|复用行情覆盖，补选版与导入见 03、04。|
|16|沿用集成样本，按新发布入口复验见 08。|
|17|上一轮已合并，新变更另做全量验证及门禁二。|

## 问题核查

- [#43](https://github.com/liuli195/Quant-Research-Lab/issues/43) 已关闭。682cae7 去掉固定总数，合并申请 57 完整验证通过。内存试验新增合法检查通过，缺工作区检查、重复编号、关键顺序变化均被拒。单删 verify.sync-unit 仍通过，作为本次第 01 票的补强。
- [#7](https://github.com/liuli195/Quant-Research-Lab/issues/7) 单对象和模拟覆盖不能证明远端回测全集齐全。[#8](https://github.com/liuli195/Quant-Research-Lab/issues/8) 单次同步缺多目标独立恢复。[#9](https://github.com/liuli195/Quant-Research-Lab/issues/9) 本地文件复用不等于免抓取，模拟盘中重叠修复不覆盖这项。
- [#33](https://github.com/liuli195/Quant-Research-Lab/issues/33) 已有多次执行及结果归档，尚需计划、报告随档和迁移复核。第 07 票验收通过后再判断关闭。
