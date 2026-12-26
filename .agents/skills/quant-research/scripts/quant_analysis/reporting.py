from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import tempfile
from typing import Any, Mapping


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _rows(value: object) -> list[Mapping[str, Any]]:
    return [row for row in value if isinstance(row, Mapping)] if isinstance(value, list) else []


def _table(headers: list[str], rows: list[list[str]]) -> list[str]:
    return [
        f"| {' | '.join(headers)} |",
        f"| {' | '.join('---' for _ in headers)} |",
        *(f"| {' | '.join(row)} |" for row in rows),
    ]


def _count_status(items: object) -> str:
    rows = _rows(items)
    counts = {
        status: sum(row.get("status") == status for row in rows)
        for status in ("pass", "fail", "evidence_insufficient")
    }
    return (
        f"通过 {counts['pass']}，失败 {counts['fail']}，"
        f"证据不足 {counts['evidence_insufficient']}。"
    )


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_name, path)
    finally:
        temporary = Path(temporary_name)
        if temporary.exists():
            temporary.unlink()


def _read_document(path: Path, label: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read {label}: {path}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a JSON object")
    return value


def _write_json(path: Path, value: Mapping[str, Any]) -> None:
    content = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    _atomic_write(path, content + "\n")


def build_standard_recommendation(analysis: Mapping[str, Any]) -> dict[str, Any]:
    gate = _mapping(analysis.get("pre_vibe_recommendation"))
    decision = str(gate.get("decision", "revise_before_joinquant"))
    return {
        "schema_version": "standard-strategy-analysis-recommendation/1",
        "analysis_id": str(analysis.get("analysis_id", "")),
        "strategy_id": str(analysis.get("strategy_id", "")),
        "decision": decision,
        "failure_count": int(gate.get("failure_count", 0)),
        "evidence_insufficient_count": int(gate.get("evidence_insufficient_count", 0)),
        "authority": "read_only_standard_result_packages",
        "next_action": "human_confirmation_required",
    }


def _round_details(item):
    lines = []
    if "entry_weight" in item:
        lines.append(f"  - 首笔投入占轮初资产 {item['entry_weight']:.2%}。")
    for number, lot in enumerate(item.get("lots", []), 1):
        lines.append(f"  - 第{number}笔买入于 {lot['date']}，成交 {lot['filled']} 份，"
                     f"含费成本 {lot['cost']:.2f} 元，分摊卖费 {lot['sell_fee']:.2f} 元，"
                     f"分档净贡献 {lot['net']:.2f} 元。")
    if item.get("exit_signal"):
        lines.append(f"  - 退出信号日 {item['exit_signal']}。")
    if item.get("blocked"):
        lines.append("  - 卖出受阻日 " + "、".join(item["blocked"]) + "。")
    if "exit" in item:
        reason = {"stop": "止损退出", "channel": "通道退出", "average": "均线退出",
                  "target": "目标仓位清仓"}.get(item["exit"], "原因未记录")
        lines.append(f"  - {item['end']} 实际成交，{reason}。")
    return lines


def _allocation_lines(period):
    if "pool" in period:
        group = period["group"]
        title = "十池四组"
        for odd, even, method in (("07", "08", "混合分配"), ("09", "10", "温和风险平价"),
                                  ("11", "12", "单只目标上限30%")):
            if group in (odd, even):
                title = method + (" · 不控总仓" if group == odd else " · 8%控仓")
        lines = [f"## 002号{title} · {period['pool']}池 {period['group']}组", "",
                 "股票分红按税前计。2026年已观察，延续原账户。全期723日不足756日，"
                 "滚动三年证据不足。2026年段238日不足252日，按累计收益评价。", ""]
        headings = {"accounts": "完整区间", "through_2025": "截至2025年底", "from_2026": "2026年延续"}
    else:
        mode = "跨年延续" if "full_period" in period else "独立起步"
        lines = [f"## 002号{mode}验证", "",
                 f"{period['start']} 至 {period['end']}，共238个交易日。"
                 "年化数值为折算，滚动一年和三年证据不足。", ""]
        headings = {"accounts": "", "full_period": "完整区间"}
    for key, heading in headings.items():
        if key not in period:
            continue
        if heading:
            first = next(iter(period[key].values()))
            lines.extend([f"### {heading} {first['start']} 至 {first['end']}", ""])
        for name, account in period[key].items():
            metrics = account["metrics"]
            lines.append(
                f"- {name} 期初资产 {account['opening_value']:.2f} 元，累计收益 {metrics['cumulative_return']:.2%}，"
                f"最大回撤 {metrics['max_drawdown']:.2%}，"
                f"年化波动 {metrics['annualized_volatility']:.2%}，"
                f"平均现金 {account['cash_ratio']:.2%}，"
                f"费用及成交偏差 {account['fees'] + account['slippage']:.2f} 元。"
            )
            if "stamp" in account:
                lines.append(f"  - 上述费用含股票过户费 {account['transfer']:.2f} 元、"
                             f"卖出印花税 {account['stamp']:.2f} 元。")
            recovery = account["recovery"]
            days = recovery.get("days_from_bottom")
            description = f"谷底后 {days} 个交易日" if days is not None else (
                "未发生回撤" if recovery["status"] == "no_drawdown" else "尚未修复"
            )
            lines.append(f"  - 回撤修复情况为{description}。")
            for symbol, pnl in account["pnl"].items():
                weight = account["average_weights"].get(symbol, 0)
                lines.append(f"  - {symbol} 平均仓位 {weight:.2%}，净盈亏 {pnl:.2f} 元。")
        lines.append("")
    return lines


def render_standard_analysis_report(
    analysis: Mapping[str, Any], recommendation: Mapping[str, Any]
) -> str:
    sources = _mapping(analysis.get("sources"))
    source_rows: list[list[str]] = []
    for package in _rows(sources.get("packages")):
        capabilities = _mapping(package.get("capabilities"))
        capability_text = ", ".join(
            f"{key}={_mapping(value).get('status', 'unknown')}"
            for key, value in sorted(capabilities.items())
        )
        source_rows.append(
            [
                str(package.get("scenario_id", "—")),
                str(package.get("content_sha256", "—")),
                str(package.get("manifest_sha256", "—")),
                capability_text or "—",
            ]
        )
    official_rows = []
    for item in _rows(sources.get("packages")):
        caps = _mapping(item.get("capabilities"))
        risk = _mapping(caps.get("official_risk"))
        if risk.get("status") == "available":
            official_rows.append([str(item.get("scenario_id")), *[
                str(risk.get(key, "—")) for key in ("algorithm_return", "annual_algo_return",
                                                   "max_drawdown", "algorithm_volatility")]])
    evidence = _mapping(analysis.get("evidence_matrix"))
    configuration = _mapping(analysis.get("analysis_configuration"))
    analysis_plan = _mapping(configuration.get("analysis_plan"))
    baseline_config = _mapping(configuration.get("baseline_config"))
    script = _mapping(analysis.get("script"))
    scenario_rows = [
        [
            str(item.get("scenario_id", "—")),
            str(item.get("dimension", "—")),
            str(item.get("params_sha256", "—")),
        ]
        for item in _rows(configuration.get("scenario_params"))
    ]
    baseline = _mapping(analysis.get("baseline"))
    baseline_rows = [
        [str(key), str(value)]
        for key, value in sorted(_mapping(baseline.get("metrics")).items())
    ]
    evidence_rows = [
        [
            str(item.get("dimension", "—")),
            str(item.get("scenario_id", "—")),
            str(item.get("status", "—")),
            ", ".join(str(reason) for reason in item.get("reasons", [])) or "—",
            str(item.get("input_sha256", "—")),
        ]
        for item in _rows(analysis.get("evidence_rows"))
    ]
    attribution = _mapping(analysis.get("attribution"))
    loss_events = _rows(attribution.get("loss_events"))
    shown_losses = loss_events[:10]

    def evidence_text(event: Mapping[str, Any], key: str) -> str:
        item = _mapping(_mapping(event.get("evidence")).get(key))
        return (
            str(item.get("value"))
            if item.get("status") == "available"
            else "证据不足（来源未提供）"
        )

    loss_rows = [
        [
            str(event.get("security", "—")),
            str(event.get("date", "—")),
            str(event.get("security_daily_pnl", "—")),
            "退出" if event.get("is_exit") else "持仓估值",
            str(event.get("source_reason", event.get("reason_code", "—"))),
        ]
        for event in shown_losses
    ]
    loss_evidence_rows = [
        [
            str(event.get("security", "—")),
            evidence_text(event, "entry"),
            evidence_text(event, "common_stop_before"),
            evidence_text(event, "previous_trading_day_signal"),
            evidence_text(event, "fill_price"),
            evidence_text(event, "stop_failure_loss"),
        ]
        for event in shown_losses
    ]
    reconciliation_rows = [
        [
            str(row.get("date", "—")),
            str(row.get("daily_security_pnl_total", "证据不足（来源未提供）")),
            str(row.get("portfolio_daily_pnl", "证据不足（来源未提供）")),
            str(row.get("reconciliation_difference", "证据不足（来源未提供）")),
            "已勾稽"
            if row.get("status") == "reconciled"
            else "证据不足（来源未提供）"
            if row.get("status") == "evidence_insufficient"
            else "不一致",
        ]
        for row in _rows(attribution.get("loss_reconciliation"))
    ]
    robustness = _mapping(analysis.get("robustness"))
    lines = [
        "# 标准策略分析报告",
        "",
        f"分析标识：`{analysis.get('analysis_id', '—')}`",
        f"策略：`{analysis.get('strategy_id', '—')}`",
        "",
        "## 结果包与能力",
        "",
        *_table(["场景", "内容摘要", "清单摘要", "能力"], source_rows),
        "",
        "## 分析配置与版本",
        "",
        *_table(
            ["项目", "值", "摘要"],
            [
                [
                    "分析计划",
                    str(analysis_plan.get("path", "—")),
                    str(analysis_plan.get("sha256", "—")),
                ],
                [
                    "基线配置",
                    str(baseline_config.get("path", "—")),
                    str(baseline_config.get("sha256", "—")),
                ],
                [
                    "分析脚本",
                    str(script.get("entry", "—")),
                    str(script.get("version", "—")),
                ],
                ["公式版本", str(analysis.get("formula_version", "—")), "—"],
                [
                    "分析定义",
                    json.dumps(
                        configuration.get("analyses", {}),
                        ensure_ascii=False,
                        sort_keys=True,
                        separators=(",", ":"),
                    ),
                    "—",
                ],
                [
                    "门槛",
                    json.dumps(
                        configuration.get("thresholds", {}),
                        ensure_ascii=False,
                        sort_keys=True,
                        separators=(",", ":"),
                    ),
                    "—",
                ],
            ],
        ),
        "",
        *_table(["场景", "维度", "参数摘要"], scenario_rows),
        "",
        "## 共同分析结论",
        "",
        f"基线状态：`{baseline.get('status', '—')}`；"
        f"原因：{', '.join(str(reason) for reason in baseline.get('reasons', [])) or '—'}。"
        f"证据矩阵：通过 {int(evidence.get('pass', 0))}，"
        f"失败 {int(evidence.get('fail', 0))}，"
        f"证据不足 {int(evidence.get('evidence_insufficient', 0))}。",
        "",
        *_table(["基线指标", "值"], baseline_rows),
        "",
        "### 聚宽原报与覆盖范围",
        *(_table(["场景", "累计收益", "年化收益", "最大回撤幅度", "年化波动"], official_rows)
          if official_rows else ["无聚宽原报。"]),
        *[f"- {key} 缺少 {len(days)} 日，不能给出完整结论。"
          for key, days in analysis.get("coverage_gaps", {}).items() if days],
        "",
        "## 深度归因",
        "",
        f"状态：`{attribution.get('status', '—')}`；"
        f"方法：{attribution.get('method', '—')}；"
        f"原因：{attribution.get('reason', '—')}。",
        "",
        f"### 亏损事件（共 {len(loss_events)} 条，展示前 {min(10, len(loss_events))} 条）",
        "",
        *_table(["标的", "日期", "单标的盈亏", "事件", "来源原因"], loss_rows),
        "",
        "### 执行与止损证据",
        "",
        *_table(
            ["标的", "入场证据", "止损线", "前一交易日信号", "实际成交价", "止损失败损失"],
            loss_evidence_rows,
        ),
        "",
        "### 日级勾稽",
        "",
        *_table(
            ["日期", "单标的盈亏合计", "组合日盈亏", "差额", "状态"],
            reconciliation_rows,
        ),
        "",
        "## 稳健性分析",
        "",
    ]
    for title, key in (
        ("时期与滚动窗口", "periods"),
        ("资产删除", "asset_deletions"),
        ("成本与执行", "cost_execution"),
        ("区块抽样", "bootstrap"),
        ("历史压力", "historical_stress"),
        ("持仓冲击", "position_shocks"),
        ("CVaR（条件风险价值）", "cvar"),
    ):
        if key == "asset_deletions" and robustness.get("asset_deletion_status") == "not_applicable":
            lines.extend([f"### {title}", "", "单基金不适用。", ""])
            continue
        lines.extend([f"### {title}", "", _count_status(robustness.get(key)), ""])
    lines.extend(
        [
            "## 逐项证据矩阵",
            "",
            *_table(
                ["维度", "场景", "状态", "原因", "输入摘要"], evidence_rows
            ),
            "",
            "## 人工确认",
            "",
            f"建议：`{recommendation.get('decision', 'revise_before_joinquant')}`。"
            "本报告只读取显式提供的标准结果包；不得修改结果包或启动任何研究、"
            "回测、模拟交易、提交或同步操作。",
            "",
        ]
    )
    if "matrix" in analysis:
        lines.extend(_allocation_lines(analysis["matrix"]))
    if "accounts" in analysis.get("validation", {}):
        lines.extend(_allocation_lines(analysis["validation"]))
    if "single_asset" in analysis:
        single = analysis["single_asset"]
        lines.extend(["## 完整持仓与集中度", ""])
        if "security" in single:
            lines.append(f"{single['security']} · {single['group']} · {single['start']} 至 {single['end']}。")
        if single.get("reference"):
            lines.append(f"持有对照结果包内容摘要 `{single['reference']['input']}`。")
        if "group" in single and single["group"] != "G00":
            if single.get("reference"):
                difference = single["reference"]["difference"] * 100
                lines.append(f"与同基金同期持有相比，累计收益相差 {difference:+.2f} 个百分点。")
            else:
                lines.append("缺少同基金同期持有对照，不能判通过。")
        if analysis["robustness"].get("complete_position_shocks") is False:
            lines.append("持仓冲击诊断不完整，不计入硬条件。")
        if "validation" in analysis:
            validation = analysis["validation"]
            mode = "延续持仓" if validation["phase"] == "carry" else "独立起步"
            lines.append(f"{mode}验证，仅统计 {validation['start']} 至 {validation['end']}。")
            lines.append(f"实验期结果摘要 `{validation['prior_sha256']}`。")

        def percent(value):
            return "无法计算" if value is None else f"{value:.2%}"

        def describe(item):
            if isinstance(item, str):
                return item
            return (f"{item['start']} 至 {item['end']}，净额 {item['net']:.2f} 元，"
                    f"占期初 {percent(item['contribution'])}")

        if single["status"] == "complete":
            lines.append(f"完整持仓 {single['complete']} 轮，胜率 {percent(single['win_rate'])}，"
                         f"平均仓位 {percent(single['exposure'])}。")
            if "stop_events" not in single:
                lines.append("止损明细证据不足。")
            for event in single.get("stop_events", []):
                if "loss_below_stop" in event:
                    source = "成交" if event["basis"] == "fill" else "卖出受阻，按收盘估值"
                    lines.append(f"- {event['day']} {source}，低于保护价的损失 {event['loss_below_stop']:.2f} 元。")
                else:
                    lines.append(f"- {event['day']} 止损证据不足。")
            for item in single["rounds"]:
                lines.append(f"- {describe(item)}，持有 {item['days']} 天，"
                             f"最大浮盈 {item['peak']:.2f} 元，回吐 {item['giveback']:.2f} 元。")
                lines.extend(_round_details(item))
            if single.get("cross_boundary"):
                lines.append("跨期持仓只计本期变化，单列不计胜率。" + describe(single["cross_boundary"]))
                lines.extend(_round_details(single["cross_boundary"]))
            if single["unclosed"]:
                lines.append("未平仓只计入账户收益。" + describe(single["unclosed"]))
                lines.extend(_round_details(single["unclosed"]))
        else:
            lines.append("逐日交易证据不足，保留收益和分期统计。")
        lines.append("以下各项均从原始结果独立剔除。")
        rows = []
        for key, item in single["exclusions"].items():
            data = item.get("metrics", {})
            label = {"year_1": "最佳一年", "year_2": "最佳两年", "month_1": "最佳一个月",
                     "month_3": "最佳三个月", "fixed_2025": "固定去掉2025年",
                     "round_1": "最佳一轮", "round_3": "最佳三轮"}[key]
            if not data:
                label += "（不适用）" if item["status"] == "not_applicable" else "（样本不足）"
            excluded = "、".join(map(describe, item.get("removed", [])))
            positive = ("是" if item.get("positive") else "否") if data else "—"
            ratio = data.get("calmar")
            rows.append([label, excluded, str(item.get("days", "—")), percent(data.get("cumulative_return")),
                         percent(data.get("cagr")), percent(data.get("max_drawdown")),
                         "—" if ratio is None else f"{ratio:.2f}", positive])
        lines.extend(["", *_table(["剔除项", "剔除对象", "剩余天数", "收益", "年化",
                                    "最大回撤", "年化与回撤比", "仍盈利"], rows), ""])
    return "\n".join(lines)


def _validated_workspace(
    repository: Path, workspace: Path
) -> tuple[Path, dict[str, Any]]:
    root = Path(repository).resolve()
    output = Path(workspace).resolve()
    if output.parent != root / ".local" / "standard-strategy-analysis":
        raise ValueError("workspace must be inside .local/standard-strategy-analysis")
    analysis = _read_document(
        output / "deterministic-analysis.json", "standard deterministic analysis"
    )
    analysis_id = analysis.get("analysis_id")
    if not isinstance(analysis_id, str) or not analysis_id or output.name != analysis_id:
        raise ValueError("standard-strategy-analysis workspace identity mismatch")
    return output, analysis


def write_standard_analysis_delivery(
    repository: Path, workspace: Path
) -> dict[str, Any]:
    root, analysis = _validated_workspace(repository, workspace)
    analysis_path = root / "deterministic-analysis.json"
    report_path = root / "standard-strategy-analysis-report.md"
    recommendation_path = root / "recommendation.json"
    recommendation = build_standard_recommendation(analysis)
    report = render_standard_analysis_report(analysis, recommendation)
    _atomic_write(report_path, report)
    recommendation["artifacts"] = {
        "deterministic_analysis_sha256": _sha256(analysis_path),
        "report_sha256": _sha256(report_path),
    }
    _write_json(recommendation_path, recommendation)
    return {
        "status": "complete",
        "analysis_id": recommendation["analysis_id"],
        "decision": recommendation["decision"],
        "report": report_path.as_posix(),
        "recommendation": recommendation_path.as_posix(),
        "next_action": recommendation["next_action"],
    }
