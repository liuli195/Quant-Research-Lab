# 迁移前公开命令帮助

### .agents\skills\analyze-quant-robustness\scripts\analyze_quant_robustness.py

```text
usage: analyze_quant_robustness.py [-h] {run,report,metric,compare} ...

Run the read-only standard quant analysis Skill backend

positional arguments:
  {run,report,metric,compare}

options:
  -h, --help            show this help message and exit
```

### .agents\skills\analyze-quant-robustness\scripts\analyze_quant_robustness.py run

```text
usage: analyze_quant_robustness.py run [-h] --repository REPOSITORY --package
                                       PACKAGE --analysis-plan ANALYSIS_PLAN
                                       --benchmark-manifest BENCHMARK_MANIFEST

options:
  -h, --help            show this help message and exit
  --repository REPOSITORY
  --package PACKAGE
  --analysis-plan ANALYSIS_PLAN
  --benchmark-manifest BENCHMARK_MANIFEST
```

### .agents\skills\analyze-quant-robustness\scripts\analyze_quant_robustness.py report

```text
usage: analyze_quant_robustness.py report [-h] --repository REPOSITORY
                                          --workspace WORKSPACE

options:
  -h, --help            show this help message and exit
  --repository REPOSITORY
  --workspace WORKSPACE
```

### .agents\skills\analyze-quant-robustness\scripts\analyze_quant_robustness.py metric

```text
usage: analyze_quant_robustness.py metric [-h] --metric
                                          {contribution,invested,cumulative_return,max_drawdown,annualized_volatility,excess,benchmark_coverage}
                                          [--security SECURITY]
                                          [--benchmark-manifest BENCHMARK_MANIFEST]
                                          [--benchmark {CSI300_CNY_TOTAL_RETURN,NASDAQ100_CNY_TOTAL_RETURN}]
                                          [--intersection] [--by-year]
                                          [--start START] [--end END]
                                          --package PACKAGE [--out OUT]

options:
  -h, --help            show this help message and exit
  --metric {contribution,invested,cumulative_return,max_drawdown,annualized_volatility,excess,benchmark_coverage}
  --security SECURITY
  --benchmark-manifest BENCHMARK_MANIFEST
  --benchmark {CSI300_CNY_TOTAL_RETURN,NASDAQ100_CNY_TOTAL_RETURN}
  --intersection
  --by-year
  --start START
  --end END
  --package PACKAGE
  --out OUT
```

### .agents\skills\analyze-quant-robustness\scripts\analyze_quant_robustness.py compare

```text
usage: analyze_quant_robustness.py compare [-h] --other OTHER --table
                                           {orders,positions,balances,results,signals,performance}
                                           --package PACKAGE [--out OUT]

options:
  -h, --help            show this help message and exit
  --other OTHER
  --table {orders,positions,balances,results,signals,performance}
  --package PACKAGE
  --out OUT
```

### .agents\skills\joinquant-archive-sync\scripts\jq_sync.py

```text
usage: jq_sync.py [-h]
                  {auth,sync-backtest,sync-active-simulations,list-targets,verify,query,export-csv,paid-log,offline,backtest,self-test}
                  ...

positional arguments:
  {auth,sync-backtest,sync-active-simulations,list-targets,verify,query,export-csv,paid-log,offline,backtest,self-test}
    offline             local browser only, replay archive 115
    backtest            独立回测，默认离线，线上须明确授权

options:
  -h, --help            show this help message and exit
```

### .agents\skills\joinquant-archive-sync\scripts\jq_sync.py auth

```text
usage: jq_sync.py auth [-h] [--profile PROFILE] [--headless]
                       [--timeout-seconds TIMEOUT_SECONDS]

options:
  -h, --help            show this help message and exit
  --profile PROFILE
  --headless
  --timeout-seconds TIMEOUT_SECONDS
```

### .agents\skills\joinquant-archive-sync\scripts\jq_sync.py sync-backtest

```text
usage: jq_sync.py sync-backtest [-h] --strategy STRATEGY --target TARGET
                                [--repository REPOSITORY] [--profile PROFILE]
                                [--attribution-path ATTRIBUTION_PATH]
                                [--stage-only STAGE_ONLY]

options:
  -h, --help            show this help message and exit
  --strategy STRATEGY
  --target TARGET
  --repository REPOSITORY
  --profile PROFILE
  --attribution-path ATTRIBUTION_PATH
  --stage-only STAGE_ONLY
```

