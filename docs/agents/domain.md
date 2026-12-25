# 领域文档

工程技能在调查代码库时，应按以下规则使用本仓库的领域文档。

## 调查前阅读

- 仓库根目录的 `CONTEXT.md`
- `myspec/specs/` 中与当前工作相关的规格

如果这些文件不存在，直接继续，不要报告缺失，也不要预先建议创建。只有在领域术语或规格确实得到确认后，才创建领域文档。

## 文件结构

本仓库采用 single-context（单上下文）布局：

```text
/
├── CONTEXT.md
├── myspec/
│   ├── specs/
│   └── changes/
├── joinquant/
│   └── strategies/
├── scripts/
└── tests/
```

## 使用词汇表中的术语

当输出需要命名领域概念时，例如问题标题、重构建议、假设或测试名称，应使用 `CONTEXT.md` 中定义的术语，不要改用词汇表明确排除的同义词。

如果所需概念尚未出现在词汇表中，应先确认是否正在创造仓库并未使用的新术语；若确实存在缺口，则交由 `/domain-modeling` 处理。

## 标明规格冲突

如果输出与现有规格冲突，必须明确指出，不得静默覆盖。

研究工具见[研究技能和命令对照](../../.agents/skills/quant-research/references/commands.md)，平台资料见[文档同步技能](../../.agents/skills/joinquant-docs-sync/SKILL.md)。
