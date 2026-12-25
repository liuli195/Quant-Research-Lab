
## 02 独立取包

原路径迁移前直接运行新位置报文件不存在。按迁移表从两端分别复制研究和文档技能到独立位置，指定项目根，各跑文档离线自检、两组参数展开、行情覆盖、115 原条件本地执行、累计收益、旧档 gold115 重读、离线页面准备和预检及上传。两端各十条成功回执保存在 .local/finish/t02/events.jsonl。两次输入相同的历史身份一致，修改隔离副本的运行源码后编号均改变，未使用旧目录。原归档核对、分析和布局等 253 项复测通过。环境清单依赖版本不变，主环境核对记录未刷新。正式迁移合入后需在主仓用原初始化程序重新核对，旧主仓清单与新工作区不一致时不重新连接。

02 审查修正。纯离线命令不启浏览器，实测禁止加载浏览器库仍可核对 115。独立页面演练显式使用无凭证的断网临时浏览器，区别于纯数据操作。文档包声明浏览器依赖。按实际运行源码集合定位工具文件，其余输入从项目读取。在其他工作目录显式指定项目后行情覆盖通过。禁用第三方库时明确提示缺 pyarrow。工作区准备脚本发现新旧 requirements.txt 不同按预期停止，既有连接未更改，恢复正常环境后核验可用。213 项回归通过，含结果包同编号不同摘要拒绝、工作区自检及浏览器演练。两端隔离副本复测见 t02r。更正历史验证链接并补齐动作表。

## 03 按明确版本选行情

行情入口原先不识别 catalog 和 bind。catalog --root .local/market-data 实测列出 11、17、19 只三个版本。按两只新增基金同时筛选只余 19 只版本，512890 和 511090 首行分别为 2019-01-18、2023-06-13。两条基准 0140e5 集分别止于 12 月 24 日、18 日。bind --config 指向第 115 次原场景，指定 22e7e6b 完整编号另存，1289 个已观察日期无缺口，history 成功读取新配置，未启动新研究。未传独立日历时不担保整日缺失。原始配置未动。旧多因子样本的 metric benchmark_coverage 确认纳指缺 58 日，excess --intersection（明确取交集）列出排除日期，扣除首个锚点后剩 1230 个区间，2021-01-05 至 2026-04-30。选择、越界、冲突、市场存储和拆分检查合计 16 项通过。

03 复核。用项目环境调用包内 scripts/research/market_data/cli.py bind --root .local/market-data --config joinquant/strategies/strategy-001/research/project-run.json --snapshot 22e7e6b288d89ea3664b03bf9467361214be19c2b499ea71168ac7ed010a0d0a --out .local/finish/bound2.json，再从本地入口 history --config .local/finish/bound2.json 读回。一次返回逐标的价格缺口和基准 0140e5b5438314621f23eaefe7b727488c540905a379839158ab37983fa0a3c2 及旧版的缺日表。原配置的隔离副本把结束日延到 2027-01-01，列出 159819、513100、518880 并拒绝。拆分比从 5 改 4 报 split mismatch 513100.XSHG 2022-01-14。两次均未写目标，恢复后同一输出位置绑定成功，历史查询完成。补测旧转新、无匹配和非法策略输入。

## 04 导出请求、回送和基准重建

行情命令原不识别 prepare。现用 prepare --security 多次传入 19 只基金、--end 2026-12-25 --out .local/finish/input，产生唯一文件名前缀和程序摘要。用 22e7e6b 对应的存储表还原两张表和模拟回执，仅用于隔离演练，未上云。receive --source .local/finish/input --root .local/finish/received 两次返回 8546b537cf8ad4de50515d63ed0a4b8f3d936bb8285ac84399a51997c9182af5，40138 行、55 个事件。benchmarks 指向原 0140e5 基准目录从来源重算，编号保持一致。bind 重读 1289 日无缺价。复用原 18 项导出和存储验证，新增一项多轮真实入口检查，缺状态、清理未确认、重复分红、撤销无日期、摘要损坏均拒绝，同材料可恢复重导。导入前先在临时目录核对；完整批次与快照分别不可变发布，中断可重用已完整批次。行情和基准分别提交，禁止自动选取最新版。