### .agents\skills\joinquant-archive-sync\scripts\jq_sync.py sync-active-simulations

```text
usage: jq_sync.py sync-active-simulations [-h] [--repository REPOSITORY]
                                          [--profile PROFILE]

options:
  -h, --help            show this help message and exit
  --repository REPOSITORY
  --profile PROFILE
```

### .agents\skills\joinquant-archive-sync\scripts\jq_sync.py list-targets

```text
usage: jq_sync.py list-targets [-h] --strategy STRATEGY [--profile PROFILE]

options:
  -h, --help           show this help message and exit
  --strategy STRATEGY
  --profile PROFILE
```

### .agents\skills\joinquant-archive-sync\scripts\jq_sync.py verify

```text
usage: jq_sync.py verify [-h] (--object OBJECT | --import-file IMPORT_FILE)
                         [--stage-only STAGE_ONLY]

options:
  -h, --help            show this help message and exit
  --object OBJECT
  --import-file IMPORT_FILE
  --stage-only STAGE_ONLY
```

### .agents\skills\joinquant-archive-sync\scripts\jq_sync.py query

```text
usage: jq_sync.py query [-h] --object OBJECT --dataset DATASET [--limit LIMIT]

options:
  -h, --help         show this help message and exit
  --object OBJECT
  --dataset DATASET
  --limit LIMIT
```

### .agents\skills\joinquant-archive-sync\scripts\jq_sync.py export-csv

```text
usage: jq_sync.py export-csv [-h] --object OBJECT --dataset DATASET --fields
                             FIELDS [--start START] [--end END] --destination
                             DESTINATION

options:
  -h, --help            show this help message and exit
  --object OBJECT
  --dataset DATASET
  --fields FIELDS
  --start START
  --end END
  --destination DESTINATION
```

### .agents\skills\joinquant-archive-sync\scripts\jq_sync.py paid-log

```text
usage: jq_sync.py paid-log [-h] {preview,download} ...

positional arguments:
  {preview,download}

options:
  -h, --help          show this help message and exit
```

### .agents\skills\joinquant-archive-sync\scripts\jq_sync.py paid-log preview

```text
usage: jq_sync.py paid-log preview [-h] --object OBJECT --type {normal_log}
                                   --range RANGE [--profile PROFILE]

options:
  -h, --help           show this help message and exit
  --object OBJECT
  --type {normal_log}
  --range RANGE
  --profile PROFILE
```

### .agents\skills\joinquant-archive-sync\scripts\jq_sync.py paid-log download

```text
usage: jq_sync.py paid-log download [-h] --preview-id PREVIEW_ID [--confirm]
                                    --destination DESTINATION
                                    [--profile PROFILE]

options:
  -h, --help            show this help message and exit
  --preview-id PREVIEW_ID
  --confirm
  --destination DESTINATION
  --profile PROFILE
```

### .agents\skills\joinquant-archive-sync\scripts\jq_sync.py offline

```text
usage: jq_sync.py offline [-h] --run RUN [--scenario SCENARIO]
                          [--receipt {sample-115}]
                          [--fault {quota,no-quota,account,simulation,login,fee,layout,editor-drift,save-drift,timeout,unknown,ambiguous,partial,running,failed,receipt-drift}]
                          [--expect EXPECT] [--observed OBSERVED]
                          {prepare,preflight,upload,submit,status,recover,download,verify,coverage}

positional arguments:
  {prepare,preflight,upload,submit,status,recover,download,verify,coverage}

options:
  -h, --help            show this help message and exit
  --run RUN
  --scenario SCENARIO
  --receipt {sample-115}
  --fault {quota,no-quota,account,simulation,login,fee,layout,editor-drift,save-drift,timeout,unknown,ambiguous,partial,running,failed,receipt-drift}
  --expect EXPECT
  --observed OBSERVED
```

### .agents\skills\joinquant-archive-sync\scripts\jq_sync.py backtest

```text
usage: jq_sync.py backtest [-h]
                           {prepare,rehearse,preflight,create,inspect,upload,submit,status,collect}
                           ...

positional arguments:
  {prepare,rehearse,preflight,create,inspect,upload,submit,status,collect}

options:
  -h, --help            show this help message and exit
```

### .agents\skills\joinquant-archive-sync\scripts\jq_sync.py backtest prepare

