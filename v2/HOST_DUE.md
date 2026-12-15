# 实例到期选择

`Host.tick(now, ticks, *, due=None)` 的 `now` 是 UTC 整数秒，也是该市场唯一的决策时隙。省略 `due` 或传 `None` 时调用全部未暂停实例。显式传入 `set` 或 `frozenset` 时，成员必须是已安装的实例名；按安装顺序调用其中未暂停者。调用方应一次传齐该时隙的到期实例。

```python
host.tick(60, quotes60, due={'fast'})
host.tick(120, quotes120, due={'fast'})
host.tick(240, quotes240, due={'fast'})
host.tick(300, quotes300, due=set())
host.tick(360, quotes360, due={'fast', 'slow'})
```

例中 180 未投递，不回补。300 的空集合仍处理市场报价、既有委托成交和账户恢复；成功提交后该时隙已消费，不能再传另一集合补决策。恢复尚未完成时沿用原有 `False` 返回语义。已提交的时隙在原目录重启后仍去重。

暂停或未到期不产生新目标，不改变实例私有状态，也不撤销已有订单或将仓位清零。恢复只影响之后尚未消费的时隙。实例到期选择不替代目标有效期或委托期限；不存储周期、不推算历史到期时间。
