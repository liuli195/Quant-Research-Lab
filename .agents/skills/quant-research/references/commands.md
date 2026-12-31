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

## 按问题任选动作

路径参数按当前目录解析，跨目录传绝对路径并设 QUANT_PROJECT_ROOT（资料项目根）。浏览器登录信息留在原机。每次检查退出码、状态和缺项，不按输出目录存在推断完成。

- 行情用 catalog --root 仓库 查看各版。coverage --root 仓库 --config 运行配置（含行情编号和场景路径） 查覆盖，bind --root 仓库 --snapshot 完整编号 --config 原配置 --out 新文件 另存。必要时提供 --calendar 独立交易日历。没有独立日历无法发现所有标的同时缺一天。基准集另选，不自动切换。
- prepare --security 代码 --end 日期 --out 新目录 可重复指定基金，只生成请求和导出程序。另获批准后才在研究空间运行。按 request.json 和 export.py 核对文件名前缀，取回 market-data.csv 与 corporate-actions.csv，核对字节数和摘要。保留原始 export_result 的 market_data 和 corporate_actions，在确认对应远端临时文件已清理后才补 remote_cleaned 为真，存 receipt.json。其余文件保持原样。receive --source 该目录 --root 隔离仓库，benchmarks --source 含清单的基准目录 --root 隔离仓库，分别执行并用 audit 复核。失败保留旧版，查清原因后原材料重试。
- 本地 expand --baseline 场景 --axis 'parameters.TopK=[3,2]' 只展开，字段按策略替换。run --config 运行配置 每次一组。deliver --source 历史对象 --config 场景 --out 新目录 交付历史包。coverage --strategy 策略编号 --targets 已保存列表 可附 --id 研究编号。传 --cases 展开结果或 --archive 已存研究时必须同时传 --id。只核对输入页码，不声称远端齐全。受理不明先查状态，断网演练用 offline recover，禁止直接重复提交。
- 分析 expand --repository 项目根 --analysis-plan 计划文件 只展开现有计划。分析 run 分别保存两端确定性报告和 report_sha256。parity --cloud 云包 --local 本地包 --cloud-report 云报告目录 --local-report 本地报告目录 --cloud-sha256 云摘要 --local-sha256 本地摘要 --market 行情仓库 --out 新目录 单列顺序、覆盖、费用与共同指标。人工审核记录在 study review，正式结果以聚宽为准。
- study question --id 编号 --strategy 策略编号 --text 目标 建档，study link --id 编号 --package 结果目录 逐次关联。study archive --id 编号 --archive 新目录 可重复附 --include 其他编号 和 --bundle 附件清单。探索可以不带附件。study show --id 编号 --archive 归档 或 study find --run-id 执行号 --archive 归档 在新位置重新校验。失败从完好原件另存，不覆盖损坏证据。可查不代表可复跑。

附件清单为结构化文本，例子中的编号和摘要替换为实际值。路径相对清单且禁止越界，限无敏感信息的 UTF-8（统一字符编码）文本。complete 为真时须列全该研究运行并包含 plan、report、summary、conclusion（计划、报告、摘要、结论）四类。摘要校验文件内容，分析是否适用由助手核实。

```json
{"study":"demo","analysis_id":"first","complete":false,"run_ids":["执行号"],"files":[{"role":"report","path":"report.md","sha256":"文件的64位小写十六进制摘要"}]}
```

### 单场日志备份和清理

在 jq_sync.py（原聚宽归档命令）下运行，--object 指向单个已完成的 joinquant/strategies/strategy-编号/backtests/序号 目录。

1. backup-verify 从远端主分支全新取回这一场，核对大文件实体、原件、四表、归因与终值。只读，不会帮你推送。
2. cleanup-preview 只读预览。只有存储服务能核对账号、完整路径、内容版本、唯一归属、活动引用并在删除时一并复查，才给出确认值。现有聚宽接口只能按路径删除，无法证明上述条件。当前线上预览显示 blocked（保留原件），普通路径没有可用的线上删除通道。不要手工跳过。下文固定场次独占模式另行授权。
3. cleanup-execute 还需 --confirm 指定本场预览值及用户明确授权。工具会再次核验，单独记录意图与回执。服务端结果不明时只按原编号查证，不能重复删除。回收站和永久删除分别记账，均不代表已确认释放空间。当前仅用离线替身验证执行流程。
4. 证据位于仓库 .local/joinquant-sync/cleanup/ 下的同名相对目录。移交时连同原件保留 receipt.json（清理回执）和 intent.json（请求记录）。校验值可检查误改，不能证明第三方来源，须通过可信渠道移交。原 sync-backtest（同步回测）两次读取都要求同一账号、同一场次与源码，且仅在文件服务明确返回缺失时才以已验归档补读。网络、权限和内容冲突都要停止。

