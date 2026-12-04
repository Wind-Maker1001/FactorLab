# P20-05：模型维护与预测生命周期

## 实施范围及当前证据

基线为 `a9f03684e77680660bd5839d9c7c7c79f71653ab`。维护协调器、注册表、MaintenanceStore、ResearchHandler、Research Runner 及 deployment owner 是唯一生命周期基础设施。

生命周期实现及隔离工程验收完成：安装版 wheel 的两个历史周期、实际中断恢复、原神经工件重载、固定融合及共享消费者通过。该结论不代表生产部署或金融准入。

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

## 安装 wheel 的实际双周期恢复

复核后研究 wheel 绑定提交 `86ca6172b1185f36d697ee413a76588a5566f1f9`，验收目录为 `D:/Code/FactorLab-local/p20-05-lifecycle-v5`，精简原始结果见 [evidence.json](evidence.json)。实际在冻结工件已落盘、维护状态未提交的位置 `os._exit(77)`，随后新进程恢复；两个周期全部节点成功。恢复 tick 为 `31.76694s`，重复 tick 为 `0.010332s`，前后 job identity 集合相同。14 个实际 worker 均仅一个 attempt：2 次不同窗口 Ridge 训练、6 次推断、6 次固定融合。两个原神经检查点均通过重用路径、无训练 worker，两个周期各共享一个冻结模型；4 次独立消费者构建共享 2 个发布结果。

本次 bundle 各重载 39 scores，对原存档 MLP/GRU 最大绝对误差均为 `1.4901161193847656e-8`。仍符合既定 CPU 容差，不构成新金融比较。

14 个 worker 累计阶段 CPU 为 `13.65625s`，最大进程生命周期峰值工作集 `668319744 bytes`。该内存数为进程生命周期高水位，不是阶段新增分配，也不是并发进程总峰值。实际模型设备均为 CPU，CUDA 分配为 0。汇总时输出目录逻辑大小 `17309952 bytes`（逐路径求和，重复计入硬链接，不是物理占用）。研究 worker 的开销进一步支持研究端计算、生产轻量消费的分界；不能据此推断共享 1 GiB 生产实例可运行研究栈。

复核修复后的最终组合回归：`236 passed in 130.29s`，覆盖 V179/V182 等价性、Research Runner、注册任务、bundle 及生命周期。此前相关组合回归为 `59 passed in 17.06s`，包括原 Ridge、数据准备、共享协调器、ResearchHandler、新冻结及生命周期合同。首次 Ridge 回归缺少 exchange-calendars，安装既有声明依赖后通过。实际 Runner 验收还发现并修复模型任务误用 Monte Carlo dependency extras、预测资格误传 Tracker 实验准入两项集成问题；原历史资格未提升。

bundle v2/v3、神经 bundle、训练预测集成及注册研究合同补充回归：`50 passed in 24.56s`。较早补充组合为 150 passed、1 failed；失败是新 model_lifecycle 注册项的通用测试夹具未声明必需 stage，已补齐合法定义并随本组通过。

轻量发布已通过隔离子进程验收：禁止导入 torch、numpy、pandas、sklearn、lightgbm、xgboost，仍可完成发布与外部工件恢复。该证据仅覆盖发布入口；Top-K 构建仍在研究端，不意味着生产策略激活。

复核发现并修复源快照写入：所有 Runner 输入在 operation-local submission 准备硬链接，生成定义及 manifest 不写源目录；测试拦截源目录写入并核对原文件集合与内容不变。上述最终 wheel 的双周期及实际中断恢复已覆盖该修复。源及 job 目录必须同一文件系统。

FactorScore 使用显式 `kind="factor_score"` 初始化节点，不启动训练 worker，也不伪造 TrainingResult；测试将 fit/train 替换为必然失败，两个周期仅执行 infer/infer，验证无训练调用。
