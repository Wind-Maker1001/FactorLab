# 已安装研究 workload

研究调度端通过 Python distribution 的 `factorlab.workloads` entry-point 加载受信 workload。entry-point 指向无参数 provider，返回 `{任务名: Workload}`。只能安装经授权的研究包；提交 manifest 不能指定 Python 导入路径。执行交易的策略包环境不需要安装这些 provider。

`factorlab.experiments.workload_registry.Workload` 的 API：

- `parameters`、`defaults`、`validate_parameters(parameters)`：参数白名单、默认值及语义验证。
- `input_contract(parameters)`：返回现有 `required/allowed/additional_pattern/minimum_count` 输入合同。
- `validate_inputs(inputs)`：检查已经公共路径验证并解析为 Path 的输入。
- `admit(parameters, inputs)`：返回现有资源参数映射，CPU workload 包括 `estimated_host_bytes`，可声明 `workers`。公共资源准入仍执行任务预算、可用内存和 CPU 需求约束。
- `execute(parameters, inputs, output, commit)`：执行并返回 report；公共 worker 写入运行时间及 report.json，沿用 Batch 回执、恢复与声明输出机制。
- `requirements`：worker 必须满足的 `distribution==version` 身份；版本写入 environment 回执。研究端预先安装相同 provider 分发包。
- `public_extras`：worker 对公共可选依赖的检查范围。
- `devices`：实际支持的执行位置。本轮外部 workload 消费者使用 CPU，本地 Batch/Dispatch 复用已安装研究环境，不把研究包安装到交易执行端。
- `comparison_capability`：现有比较合同能力标识，默认 UNSUPPORTED。
- `description`：发现接口的项目说明。

任务名与公共任务或其他 provider 重名时拒绝加载。部署成果通过现有闭合 V2 StrategyPackage 交付，不以 workload provider 作为策略执行插件。
