# 复现

研究端安装由固定提交构建的 wheel 及其 research 依赖。验收脚本本身从同一源码版本调用；Runner 子进程核对安装包提交。所有输出使用新目录，保留失败验收，不修改既有合同或状态库。

```sh
python -I tools/research/build_research_wheel.py --commit "$COMMIT" --output "$WHEEL_OUTPUT"
python -m pip install --no-deps --force-reinstall "$WHEEL"
python -I tools/validation/p21_05_prospective_research.py --action prepare \
  --source "$ORIGINAL_LIFECYCLE" --protocol "$CONTRACT_MANIFEST" \
  --commit "$COMMIT" --output "$OUTPUT"
python -I tools/validation/p21_05_prospective_research.py --action interrupt --output "$OUTPUT"
```

发布中断应退出 77。随后使用新进程：

```sh
python -I tools/validation/p21_05_prospective_research.py --action tick --output "$OUTPUT" --report immature-tick
python -I tools/validation/p21_05_prospective_research.py --action interrupt \
  --interrupt-handler prospective_mature --output "$OUTPUT" --now "$MATURE_ENGINEERING_TIME"
python -I tools/validation/p21_05_prospective_research.py --action tick --output "$OUTPUT" --now "$MATURE_ENGINEERING_TIME"
python -I tools/validation/p21_05_prospective_research.py --action tick --output "$OUTPUT" --now "$MATURE_ENGINEERING_TIME" --report repeated-tick
python -I tools/validation/p21_05_prospective_research.py --action summarize --output "$OUTPUT"
```

评价中断也应退出 77。`MATURE_ENGINEERING_TIME` 取准备阶段的 `source-evidence.json:mature_tick_at`；它仅用于历史工程验收，不能传作自然时间金融证据。原始训练目录须包含两个周期唯一的 Ridge 训练 submission、checkpoint 及 training 收据。合同 manifest 的 `contracts` 将周期映射到相对合同路径；每份合同绑定该周期真实训练 checkpoint，而非旧推断模板中的工件身份。冻结的 `evaluation.prediction_arguments` 必须与维护配置完全一致。

实际自然时间执行不得使用上述工程成熟时钟。自然增量通过原 P21-01 采集入口发布不可变版本；推断消费的版本、分区身份及来源可用时间必须显式绑定。标签退出和实际可用时间未知时，保留等待。

## 已发布预测的成熟队列

使用安装包的既有 `factorlab.experiments.maintenance_cli` 入口，外层配置为：

```json
{
  "provider": "prospective",
  "resources": {"cpu": 1, "memory_mb": 256, "workers": 1},
  "configuration": {
    "id": "natural-maturity",
    "version": "1",
    "start": "2026-12-06T00:00:00Z",
    "publication_root": "published",
    "periods": [{"period": "2026-12-04", "due_at": "2026-12-06T00:00:00Z", "knowledge_cutoff": "2026-12-06T00:00:00Z"}],
    "models": {}, "ensembles": {}, "consumers": {},
    "node_resources": {"cpu": 1, "memory_mb": 128},
    "retry": {"attempts": 3, "backoff_seconds": 1},
    "observed_predictions": {"ridge": {"2026-12-04": {}}},
    "observation": {"ridge": {"protocol_path": "contract.json", "labels": {"2026-12-04": "pending-labels.parquet"}, "evaluation": {}}}
  }
}
```

将 `observed_predictions.ridge` 的周期绑定替换为原发布返回的完整对象，包括 `publication_path`、`publication_sha256`、`prediction_sha256`、`receipt_path` 和 `receipt_id`；将 `evaluation` 替换为合同中的 `evaluation.prediction_arguments`。时间取实际合同的激活和来源截止时间，路径使用研究端绝对路径。该接入节点不复制或重新发布预测，审计文件或回执变更会阻塞。运行：

```sh
python -m factorlab.experiments.maintenance_cli tick --config "$CONFIG" --store "$STORE" --output "$JOBS"
python -m factorlab.experiments.maintenance_cli status --config "$CONFIG" --store "$STORE" --output "$JOBS"
```

同一配置及状态库可由现有维护调用方再次执行有限 tick；未成熟评价保持等待，已成功接入不重复执行。不启动独立后台服务。真实标签必须携带 `date,symbol,label,label_exit,available_at`；退出和取得均成熟后方可评价。来源修订保留旧标签文件，并用新配置版本绑定新 vintage，不能覆盖已冻结评价输入。

真实标签来源到达后，用以下有界入口生成新标签 vintage 和下一版维护配置：

```sh
python -I tools/validation/p21_05_natural_labels.py \
  --source "$NEW_ACTUAL_US23_SOURCE" --contract "$CONTRACT" \
  --maintenance-config "$CONFIG" --output "$NEW_LABEL_VINTAGE"
python -m factorlab.experiments.maintenance_cli tick \
  --config "$NEW_LABEL_VINTAGE/maintenance.json" --store "$STORE" --output "$JOBS"
```

该入口需要原研究依赖及 `maintenance-ridge` 的交易所日历依赖；复用原标准研究来源加载与标签计算，不训练模型或重算预测。它要求每个标的真实取得时间不早于合同退出、不得晚于当前真实时刻，完整包含原信号/入场/退出三个交易日，且日历开盘严格匹配合同。标签沿用原调整开盘收益及横截面总体标准化；不将原始收益替代模型训练标签。原文件哈希、新来源收据、实际可用时间和合同哈希形成新 vintage；新配置版本绑定该 vintage，旧配置与等待记录保留。

Carry 兼容审计调用 `factorlab.research.prospective_carry.audit_legacy_protocol`，输入原协议根目录，只读核验原观察链，不重新冻结或激活。导出结果前去除私有路径和账号敏感信息。