```text
usage: jq_sync.py backtest prepare [-h] --run RUN --archive ARCHIVE
                                   [--scenario SCENARIO] --study STUDY
                                   --account ACCOUNT

options:
  -h, --help           show this help message and exit
  --run RUN
  --archive ARCHIVE
  --scenario SCENARIO
  --study STUDY
  --account ACCOUNT
```

### .agents\skills\joinquant-archive-sync\scripts\jq_sync.py backtest rehearse

```text
usage: jq_sync.py backtest rehearse [-h] --run RUN

options:
  -h, --help  show this help message and exit
  --run RUN
```

### .agents\skills\joinquant-archive-sync\scripts\jq_sync.py backtest preflight

```text
usage: jq_sync.py backtest preflight [-h] --run RUN --live --account ACCOUNT

options:
  -h, --help         show this help message and exit
  --run RUN
  --live
  --account ACCOUNT
```

### .agents\skills\joinquant-archive-sync\scripts\jq_sync.py backtest create

```text
usage: jq_sync.py backtest create [-h] --run RUN --live --account ACCOUNT

options:
  -h, --help         show this help message and exit
  --run RUN
  --live
  --account ACCOUNT
```

### .agents\skills\joinquant-archive-sync\scripts\jq_sync.py backtest inspect

```text
usage: jq_sync.py backtest inspect [-h] --run RUN --live --account ACCOUNT
                                   --target TARGET

options:
  -h, --help         show this help message and exit
  --run RUN
  --live
  --account ACCOUNT
  --target TARGET
```

### .agents\skills\joinquant-archive-sync\scripts\jq_sync.py backtest upload

```text
usage: jq_sync.py backtest upload [-h] --run RUN --live --account ACCOUNT
                                  --target TARGET

options:
  -h, --help         show this help message and exit
  --run RUN
  --live
  --account ACCOUNT
  --target TARGET
```

### .agents\skills\joinquant-archive-sync\scripts\jq_sync.py backtest submit

```text
usage: jq_sync.py backtest submit [-h] --run RUN --live --account ACCOUNT
                                  --target TARGET

options:
  -h, --help         show this help message and exit
  --run RUN
  --live
  --account ACCOUNT
  --target TARGET
```

### .agents\skills\joinquant-archive-sync\scripts\jq_sync.py backtest status

```text
usage: jq_sync.py backtest status [-h] --run RUN --live --account ACCOUNT
                                  --target TARGET

options:
  -h, --help         show this help message and exit
  --run RUN
  --live
  --account ACCOUNT
  --target TARGET
```

### .agents\skills\joinquant-archive-sync\scripts\jq_sync.py backtest collect

```text
usage: jq_sync.py backtest collect [-h] --run RUN --live --account ACCOUNT
                                   --target TARGET

options:
  -h, --help         show this help message and exit
  --run RUN
  --live
  --account ACCOUNT
  --target TARGET
```

### .agents\skills\joinquant-archive-sync\scripts\jq_sync.py self-test

```text
usage: jq_sync.py self-test [-h] [--repo-root REPO_ROOT]

options:
  -h, --help            show this help message and exit
  --repo-root REPO_ROOT
```

### .agents\skills\joinquant-docs-sync\scripts\jq_docs_sync.py

```text
usage: jq_docs_sync.py [-h] {preview,sync,verify,self-test} ...

positional arguments:
  {preview,sync,verify,self-test}

options:
  -h, --help            show this help message and exit
```

### .agents\skills\joinquant-docs-sync\scripts\jq_docs_sync.py preview

```text
usage: jq_docs_sync.py preview [-h] [--sources SOURCES] [--output OUTPUT]
                               [--html-dir HTML_DIR]

options:
  -h, --help           show this help message and exit
  --sources SOURCES
  --output OUTPUT
  --html-dir HTML_DIR
```

### .agents\skills\joinquant-docs-sync\scripts\jq_docs_sync.py sync

```text
usage: jq_docs_sync.py sync [-h] [--sources SOURCES] [--output OUTPUT]
                            [--html-dir HTML_DIR]

options:
  -h, --help           show this help message and exit
  --sources SOURCES
  --output OUTPUT
  --html-dir HTML_DIR
```

### .agents\skills\joinquant-docs-sync\scripts\jq_docs_sync.py verify

```text
usage: jq_docs_sync.py verify [-h] [--sources SOURCES] [--output OUTPUT]

options:
  -h, --help         show this help message and exit
  --sources SOURCES
  --output OUTPUT
```

### .agents\skills\joinquant-docs-sync\scripts\jq_docs_sync.py self-test

