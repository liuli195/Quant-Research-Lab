---
name: quant-research
description: Use when 用户或 Agent 需要行情导入与选版、参数展开、研究归档与恢复、单次本地回测、清单核对、本地与云端差异分析、聚宽回测、认证聚宽、列出候选对象、同步明确指定的历史回测、增量同步活动模拟交易、补充日志、验证归档、查询 Parquet 或导出 CSV。
---

# 量化研究

先到资料项目的策略目录查找说明文件（`joinquant/strategies/<策略目录>/README.md`），核对专属规则、历史事故及验证入口。仓内示例见[004说明](../../../joinquant/strategies/strategy-004/README.md)。技能独立复制时仍按资料项目根定位。新策略、双端适配和发布先按[开发与部署清单](references/strategy.md)执行。只检查成品用 `scripts/jq_sync.py backtest check --source 文件`，不会上传或回测。

按需选择 [本地研究和行情](references/local.md)、[分析](references/analysis.md) 或下方聚宽命令。[迁移表](references/commands.md) 列出入口。项目根默认为工作目录或安装本包的项目，可用环境变量 QUANT_PROJECT_ROOT 指定数据项目。所有线上动作必须另获批准。

# 聚宽归档同步

聚宽归档动作只调用 `scripts/jq_sync.py`；不要在对话中另写抓取脚本。正式回测和模拟交易仍只在聚宽云端运行。

### 延后合并与清理

以下入口都接在 `scripts/jq_sync.py backtest` 后。保留原来明确指定即时备份的独立流程，两种授权不得混用。

1. 从稳定主工作区调用经审核的候选工具 `prepare-hooks --output 仓外新目录 --python 稳定量化环境解释器绝对路径`。它只生成候选包和推送检查程序，不安装。按合并插件的本机登记说明另批、核对和登记 `receiver.pyz`，同时核准项目专用环境、版本管理和托管平台命令。禁止从待合并版本自动登记。接收包自带量化脚本，执行时只使用稳定主工作区的归档。
2. 在研究分支提交完毕后运行 `approve-push --public 场次编号 --code 已批准的非归档路径 --exclusive 独占场次编号 --until 截止秒数`。场次编号取正式日志去掉扩展名的文件名。各清单参数可重复，无代码或无清理授权时省略对应项。时间按自1970年起的世界时秒数填写。检查输出中每次提交的说明和全部文件各版本内容，包括后来删除的文件、实际大文件和隐私。逐场核对账号、文件版本、独占范围及期限，取得明确授权后原命令附 `--confirm 核准值`。只允许指定分支和版本。
3. 首推前核对本机候选包和推送检查程序校验值。仅在本仓原有推送检查为标准大文件检查且无其他需保留钩子时，给本次推送和标准合并进程设置 `GIT_CONFIG_COUNT=1`、`GIT_CONFIG_KEY_0=core.hooksPath`、`GIT_CONFIG_VALUE_0=上述候选目录绝对路径`。已有进程配置时保留并追加。先核实该进程实际读到此目录，不可绕过检查。推送检查通过才继续原大文件检查。提交或主干变化时重新核准。合并流程仍执行全部原检查，进程结束不留配置。
4. 合并成功后插件自动交给 `cleanup-pending --event --resume`。独立补办从已同步的主工作区运行 `cleanup-pending --pr 申请号` 先预览，附 `--resume` 续办。仅支持能核实双父提交的标准合并。到期重新获批后用 `--renew-until 截止秒数` 预览并附 `--confirm 核准值` 确认原范围，再续办。结果保存在本机账号目录旁的 `joinquant-fixed/after-merge`，逐件回执留在原场目录。合并成功与清理结果分开报告，待办不得重新推送或重跑实验。

