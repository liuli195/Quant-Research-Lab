# 离线验收记录

基线、快照和输入详见需求表。用技能内本地研究入口，工作区证据在 .local/close。[隔离输入](../../../.local/close/s1.json)从原模拟配置更新快照、代码摘要和版本历史、来源起止。命令参数为 deliver --source joinquant/strategies/strategy-001/simulations/simulation-001 --snapshot 1340fa820a24fd0bea2decf5 --config .local/close/s1.json --out .local/close/green1。随后 verify --source .local/close/green1 和 read --source .local/close/green1 --table results --limit 2。

01 原入口缺收盘失败，曾留半包。修改后交付、核验、读表、同请求复用均返回 0。实际 151 / 151 / 171 / 33，12 月 25 日只留原件，7 月 10 日 8 时 70 万元入金在内。隔离样本模拟发布中断，目标不存在，原位置重试成功。篡改范围、重写表并重算摘要均被拒。原配置冲突返回 2，未留下目标，用匹配配置同位置重试返回 0。第 115 次独立交付、读表均返回 0。此前研究中的两份云端和一份本地结果独立验包均返回 0。旧研究目录只读，原件随包逐份对照清单摘要。

复用核验前后两盘全部文件按路径排序，逐文件摘要清单的摘要均为 1C6C83E0B495854CCE18D2259E7D4E56D466F84EE8BB7EFD7884DEE6F6D32EBF。[前](../../../.local/close/before.txt)、[后](../../../.local/close/after.txt)、[实际命令和退出码](../../../.local/close/checks.txt)限本机审查期间。第 115 次与旧本地包均执行 read --source <结果目录> --table results --limit 1，分别指向 .local/close/cloud115 和主仓 .local/phase2/studies/packages 下以 6c51e0af 开头的包，均返回 0。独立审查后追加冲突尾日、降版和事件文件改指校验。
