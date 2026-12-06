# 已合并配置接口的研究适配缺口

固定版本：主线`092d6b450923be96c7818337af0ac2be53adec2c`。本研究不修改接口，以下独立记录供后续有明确需求时处理。

## 每日调资

位置：`src/factorlab/research/cross_strategy/study.py:39–41`。

最小复现：

```python
from factorlab.research.cross_strategy.study import AllocationProtocol
AllocationProtocol(rebalance_every=1)
# ValueError: rebalance_every must be an integer >= 2
```

同一循环校验lookback、rebalance_every、periods_per_year、bootstrap_paths都至少为2，从而拒绝经济上可定义的每日调资。它直接阻止本轮每日/每周/每月比较，但不改变原126/21结果。

## 统一评价起点

位置：同文件`replay_allocations`，按可用历史数量满足`protocol.lookback`时开始生成账户路径，没有独立于估计窗的评价起点。直接运行63/126/252会产生不同日期与资本路径；仅在输出末端截取共同日期也会继承不同预热收益和持仓，不是本轮共同初始账户合同。

研究处理：只在本目录专用脚本中以共同row252重新初始化账户，逐次调用现有正式优化器，沿用真实建模可用时间及原调资成本会计方程。没有伪造历史availability、修改冻结协议对象、增设通用优化器或修改生产接口。每日调资及所有其他臂使用同一研究循环，保持金融合同可比。正式接口缺口保留，不把研究脚本视为已修复接口。
