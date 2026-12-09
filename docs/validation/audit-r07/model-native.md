# 模型与原生计算合同

依据 R00 `REVIEWED-FINDINGS.json` 的 AUD-A-028、029、031、032 独立复核结论，只处理已确认窄项。原始标题不是历史影响证据。

## A028：目标与账户等价域

NativeV69 与 Tier-2 V69 的目标比较要求相同资产顺序、持仓、排除配置、信号输入及有限的有效政策特征。warmup NaN 和被排除资产的缺失可存在，但不能据此扩大有限域等价结论。账户路径另需相同再平衡日期、成交价格、成本、现金和容量规则，以及持仓资产的有效行情。

域外政策保留：NativeV69 保留 pandas 比较行为；V69Planner 对非零持仓缺行情报错。Tier-2 Python/C++ 保留非有限政策特征规则、不可执行订单跳过和非有限收盘价零估值。后者不是缺失行情的经济修复，不能与 Planner 拒绝路径称为账户等价。代码边界和定向测试明确区分上述合同。合成用例先建立非零持仓，再使下一日单资产收盘价缺失，验证数量不变、NAV 仅减少该资产原估值，不推断整个账户 100% 损失。

## A029：不可变发布与身份

Grid CPU 沿用 Tier-2 的内容键目录、临时完整编译和 hardlink 首次发布。竞争发布只捕获 FileExistsError，不替换已加载库。静态 Paper 结果标为 paper，CPU/CUDA 身份不变。64 MiB trace 分批和 unsupported 拒绝未更改。新增 spawn 并发冷启动测试；现有小输入逐步 parity 同时断言 backend 身份。

## A031：MLP 非有限输入

MLP 训练、validation、预测统一使用既有 validate_feature_frame(allow_nan=True)：NaN 是缺失并保留 mask，正负 Inf 拒绝。GRU 显式 mask 合同不变。validation 仍决定最佳 checkpoint，不要求开启 early stopping；最佳 epoch 和 loss history 继续保存。新增正负 Inf 在训练/validation/预测的拒绝与失败原子性测试，并复用含 NaN 的正常训练和 roundtrip。

## A032：Logistic seed

Logistic 默认 random_state=0，显式 options 覆盖，包括整数和 None。sag/saga 测试检查传递后的 estimator 参数；确定 seed 的重复拟合逐值复现。无正则不是本项缺陷，树模型单侧权重兼容未改。

## 定向验证

首次运行 Python 3.14 科研环境中的 test_neural_models.py、test_credit_probability.py、test_grid_batch_simulation.py、test_tier2_indicators.py、test_v69_equivalence.py：45 passed、35 skipped、18 failed。18 个失败均在 Grid CPU 加载时缺 ziglang 分发元数据；torch 缺失使神经测试跳过，原生 Tier-2 和并发编译测试亦因 ziglang 缺失跳过。该结果不是数值差异证据。

随后在独立 Python 3.14 环境补齐项目声明的 torch、ziglang 和科研测试依赖，重新运行上述五个文件：98 passed，102.72 秒，无跳过。包括 CPU 小输入 parity、MLP 训练与 Inf 原子性，以及最后补充的 A028 有限域、warmup、持仓缺 close / 排除资产用例。当时的 Windows spawn 冷发布测试没有同步两个编译进程，允许第二任务在发布完成后直接加载，因此该次通过不能证明发布竞态已执行。首次环境缺依赖结果保留，不将其解释为数值缺陷。

冷发布测试随后将两个 spawn 进程同步在“各自编译完成、尚未 hardlink 发布”的 barrier，两个完整临时产物存在后才允许竞争首次发布；同时断言不同 PID、每进程恰好一次编译及相同加载路径。在补齐依赖的 Python 3.14 环境运行 `python -m pytest tests/research/test_grid_batch_simulation.py::test_concurrent_cold_grid_publication -q`：**1 passed，5.98 秒**。本次结果才覆盖两个已冷编译进程竞争发布，而不是顺序加载已有库。

补验命令：`python -m pytest tests/research/test_neural_models.py tests/research/test_credit_probability.py tests/research/test_grid_batch_simulation.py tests/research/test_tier2_indicators.py tests/research/test_v69_equivalence.py -q`。

## 历史筛选证据

- A028：检查 p10-04/REPORT.md 的既有收据定位信息；未取得某条实际评估路径中非零持仓对应缺 close 的逐日输入/持仓触发证据。R00 明确未证历史 100% 伪回撤，故不宣告成功历史结果受损。逐路径触发筛选与修正金额为 NOT_RUN，需要相同运行的 close、volume、opening、持仓 trace 和政策特征。
- A029：这是启动发布失败与身份标签修正。R00 未确认成功结果数值被污染，不据此重跑全量 CPU/CUDA 历史；旧成功收据保留，标签身份可单独更正。
- A031：复用 audit-r01/historical-impact.json 的 A004 定位信息，以及 p20-05/REPORT.md、evidence.json：存在 CPU seed7 fold0 MLP/GRU 各 39 scores 的 checkpoint 重载记录。这只能定位模型消费者，不能证明训练、validation 或推理输入实际含 Inf。原始入模矩阵的逐值筛选 NOT_RUN；需要对应三分区矩阵及特征顺序，不能以 checkpoint 回放通过代替 Inf 检查。不继承普遍 validation 泄漏结论。
- A032：对 configs 内 YAML/YML/JSON 的 bounded `sag|saga|random_state` 筛选只命中 alpha-discovery 描述中的普通英文子串，未定位 sag/saga solver 配置；不等于所有历史分类运行无触发。实际运行 options 与 estimator 训练收据筛选 NOT_RUN；需要 solver、random_state 及运行身份，只有 sag/saga 未固定 seed 才需复现复核。不宣告树模型历史失败。

以上筛选限于已定位报告、配置与收据：p10-04 报告能证明存在 Tier-2 动态路径消费者，也保留原 V69 provider 缺失及后续隔离重放的不同证据边界，但报告汇总不能重建某日持仓和政策特征。p20-05 的报告及 evidence.json 能确认两项 39 行重载记录，却不包含可逐值检测 Inf 的三分区输入矩阵。A029 没有提供具体失败冷启动的历史 run 身份或旧 Paper 标签结果收据，故不存在可据此计算的收益修正金额。本轮不重跑上述历史研究，不把消费者定位误写为触发确认。