公开核对时，逐个运行预览中按提交号生成的查看命令，合并提交另用 `git diff 提交号^1 提交号`。非归档文件中途改过的旧版默认拒绝，单独核准后加 `--prior 提交号:路径`。用 `git cat-file blob 对象编号` 查看逐版原件。大文件指针须按其中的校验值到 `git lfs env` 所示本地存储核对实际大小、校验值并用对应阅读工具检查全文。缺原件、含未批内容或私密资料时停止。

## 离线演练

用 `scripts/jq_sync.py offline <动作> --run <独立编号>`。无需认证。仅在断网的临时浏览器里执行，禁止传入真实地址、浏览器资料或模拟交易。每次只调用一个动作。

- `prepare`（准备）使用多因子第 115 次存档模板，可用 `--scenario` 提供参数预览生成的单个场景。生成独立日志标识，禁用测试副本的飞书通知，返回差异。只支持该模板及已知依赖。
- `preflight`（预检）、`upload`（填入后保存并刷新核对）、`submit`（仅提交一次）分开执行。提交前持久记录意图。遇到超时仅用 `recover`（查找唯一回执）。未查到、匹配多个或内容不一致则停。
- `status`（查询）可直接指定 `--receipt sample-115` 从历史演练回执开始。用 `download`（下载回放副本）和 `verify`（复核）检查历史样本。只有校验完整且门禁通过才能计为完整。演练没有真实云端结果，改参场景禁止套用历史成绩。
- `coverage`（指定清单核对）要求逐项列出 `--expect`，可另给 `--observed`。故障演练用 `--fault`。记录保存在本机 `.local/offline07-*`，不能作为正式回测输入或线上回执。

## 线上归档执行流程

1. 使用仓库 `.venv` 运行 `auth`。返回 `auth_required` 时停止同步并让用户重新登录；不要读取或打印 Cookie（浏览器凭证）。
2. 历史对象先运行 `list-targets`，再让调用者或 Agent 指定页面序号或详情 URL（链接）。拒绝空目标、`latest`、`all` 和裸远端 ID；只对明确目标运行 `sync-backtest`。
3. 手动模拟交易同步通过 `sync-active-simulations` 扫描全部活动对象，只写入指定仓库；该命令不创建 worktree（工作树）、分支、提交或 PR（拉取请求）。
4. 使用 `verify` 检查人工补录或现有归档。只有 manifest（清单）门禁通过后，才可用 `query` 或 `export-csv`。
5. 使用 `self-test` 做无网络内存回归。同步后的版本管理与 PR（拉取请求）操作由调用者另行显式执行。

统一命令：

```powershell
& .\.venv\Scripts\python.exe .agents\skills\quant-research\scripts\jq_sync.py <command> --help
```

## 日志与积分

- 归因日志默认全量同步。回测只读取目标源码指定的单一文件，并把结束资产与 Research（研究环境）最终资金记录关联。模拟交易完整保存代码历史映射，默认只读取启动时实际初始化的单一归因路径。原盘换码后仅在原实例、历史版本和公共文件均核实且迁移前缀或首次启用记录正确时，改读该实例明确声明的新路径；后续代码版本中仅出现的回测或实验路径不得下载。日志必须校验 Token（标识）、连续序号、时间顺序、唯一 `run_start` 和终态 `run_end`。启动代码没有写入器且没有通过核验的首次启用记录时标记 `missing_at_source`，普通日志不能替代归因日志。
- 普通日志默认取得 1000 条并探测下一页。有结束证据才是 `complete`；免费范围无法证明结束时是 `capped_free`。
- 代码启用 `enable_profile()` 时，回测必须等待“性能分析”页签就绪并保存完整面板文本；模拟交易页面没有该能力时用页面证据标记 `unsupported_api_version`，不得统一硬编码。
- 积分下载必须绑定运行、日志类型、范围和当次报价。先预览，再取得对该报价的明确确认；只下载确认部分。不得默认消费积分或复用旧确认。
- 聚宽当前只按“完整日志”固定报价，不提供远端分段价格。`paid-log preview` 会同时显示完整日志积分和本地保留范围；只有调用者接受这项事实并执行带 `--confirm` 的 `paid-log download` 才会扣分，最终只保留所选行范围。