### 固定测试场次的独占清理（须另批）

只在用户批准的清理范围和独占时间内执行。一次只处理一个已结束场次的一个对象。清理期间本人、其他程序和其他设备均不得触碰原件、同名路径或相应回收项。中断后先查证并重新约定独占。平台不提供按版本同时核验和删除的保证。普通同步、结案及备份核验不会自动清理这些保留文件。不得从目录、文件名、时间推认历史归属。

1. 先核对本机固定位置的结案凭据、运行账号、编译和正式日志隔离、独立重放、终值与归档。临时导出使用采集、同步前后各自的独占创建证据及归档下 exports（原始导出压缩副本）中的对应文件。清单保留不变。远端主干须已收录原归档及拟清理导出副本，缺失即停。不得自动推送。
2. 复用 cleanup-preview（清理预览），给出 --object 归档目录、--execution 执行凭据、--action 操作。默认 trash（仅移入回收站），restore（单件原位还原）、purge（彻底移除已隔离的一件）、clean（一次授权后自动隔离、复查、彻底移除）。默认对象为有终场修改记录的正式日志。无法证明终场文件版本的旧日志保留，不得事后补造记录。清理临时导出必须另加 --export 精确相对路径，逐件核对对应凭据。编译日志、普通用户文件和没有创建证据的旧导出不在范围内。
3. 取得对应预览的明确批准后，使用 cleanup-execute（执行本次清理）和相同参数，另传 --confirm 本次确认值及 --exclusive（已确认全程独占）。自动流程在彻底删除前再次从远端主干取回原件。主动移入回收站，只操作经复查的单件和它的路径记录。还原使用同文件系统的排他建链，冲突不得覆盖。
4. 固定位置记录的 cleanup（清理凭证）子目录保存意图、响应与核实结果。切换工作区保留同一机器的固定位置凭据、执行凭据及同一份归档。中断只用原场次和原操作预览，pending（结果待核）不代表成功。只在锚定原对象且已重新确认独占后核实原操作，不凭消失认定成功，不换编号重删。只有完整有效回执及已核对副本可在原件明确缺失时补读。
5. 核对原路径、回收项、邻近文件、实际分配占用及页面容量。单件占用下降不能证明页面容量刷新。目录统计和页面读数见固定位置下各阶段的 usage（占用观察）记录。页面读数可能尚未刷新，缺失项记未观测，保留异常现场。正式真实验收另行组织，不能以断网替身代替。

## 从项目源码准备

使用本地研究入口 expand（参数展开），指定 --baseline 任意路径及一个或多个 --axis。新配置由项目自行提供 project_id（项目名）、universe（资产列表）及 expansion（展开声明）。fields 按点分路径列出数字上下界，整数默认值只接受整数。constraints 必填，每项为左字段、比较符 < 或 <=、右字段或求和字段数组，无约束填空数组。pool 可选，声明允许的资产后才允许增删、替换、任选或指定整组。units 记录单位。旧输入由兼容层处理，禁止新增策略分支。

从对应策略目录说明取得参数轴和选定场景。先用 study question 登记对应项目，再用 jq_sync.py backtest prepare --project 项目下的deployment.json --scenario 所选文件 --study 研究编号 --account 显示名 --run 独立场次。与 --archive 互斥。读取 .local/backtest-场次/plan.json 和 strategy.py，用 backtest rehearse --run 同一场次断网演练。准备不创建线上文件。获授权后先核对研究空间 JQAuditLog.py 版本，日志须为本场独占的根目录空文件，禁止覆盖。飞书关闭，另行启用前须核对公共通知库及授权。

## 单场实验

沿用本地研究入口登记研究、展开参数。每场从聚宽入口 jq_sync.py backtest experiment（单场实验）开始。提供 --project 部署声明、--scenario 所选文件、--study 研究编号、--account 显示名、--target 完整测试名、--run 场次。默认断网。新项目首次才加 --new-position，既有项目使用首场 --anchor 执行记录或本机已有固定位置证明。不同策略共用这个入口和原有归档目录，不得给某一策略增设平行归档。

