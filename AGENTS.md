# 量化研究工作台

先读同级主仓 `../my-agent-skills/AGENTS.md` 的“共用规则”；本机缺少主仓时，读[公开版本](https://github.com/liuli195/my-agent-skills/blob/main/AGENTS.md#共用规则)。

## 研究和运行边界

- 正式回测和正式模拟交易只在 JoinQuant（聚宽云端平台）运行。本地用于策略编写、本地回测、资料整理、结果归档和复盘。
- Vibe-Trading（量化研究助手）用于研究、策略草稿、归因和报告。正式结果以聚宽为准。
- vectorbt（本地回测框架）是本仓唯一的本地回测框架。策略验证和本地模拟使用仓库提供的框架，禁止另写一套。
- 运行 Python（项目使用的编程语言）时，默认以提升权限方式使用本仓 `.venv`（项目专用运行环境），不用系统环境。

## 验证与资料保护

- 对应主流程必须从真实用户入口或发布后的形态跑完整业务流程。几个内部测试拼在一起不能代替这项验收。
- 修改配置、删除或覆盖内容前须确认。账号、密码、访问令牌、浏览器凭证和私密配置不得提交。
- 引用本地文件时使用可点击路径。

## 项目文档入口

- 问题和任务放在 `myspec/changes/<change-name>/`，记录方式见[任务记录办法](docs/agents/issue-tracker.md)。
- 使用五种标准问题状态，保留原名。分拣时读同级主仓的 `../my-agent-skills/docs/agents/triage-labels.md`；本机缺少主仓时，读[公开版本](https://github.com/liuli195/my-agent-skills/blob/main/docs/agents/triage-labels.md)。
- 本仓使用一套领域文档，阅读顺序见[领域文档说明](docs/agents/domain.md)。