## 快速索引

| 目的 | 命令 |
|---|---|
| 登录/复核登录 | `auth` |
| 只读列出候选 | `list-targets` |
| 同步指定回测 | `sync-backtest` |
| 同步活动模拟交易 | `sync-active-simulations` |
| 校验/人工补录 | `verify` |
| 查询归档 | `query` |
| 按范围导出 | `export-csv` |
| 积分日志预览/确认下载 | `paid-log preview` / `paid-log download --confirm` |
| 内存端到端自检 | `self-test` |

## 状态解释

- `complete`：有明确终止和摘要证据。
- `capped_free`：免费范围已尽，不能声称全量。
- `missing_at_source`：源端确实没有，并有证据。
- `unsupported_api_version`：当前接口明确不支持。
- `failed`：保留上次完整版本，从未推进的游标重试。

需要命令示例与认证恢复时读 `references/operations.md`；需要目录、数据集状态和门禁语义时读 `references/manifest.md`。

## 独立日频回测

沿用 jq_sync.py。每次执行用一个新编号，研究编号可以复用。支持原归档及项目源码。首次部署用 --project 项目部署声明文件和 --scenario 所选场景替代 --archive，见 references/commands.md 的“从项目源码准备”。参数扫描沿用研究工具，单次调用接收一个完整场景文件。

- `backtest prepare --run <执行编号> --study <研究编号> --account <账号显示名> --archive <历史回测目录> [--scenario <场景文件>]` 先用本地研究命令登记与策略对应的问题。离线核对源码、日期、资金和参数，生成差异和独立日志路径。资料位于 `.local/backtest-<执行编号>/`。
- `backtest rehearse --run <执行编号>` 使用同一份源码与设置，在断网浏览器内演练上传、提交和查询。模拟回执不能当真实结果。
- 线上操作须先说明对象、风险、额度并取得批准。下列每个动作都需要 `--live --account <账号显示名> --run <执行编号>`。先用 `backtest preflight` 核对账号、积分及列表。项目部署只能用 `backtest bind --target <【测试】开头的固定名称> --anchor <原首场执行凭据>` 认领已批准的测试副本，后续动作沿用完整名称。旧归档模式仅在明确批准新建时允许 `backtest create`。见[固定策略操作](references/commands.md#固定测试策略)。
- `backtest inspect` 核对模板，`backtest upload` 上传和回读，`backtest compile` 短编译一次，`backtest compile-status` 查程序错误和性能，两项均经审查通过才可 `backtest submit` 正式提交一次。编译和正式各有独占日志，上传前整场一次预报、一次批准，每次耗时操作前只看平台实时可用时间，积分默认关闭。原批准只限免费而余量转不足时，按[固定策略操作](references/commands.md#固定测试策略)另报剩余步骤的预计积分并等用户批准。额度变化不控制归档，`backtest status` 查询，`backtest collect` 提取免费研究数据并校验归因。提取会创建研究空间导出文件。超时后查现有记录，禁止换编号重提。设置重置时仅允许恢复到已准备的设置，禁止覆盖变化的源码。若创建或采集中断，先核实现场。
- 完整归档另用已有 `sync-backtest --strategy <测试策略名> --target <查询返回的详情链接> --repository <隔离仓库>`，按原归档和付费授权规则执行。清理前先列出资料并取得批准，按[固定测试场次的独占清理](references/commands.md#固定测试场次的独占清理须另批)逐件处理。

### 归档核对

普通日志的免费页读完后，还要看 `normal_log_coverage`（普通日志覆盖证据）。读到空页只能证明分页结束，不能保证全期完整。明确受限、证据不足和失败分别查看原因，归因日志另行核验。提交超时后仅查历史，须唯一匹配并核对执行源码才可恢复回执，禁止重提。回执和执行凭据保存在本机，不进版本库。
