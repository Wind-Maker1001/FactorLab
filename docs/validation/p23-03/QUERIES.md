# P23-03 历史查询

登记完成后，以下命令使用同一安装态 `factorlab-research`。`$CATALOG` 是使用者的本地派生 SQLite 路径；来源 ID 与验收脚本登记一致。完整原始 JSON 保留在本地 `acceptance/private/`，不发布其中的机器 locator。

```sh
factorlab-research results --catalog "$CATALOG" --filter 'store_id="p19-report"' --json
factorlab-research results --catalog "$CATALOG" --filter 'store_id="p20-report"' --json
factorlab-research results --catalog "$CATALOG" --filter 'status="FAILED"' --json
factorlab-research results --catalog "$CATALOG" --filter 'store_id="p21-natural"' --json
factorlab-research results --catalog "$CATALOG" --filter 'text="DATA_LIMITED"' --json
```

历史全量有界查询（limit=1000）实际返回 210 条记录，其中有 1 个失败 Run，P21 natural 中有 2 个结构化 WAITING 状态。报告查询各返回一条原生报告记录：

- `p19-report` → [P19 报告](../p19-r01/REPORT.md)：`NO_QUALIFIED_CANDIDATE`，不能将历史复用认作新样本外证据。
- `p20-report` → [P20 报告](../p20-r01/REPORT.md)：`FINANCIAL_DATA_LIMITED`，预测维度增加未持续改善结果，组合并非单调更好；不形成合格的金融净收益结论。
- `p21-report` → [P21 报告](../p21-05/REPORT.md)：前瞻成熟与等待自然时间的原有证据。
- `p22-report` → [P22 报告](../p22-r01/REPORT.md)：原有联合验收证据。

报告是可检索的原始文本证据，不补造 Tracker Run 或结构化金融资格。查询 JSON 中的 `reference`、`evidence` 给出原生记录和摘要校验引用。

对全量查询中首组跨 Store 同 Run ID，验收分别调用两次 `result`，返回不同 Store-qualified 引用；实际共有 20 组此类碰撞。脚本从查询返回的引用构建比较命令，避免硬编码本地历史 ID：

```sh
factorlab-research compare --catalog "$CATALOG" --run-ref "$STORE_A:$RUN" --run-ref "$STORE_B:$RUN" --json
factorlab-research reuse --catalog "$CATALOG" --run-ref "$STORE_A:$RUN" --run-ref "$STORE_B:$RUN" --json
```

固定提交 `1bf9c73594193e9fcf00e4c7a9a30f1e23a8ce3e` 的实际比较返回 `comparable:false`，issues 为 `/sample_hash` 与 `/evaluation` 的 `UNKNOWN_COMPARISON_IDENTITY`，未排名。该历史对的复用评估返回 `NOT_IDENTICAL`，差异包含代码提交、执行参数及输出身份，并同时保留执行证据不足、缺少执行绑定及输出校验等证据缺口。

工程夹具的可比对照与不可比对照分别成功返回 true/false。它们不增加金融样本数；正向 `PROVEN_IDENTICAL` 由具备明确执行、样本、协议和输出证明的单元夹具验证，不用于提升历史记录资格。