04 复审。原导出程序对处理状态和撤销日期同时缺失的事件误判为有效，现已拒绝。重跑 tests/local_quant_research/test_joinquant_export.py 七项通过。test_offline_receipt_rejects_damage_and_publishes_once 在完整批次写入后用同名文件阻断快照目录创建，命令失败且仅有一个完整批次，解除阻断、重试、损坏、恢复、再导入，返回同一编号并用 audit 核实唯一快照。实际 audit --root .local/finish/received 复读原样本 8546b537cf8ad4de50515d63ed0a4b8f3d936bb8285ac84399a51997c9182af5。audit --root .local/market-data 仍为 22e7e6b、27c0a45、e88238c 三版。未执行线上导出。

## 05 分析入口逐项核对

原分析入口拒绝 parity。用第 01 票旧包 0d9ebf、6c51e0 分别执行 run，传 strategy-001/research/analysis-plan.json 和基准 0140e5。再执行 parity --cloud 聚宽包 --local 本地包 --cloud-report 2a2267分析目录 --local-report 9825d6分析目录 --market .local/market-data --out .local/finish/p5a。1289 日结果及余额、2386 条持仓、272 条调仓信号一致。378 笔成交中 376 条完全一致，2023-11-27 09:30 的 513100 与 518880 两笔仅顺序不同。未观察到现金调整事件，普通日志止于 2022-03-11，基准缺 58 日。只输出差异、证据和未审状态，正式以聚宽为准。互换报告拒绝且无输出，恢复正确报告可重试。36 项回归通过，包括真实成交副本改 1 元后单列非顺序差异。

05 复核。分析 run 回执新增 report_sha256。parity 增传 --cloud-sha256 和 --local-sha256 使用两次运行返回值，读取同一份已验字节，报告摘要不符拒绝。复现输出写入输入副本子目录问题后修正，现对所有输入目录提前拒绝，未生成目录。再用原包及正确摘要运行成功。test_command_separates_fee_change_from_order_sequence 从分析 compare --table orders 子进程实测仅改一元，首差 commission，非顺序差异一笔。行情不符也纳入差异清单。

## 06 清单覆盖

原本地入口拒绝 coverage。expand --baseline 第 115 次原场景 --axis parameters.TopK=[3,2]，deliver --source 第 115 次原归档 --config 同一场景 --out .local/finish/t6package 成功。coverage --strategy strategy-001 --targets .local/finish/targets.json --cases .local/finish/cases.json --id gold115 --archive .local/finish/accept-13-17/studies。输入模拟列表 115、116、117、117，返回完整 1、缺失 1、冲突 1、清单外 114，三只入选条件关联页码 115，两只条件未登记。只声明输入范围。36 项测试通过，含部分归档、缺文件、断网模拟上传、收费拦截、超时受理未知不重提、恢复到下载核验。未访问远端。

06 复核。执行 jq_sync.py offline 下列各动作，均传 --run chain06。prepare、preflight、upload 仅断网样本，submit --fault fee 被拒（提交数 0），submit --fault timeout 超时（1），再次 submit 返回 already_requested_use_recover（仍为 1），recover、download、verify 通过。回执 .local/finish/chain1.json 至 chain9.json。演练条件 59ba4822e0bb6d2edb3a72cc2df989294b704dcc4e0312fbf934a432cd880614 与原 115 交付及上文展开第一组完全相同。用 study question --id check06 --strategy strategy-001 --text 归档覆盖、study link --id check06 --package .local/finish/t6package 登记真实历史包，coverage --strategy strategy-001 --id check06 --cases .local/finish/cases.json --targets .local/finish/aliases.json 获得同一条件、完整页码 115，使用历史别名成功。模拟回执不当成正式运行。来源冲突同步计入页码和执行两层汇总，已验归档避免重复读取。

## 07 换目录找回证据

study question --id demo07 --strategy strategy-001 --text 仅验归档，study link 分别登记旧验证包 capital115 的 6c51、b968 两包。study archive --id demo07 --archive .local/finish/full07 --bundle .local/finish/b07/bundle.json 两次，2 包 4 附件，第二次复用。附件为原计划、历史报告与注明演练的摘要和结论，仅验证搬运。复制到 replay07 并把项目根指到该空白环境，study show --id demo07 --archive .local/finish/replay07 查回 29d172eb、18fd571b 和分析 demo，标明缺行情及需云端。旧包原格式 capital115 同样可读。verify --source joinquant/strategies/strategy-001/simulations/simulation-001 --snapshot 分别传 5cc582a778eca2ddc481282b 拒绝过时登记、1340fa820a24fd0bea2decf5 通过。仅预览。缺运行、缺角色、同名异内容、越界、损坏拒绝，恢复用完好副本重试。
07 复核。破坏 damage07 副本一份附件后，study show 明确拒绝 changed attachment。用同输入改存 retry07 成功。逐路径逐文件比较 full07、replay07、retry07 共 52 份摘要全部相同，含两份 scenario.json、运行配置、代码身份、源证据、四份附件。records.json 摘要 bf9f3dd0317ab72dc6894f2125c76a6c09508ef4a0281c1a013b80c11d36cb5b。另验虚构密码字段拒发、独立越界样本、带附件批注可修订。

