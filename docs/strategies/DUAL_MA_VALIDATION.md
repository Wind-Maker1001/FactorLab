# 双均线软件兼容性验证

2026-11-04 的记录覆盖独立双均线实现、账本、报告和 CLI。新增软件合同在 Python 3.14.0 和 3.13.9 上各通过 49 项检查；当时选择的 core 与 financial-gates 套件分别通过 455 项和 129 项。历史定向检查记录为 4 项通过、1 项失败和 1 项收集错误，对应缺少原 Git 对象与可信工作流。完整 Legacy 回归未完成。中国石油 2018 年真实回测保持 BLOCKED / NOT_RUN。

[退役 CI 资料归档](../validation/history/README.md#retired-ci) 保存完整报告及旧失败矩阵，原路径分别为 `docs/strategies/DUAL_MA_VALIDATION.md` 和 `docs/ci/CI_BASELINE_FAILURE_MATRIX.csv`。
现行行为和复现命令见 [策略指南](DUAL_MA.md)，真实数据限制见 [数据报告](DUAL_MA_2018_DATA_STATUS.md)。