- 正常研究默认本地归档。准备时指定 --repository（归档工作区），省略时使用本次量化项目根目录。首次准备即绑定实际目录，接续时不能改。delivery 为 local（本地）仅表示准备方式，local_complete（本地完成）才表示本场已核对归档并保存凭据。此时可以开展下一场，不代表已公开、已备份到远端或已清理，也不授予这些权限。
- 同一命令内复用浏览器连接，逐步复核账号和操作条件。中断后从原场次接续，核实已有记录，不盲目重发。凭据保存在浏览器资料旁原固定位置的账号项目目录，按唯一场次分别保存，不随公开归档提交。凭据保存失败时保留位置，按原参数恢复。旧审批按原范围处理。
- 仅在明确获批的即时公开模式才使用专用干净的分离工作区、--public-backup 和 --pr-flow 当前技能的 pr_flow.py（合并工具脚本）绝对路径。按合并技能为本进程提供工具链配置。仅经授权才加 --exclusive-clean，持续独占至清理结束。参数在准备时冻结。独占只包括本场正式日志和本场采集、同步产生的导出，排除编译日志和研究资料。后续主动再同步的导出另存，不扩张原清理范围。
- 获准只读核实时，加 --live、--compile-minutes 编译预计分钟、--estimate-minutes 正式预计分钟、--basis 估算依据。首次不带 --approve 仅预报。默认免费，积分例外须另批。原参数加 --approve 本次预报编号才执行。已启动的编号再次调用可能接续剩余工作，不能把它当成新预报。确认权限、有效期、当前状态和余额再接续。
- 短编译后检查报错、平台时间、策略时间和分项。超过3秒查原因，超过5秒或有错误禁止提交。通过审查后原入口带 --review 编译凭据、--assessment pass（通过）、--diagnosis 审查说明接续。丢失响应查原场次，不能换编号重投。过期只重报未执行部分。
- 按原归档入口核实四表和独立日志，归档后才结案。公开合并后取回主干完整原件，逐件核实身份和授权。看清理回执、实际占用和旁件证据，页面读数另列。缺记录、权限或备份即停。普通查询、同步、结案或备份核验不会启动本场清理。

## 固定测试策略

**防止已跑通的功能回退。** 改动前先对照成功版本的实现和实际回执，直接复用已经跑通的代码和函数，只在原实现上做必要改动，避免另写一套。区分一次成功与中断后恢复，逐项列出要保留的有效行为。用真实的事件先后顺序复现故障，确认旧的成功路径仍能通过。新旧实现按实测效果取舍，保留可靠的部分。关键步骤有变化时，最后从真实入口验收。

聚宽编辑页有三个不同的判断时点。初开“保 存”须用已知源码和设置确认现场。点击后即使页面空闲、服务器已回应，按钮仍可能显示“保存中”，必须继续等本次确认。按钮同时包含三种状态的文字。只核对可见按钮的当前显示文字，包含匹配会误认隐藏的“已保存”，匹配全部节点又会误报超时。刷新后即使源码正确，参数也可能恢复默认值，仅允许与已留存默认值一致时重填并复读。断网样本要覆盖三个时点，不能只模拟立即成功。

首次打开、保存后刷新和独立回读都可能出现额度说明，只确认唯一且全文核实的说明，不能勾选不再提示或同意付费。实测编辑器闲置约10秒也可能自行保存，即使没有改动。核查独占日志前离开编辑器，核查后复用原入口重开原位置并比对全文与参数。不要用固定等待规避自动保存。若其他阶段仍发生额外请求，停止写入，独立核实服务端内容，不盲目补发。

沿用 jq_sync.py（聚宽同步入口）。线上每一步必须获批，并带 `--live --account 显示名 --run 本场编号`。每场新编号，重试只用原编号和原工作区。本机按账号及项目保留一个测试位置，使用同一台电脑、系统用户和浏览器配置，禁止其他终端并发编辑或提交。不得删除或重建本机记录来绕过未决场次。

