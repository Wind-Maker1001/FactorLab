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

Carry 兼容审计调用 `factorlab.research.prospective_carry.audit_legacy_protocol`，输入原协议根目录，只读核验原观察链，不重新冻结或激活。导出结果前去除私有路径和账号敏感信息。
