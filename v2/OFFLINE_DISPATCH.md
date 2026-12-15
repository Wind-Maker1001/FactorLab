# 离线多市场时隙分派

将 `offline_dispatch.py` 与 `offline_soak.py` 放在同一工具目录，使用已有 `fl2`、`fl2policies` 和工具目录导入路径。调用方管理各 `fl2.host.Host` 的目录及生命周期。只向离线模拟交易所提供合成行情。

```python
result = await dispatch(
    hosts, start=60, slots=9, interval=60,
    due={'stock': [120, 180, 240, 420, 480], 'perp': range(60, 600, 60)},
    quotes=synthetic_quotes, clock=clock, until=advance_to,
)
```

`start`、`interval` 是整数秒，逻辑时隙为 `start + i * interval`，`0 ≤ i < slots`。`due` 按市场明确列出严格递增的到期时刻；空序列表示全程休市。股票示例为两个半开时段 [120,300)、[420,540)，永续每格到期。目标 `expires_at` 仍由各策略独立设置，不改变交易所订单有效期。

`clock()` 返回单调秒数，异步 `until(deadline)` 推进到绝对时刻。沿用 `offline_soak._schedule`，跳过错过的时隙，不补跑。仅在当前到期市场调用同步 `quotes(asset, now)`，返回 Host 行情映射。休市不取价、不调用 Host。到期先检查账户控制：停机或熔断分别记为 `stopped` 或 `halted`，不取价、不调用 `Host.tick`，不影响其他市场。运行中账户到期缺报价是输入错误，不沿用旧行情。

`events` 记录时间、跳过格数、迟到秒数和各到期市场状态；`skipped_tail` 为末尾错过的格数。行情源抛出的 `ConnectionError` 记为 `feed_disconnected`，不推进该市场。模拟交易所断连时 `Host.tick` 仍可在交易所侧处理旧单，离线账户暂停决策，记为 `disconnected`。丢失回执且账本有 `UNKNOWN` 时记为 `unknown`，由 Host 恢复时对账。其他市场继续分派。策略异常向调用方传播。正常决策为 `decided`，在线但未新决策为 `no_decision`。

重启使用原目录重新打开 Host，允许从上次时隙开始，依靠持久化决策时间去重。分派器不维护第二套账户或恢复游标。测试使用临时 SQLite、虚拟时钟和合成成交，运行 `python -B -m unittest -v test_offline_dispatch`。

可选 `instance_due` 按市场和 UTC 秒指定实例，例如 `instance_due={'stock': {120: {'fast'}, 180: set()}}`（股票仅这两槽到期）。指定市场必须完整覆盖其 `due`，集合可用 `set` 或 `frozenset`。账户运行时，空集合或全部实例暂停仍推进撮合并消耗时隙，不调用策略；未指定的市场沿用全部未暂停实例。跳过的时隙不补调。

可选 `forecasts(asset, now)` 在到期市场通过账户控制并取得报价后提供当前时隙的发布窗口或 `None`。Host 按实例绑定选择预测；当有实例缺少所需预测时，事件的 `unavailable` 按市场和实例记录本次原因。跳过的时隙不补取预测。
