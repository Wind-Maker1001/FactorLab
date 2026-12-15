# USD-M 持仓量观测

Framework 的 `fl2.partitions.read` 支持固定旧版清单中的 `资产/open_interest/YYYY-MM` Parquet 分区，核验内容摘要、证券身份、月份、单位和 `BINANCE_VISION_USDM_METRICS` 来源。旧版 `available_at` 是记录的首次获取证据，不等于供应商披露；不生成 `disclosed_at`。可用 `updates.local` 将指定旧版月份转换为增量批次。仅持仓量的月份不要求存在小时线或结算分区。

新录制正文为 UTF-8 JSON 数组文本，传给 `updates.recorded_page(asset, 'open_interest', start, end, response, complete=True, received_at=..., calendar=...)`。每行包含整数 UTC 毫秒 `observation_time`、基础资产量 `open_interest` 和 USDT 名义量 `open_interest_notional`，缺值显式用 null。可传 `symbol`、`available_at`、`disclosed_at`、`revision`。未提供可用时间则未知，不从接收或观测时刻补造。使用 `updates.update` 发布，`verify_responses` 回查原文及规范化事实，`history.query` 按截止选择修订。

`calendar` 是请求区间 `[start,end)` 内显式、递增、唯一的期望采样毫秒列表。分页只登记已覆盖部分。按资产和 UTC 月累积期望点，`gaps` 报告未出现观测记录的期望点；无日历不从间距推断缺格，不生成虚拟观测。补录可消除缺格。记录存在但数值为空、可用时间未知或迟到由 `projects.availability_audit` 分别汇总，不等同于缺格。

`test_open_interest.py` 属 Framework 测试，`test_oi_audit.py` 属 Research 外置专项测试。前者需 PyArrow；后者通过已发布版本调用 Research 的可用时间审计，Framework 不依赖 Research。