1. 先核实是本人专用的独立测试副本，未用于正式或模拟，没有其他编辑者，关闭其他编辑页。执行 `backtest preflight`（预检）。`backtest bind --target 固定测试名 --anchor 原首场execution.json`（绑定）要求名称以【测试】开头，首次只有一场。核实原始执行源码、账号、历史和当前编辑内容，保留原名称、源码及设置。首次改名时遇到 `rename_required`（待改名）先停。确认备份可用、获得改名授权后在平台改名，再按原命令绑定。不要按列表行号认领，不得新建替代。
2. 每轮独立编号，后续线上动作加 `--target 固定测试名`。复用老仓 0d1becd 的短窗、按钮状态和实时额度读取流程。按以下顺序执行，禁止串场。

   - `backtest inspect`（检查）、`backtest upload`（上传回读）。工具核对公共库、独占创建编译和正式日志，禁止预建。保存时只点一次，同时核对本页保存请求成功、按钮变为“已保存”，最多等30秒。页面网络空闲不能代替保存完成。刷新及独立页面均要核对成品。超时、拒绝或断线先停止并独立读取，保留原编号和上传记录。用户复核后只允许同编号核实已保存的成品，禁止重传、重置凭据或把失败当成功。同账号和项目在本机跨工作区查重，另页复核保存结果。旧凭据只做历史查询，不得跳过编译。
   - 新实验先在绑定后调用 `backtest upload`（上传预报），带 `--compile-minutes 短编译预计分钟 --estimate-minutes 正式预计分钟 --basis 同类实测依据`，可用 `--max-seconds` 收紧5秒上限。预报不写线上。一次列明账号、策略、源码、参数、两个窗口、各自与合计用时、剩余和事后扣分风险。余量少于10分钟提醒，不建台账。用户明确批准整场后10分钟内原参数加 `--approve 本场摘要` 启动上传。这个批准只覆盖同日同一场一次编译、一次正式回测及结果下载。禁止自行批准，禁止用于其他场次。首次批准前不得写入策略。
   - 默认仅免费。预计不足时按实时费率报告预计积分及依据，取整为预估，超时由平台计费。只有用户明确同意本场付费后，才在原命令附加 --allow-paid（允许本场超时扣分），先取得带付费选择的预报，再用相同参数和 --approve 对应摘要执行。仅开关不能启动。不设积分上限，下一场默认关闭。费率不明不做付费操作。仅适用于平台标准运行的超时计费，不得点击独立收费选项、充值、延长时长或下载付费日志。
   - 已批准免费后余额不足，停在未点击的 compile 或 submit（编译或正式提交），核实预计剩余用量与费用。取得明确付费批准后只对该步骤按上述方式补充审批，沿用原编号及编译审核参数，禁止重复上传或编译。审批内容变化要重新核实。余额只认聚宽当下读数，不建台账、不核算差额。已提交后即使跨日、额度未变或不可读，仍按原凭据查状态、采集、核验、归档和释放。不得补造费用结算文件，身份或日志证据不全仍须停止。
   - 上传成功后直接调 `backtest compile`（短编译），再用 `backtest compile-status`（编译核查）。核对独立编译列表、实际源码、日期、日志和错误面板。成交中的空错误字段正常。性能只看实际计时，不折算额度。对照平台编译用时、策略计时和各项累计耗时，最大值超过3秒先查因，超过5秒本轮停止。程序错误、证据不足或存在性能问题均不放行。
   - 通过后调 `backtest submit`（正式提交），带 `--review 编译核验摘要 --assessment pass`，超过3秒还须 `--diagnosis 原因和证据`。助手负责分析和执行，沿用原批准，无需逐步询问。每次耗时操作前核实当前免费余额、身份、记录、内容与本场授权。读不到余额、未批准收费、跨日、超范围或不明操作均不点击。旧场仅批准编译时不要追认为整场批准，旧正式预报和单独审批仅用于衔接这种在途场次。
   - 中断只查原状态，不再点击。确认失败且获单独处置批准后才用 `backtest compile-close --confirm-failure 失败摘要`（失败结案）。保留日志，换号重启。状态不明继续冻结。
3. 提交后不论有无跳转只用 `backtest status`（查状态），完成后 `backtest collect`（采集）。没有唯一新增场、发现重复时间、无法读全分页或源码不符都停，保留材料核实。只对未完成提交阶段允许恢复上传。禁止删除意图、强解锁或盲目重试。
4. 用下节的单场同步和核验命令。优先用原执行回执定位，当前序号只用于本次选择。新增链接证据在归档仓库下 `.local/joinquant-sync/observations/本地场次编号/aliases.jsonl`，原清单不变。最后离线执行 `backtest finish --run 本场编号 --target 固定测试名 --repository 隔离仓库`（核验归档后释放位置）。本机浏览器配置的同级目录 joinquant-fixed（固定位置记录）保留占用状态和逐场凭证，工作区另存 archived.json（归档凭证）。未释放前不得提交下一场。此步骤不授权清理，不代替远端主干备份。

## 分户归档和对账

只有线上操作另行获准、采集产生真实 execution.json（执行凭据）之后，才可在 sync-backtest（单场同步）原命令后加 --execution 本场凭据。核对名称、场次、来源、成品、远端编号和回执。独立策略副本的远端编号可能均为1，按日志标识的十六进制部分转换为十进制作为项目内归档编号，远端编号另存。旧模板继续按原方式同步。

先用 verify --object 核验，再用 query --object 指定场次，--dataset 选择 results、balances、positions、orders（平台收益、余额、持仓、订单），或同名加 audit_ 前缀的策略分户表。audit_events 为原始事件，支持 --offset 和 --limit 分页。分析入口 analyze_quant_robustness.py parity --cloud 归档目录 --local 本地分户结果 --execution 执行凭据 --out 新报告文件。仅断网样例时用 --plan 准备记录代替 --execution，结果标为离线。核对首个差异和全量明细，注意报告中的平台与策略估值、日历来源、持仓、实际费用及策略估算成本分别核对。线上仍需核实平台数据权限、日历公告更新、真实成交及日志完整性、模拟发送时刻、实际运行时长。备份核实与清理各自沿用原权限。