```text
usage: jq_docs_sync.py self-test [-h]

options:
  -h, --help  show this help message and exit
```

### scripts\research\local_quant_research\cli.py

```text
usage: cli.py [-h] {run,promote,study,expand,history,verify,read,deliver} ...

Run local quantitative research

positional arguments:
  {run,promote,study,expand,history,verify,read,deliver}

options:
  -h, --help            show this help message and exit
```

### scripts\research\local_quant_research\cli.py run

```text
usage: cli.py run [-h] --config CONFIG

options:
  -h, --help       show this help message and exit
  --config CONFIG
```

### scripts\research\local_quant_research\cli.py promote

```text
usage: cli.py promote [-h] --strategy-id STRATEGY_ID --run-id RUN_ID
                      --analysis-id ANALYSIS_ID

options:
  -h, --help            show this help message and exit
  --strategy-id STRATEGY_ID
  --run-id RUN_ID
  --analysis-id ANALYSIS_ID
```

### scripts\research\local_quant_research\cli.py study

```text
usage: cli.py study [-h] [--id ID] [--text TEXT] [--author AUTHOR]
                    [--scope SCOPE] [--revises REVISES] [--strategy STRATEGY]
                    [--run-id RUN_ID] [--evidence EVIDENCE]
                    [--package PACKAGE] [--archive ARCHIVE]
                    [--include INCLUDE]
                    {question,link,show,find,note,review,archive}

positional arguments:
  {question,link,show,find,note,review,archive}

options:
  -h, --help            show this help message and exit
  --id ID
  --text TEXT
  --author AUTHOR
  --scope SCOPE
  --revises REVISES
  --strategy STRATEGY
  --run-id RUN_ID
  --evidence EVIDENCE
  --package PACKAGE
  --archive ARCHIVE
  --include INCLUDE
```

### scripts\research\local_quant_research\cli.py expand

```text
usage: cli.py expand [-h] --baseline BASELINE --axis AXIS [--product]
                     [--select SELECT] [--out OUT]

options:
  -h, --help           show this help message and exit
  --baseline BASELINE
  --axis AXIS          field=[1,2] or field=1:2:1
  --product
  --select SELECT
  --out OUT
```

### scripts\research\local_quant_research\cli.py history

```text
usage: cli.py history [-h] --config CONFIG [--package PACKAGE]

options:
  -h, --help         show this help message and exit
  --config CONFIG
  --package PACKAGE
```

### scripts\research\local_quant_research\cli.py verify

```text
usage: cli.py verify [-h] --source SOURCE [--snapshot SNAPSHOT]

options:
  -h, --help           show this help message and exit
  --source SOURCE
  --snapshot SNAPSHOT
```

### scripts\research\local_quant_research\cli.py read

```text
usage: cli.py read [-h] --source SOURCE [--snapshot SNAPSHOT] --table
                   {results,balances,orders,positions} [--limit LIMIT]
                   [--offset OFFSET]

options:
  -h, --help            show this help message and exit
  --source SOURCE
  --snapshot SNAPSHOT
  --table {results,balances,orders,positions}
  --limit LIMIT
  --offset OFFSET
```

### scripts\research\local_quant_research\cli.py deliver

```text
usage: cli.py deliver [-h] --source SOURCE [--snapshot SNAPSHOT]
                      [--execution EXECUTION] [--config CONFIG] --out OUT

options:
  -h, --help            show this help message and exit
  --source SOURCE
  --snapshot SNAPSHOT
  --execution EXECUTION
  --config CONFIG
  --out OUT
```

### scripts\research\market_data\cli.py

```text
usage: cli.py [-h] {audit,coverage} ...

共享行情中心维护工具

positional arguments:
  {audit,coverage}
    audit           只读校验全部行情批次和快照
    coverage        按明确场景检查行情和必需字段

options:
  -h, --help        show this help message and exit
```

### scripts\research\market_data\cli.py audit

```text
usage: cli.py audit [-h] --root ROOT

options:
  -h, --help   show this help message and exit
  --root ROOT  行情中心根目录
```

### scripts\research\market_data\cli.py coverage

```text
usage: cli.py coverage [-h] --root ROOT --config CONFIG [--calendar CALENDAR]

options:
  -h, --help           show this help message and exit
  --root ROOT
  --config CONFIG
  --calendar CALENDAR  交易日列表，缺省按快照中已观察日期检查
```
