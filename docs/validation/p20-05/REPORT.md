# P20-05：模型维护与预测生命周期

## 实施范围及当前证据

基线为 `a9f03684e77680660bd5839d9c7c7c79f71653ab`。维护协调器、注册表、MaintenanceStore、ResearchHandler、Research Runner 及 deployment owner 是唯一生命周期基础设施。

实现与隔离验收进行中，尚无完成验收结论。

已核查 P20-01/02/03 验收报告及 Qlib v0.9.7 的 RollingGen、Trainer、OnlineManager、RollingStrategy。Qlib 的任务窗口生成与训练/发布分离可作参考；其在线模型记录及信号追加不替代 FactorLab 的实际可用时钟、成熟标签和维护恢复合同。

旧神经检查点的原始训练上下文可能缺少后续版本增加的数据身份；恢复应保留原工件及其证据，不补造原始时间或覆盖旧模型。CPU 重载比较沿用 `rtol=1e-5, atol=1e-7`；如涉及跨设备比较，绝对容差为既有明确声明的 `2e-6`。

## 生产及金融边界

研究侧承担准备、训练、神经模型加载及推断，生产只消费策略确实需要的轻量信号。隔离工程验收不部署新策略，不替换现有生产模型，不改变既有模拟盘授权。

正式金融比较及数据资格属于 P20-R01。历史周期模拟不构成自然时间持续无人值守运行证据。

## 已取得的工程证据

`models` maintenance provider 已连接输入冻结、Research Runner 训练、已训练模型冻结、独立预测、回执、固定 score/zscore/rank 融合、不可覆盖发布与独立 Top-K 消费者。训练身份不包含账户，原检查点重用不重新拟合；推断不能通过新快照延长冻结模型的有效期。

针对 provider、冻结接口、Runner 任务与发布消费者的组合测试：`34 passed in 13.86s`（Python 3.14 研究环境）。测试覆盖两个周期共享训练、重复 tick、多消费者及三种融合；注入式 dispatch 测试不是安装 wheel 的真实 Runner 验收。

原始 CPU seed7 fold0 MLP/GRU 已经通过新 `freeze_trained_model` 接口保存并重载，各比较 39 个原始 scores。冻结前后预测误差均为 0；对原存档最大绝对误差分别为 `7.450580596923828e-9`、`1.4901161193847656e-8`。证据位于 `D:/Code/FactorLab-local/p20-05-checkpoint-replay-v1/freeze_summary.json`。原检查点及原 training result/context 保留；缺失窗口按 fold summary 新声明，原 dataset identity 的 null 保留。该次工件生成早于 recovered 字段增加 training_rows 的小修，保留当次原始证据。

双周期原工件验收输入已由 `tools/validation/p20_05_model_lifecycle.py` 生成。首次中断试运行在 Research Runner 校验安装构建身份时终止：源码环境无 `resources/research-build.json`；尚未达到预定冻结后强制退出点。这不是中断恢复通过的证据。

TODO: 完成绑定提交的研究 wheel 双周期与实际中断恢复、旧维护回归、资源测量、候选选择接入及生产轻量消费边界验收。