## 08 双端实测

- 安装的 Codex（编程助手）本地服务 skills/list 和 Claude Code（另一编程助手）仅初始化 commands 均列出 quant-research、joinquant-docs-sync。使用隔离客户端目录，未发出模型请求。逐行重放[旧命令表](commands-before.md) 的帮助，每端 45 组成功，旧长参数无丢失。未执行付费或线上动作。
- 两端从自己的入口各复制两个包到 .local/finish/demo8a/0 和 1，切至其他工作目录并显式指定隔离项目。每端 21 条回执见[双端回执](../../../.local/finish/demo8a/events.jsonl)（仅本机验证期）。文档 self-test 通过，19 只基金离线还原材料 input8 经 receive、benchmarks、bind 得 b02c0c96 和基准 0140e5。只测试绑定，不替换原研究版本。展开两组，按原场景 project-run.json 和 e88238 执行多因子 ff926ffb、动态调仓 72281a95，首次新算、另一端复用。原分析计划展开函数另验海龟 10 组，未做十次回测。
- 两端累计收益读取、断网页面演练（06 同序，收费、超时、再提交各按预期拒绝）、第 115 次重新交付、旧档双包对照、带四附件研究另存再移动读回均通过。旧档 records.json 前后摘要与 01 相同。破坏和中断恢复见 01、04、06、07。
- 再用本轮重新交付的 historical 和新跑的 ff926ffb 分别分析后 parity，[对照回执](../../../.local/finish/fresh.json)（仅本机验证期）。1289 日结果和余额、2386 持仓、272 调仓信号一致，成交 376/378 逐行一致，保留两条差异。现金调整无样本。正式结果以聚宽为准。无新线上验证。
- 01～07 规范与需求两轴分别独立复核到 265f5e6、d8885b8、84af266、246465e、6775b53、4c87797、69fa01d。08 审查、整体验证与规格预览在门禁二汇总。

08 复核。两端从 input8 收到相同 b02c0c96，在隔离工作区行情根再次接收同材料获同编号。用各自 bound.json（两份内容相同）和 expand --baseline 原场景 --axis 'parameters.TopK=[3,2]' --select case-1 --out .local/finish/sel8.json，另存场景路径已替换的 selected8.json。两端 run --config 该文件，执行 63b45542 首次新算、另端复用。用同一场景 deliver 115，study link 绑定 18fd571b 和 63b45542。原完整分析计划只接受 baseline，传 case-1 明确拒绝，未冒充原计划。改用 compare --package 云包 --other 本地包 --table 逐表核对，结果和余额各 1289、持仓 2386 全同，成交 376/378，仅两笔顺序不同。两端 study archive --id bound08 --bundle 指向演练场景、四表摘要报告、汇总、结论。复制到新位置后 study show 核验两份结果与四附件，行情可读。[第一端](../../../.local/finish/recover.agents.json)和[第二端](../../../.local/finish/recover.claude.json)仅本机验证期可用。

分析公开入口 expand --repository . --analysis-plan joinquant/strategies/strategy-003/research/analysis-plan.json 复用原函数，得到[十组独立参数](../../../.local/finish/turtle.json)（仅本机验证期），未执行回测。

## 门禁二确认

08 两项独立审查均复核到 3cbdcdb。真实文件导入检查归入已有写盘组，固定基线的 14 组本机检查通过，另跑全部测试 497 项通过，4 条依赖库日期单位弃用提示。两端均能读回归档，损坏附件拒绝，完整副本恢复。正式规格与批准预览一致，5 份规格增 8 条、改 5 条，共 97 条，通过校验。验证期临时回执仅在独立工作区保留至清理，本文记录为长期摘要。
