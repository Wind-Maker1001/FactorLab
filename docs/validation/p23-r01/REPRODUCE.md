# P23-R01 复现

以下命令在独立研究机器执行，不在生产 VM 上执行。`$PYTHON` 和 `$CLI` 必须来自安装了基线提交固定 Wheel 及既有科研可选依赖的环境；不要通过 `PYTHONPATH=src` 或 editable install 替代安装态。原始市场资产和历史 Tracker 保留在其既有位置。

```sh
COMMIT=9d5eb0852d8645d71fd5e7453adb844f08353f1a
VERSION=d24299b8dd75f0b731db8a20225d3aeee1089e9aa2230e7e82ea3c7017f8ef6a

"$PYTHON" -I tools/research/build_research_wheel.py \
  --repository "$REPOSITORY" --commit "$COMMIT" --output "$NEW_WHEEL_DIRECTORY"

"$CLI" catalog register --catalog "$ASSET_INDEX" --root-id binance-fixed \
  --root-kind version_store --source "$MARKET_ROOT" --data-version "$VERSION" --json
"$CLI" match --catalog "$ASSET_INDEX" --requirements "$REQUIREMENTS" --json
"$CLI" catalog access --catalog "$ASSET_INDEX" \
  --asset-id 'binance-fixed:BTCUSDT%2Fbars_1h%2F2026-10' --json
"$CLI" catalog access --catalog "$ASSET_INDEX" \
  --asset-id 'binance-fixed:ETHUSDT%2Fbars_1h%2F2026-10' --json

"$PYTHON" -I docs/validation/p23-r01/prepare_research.py \
  --market-root "$MARKET_ROOT" --version "$VERSION" \
  --output "$NEW_INPUT" --commit "$COMMIT"
"$CLI" validate --manifest "$NEW_INPUT/manifest.json" --json
"$CLI" plan --manifest "$NEW_INPUT/manifest.json" --json
"$CLI" local --manifest "$NEW_INPUT/manifest.json" --output "$NEW_RUN" --json
"$CLI" status --source "$NEW_RUN" --json
"$CLI" results --tracker "$NEW_RUN/tracker" --limit 20 --json

"$CLI" research-catalog configure --catalog "$RESEARCH_INDEX" --registry "$REGISTRY" --json
"$CLI" research-catalog refresh --catalog "$RESEARCH_INDEX" --json
"$CLI" results --catalog "$RESEARCH_INDEX" --store-id p23-r01 --model cross_strategy --status SUCCEEDED --json
"$CLI" result btc-eth-october-risk --catalog "$RESEARCH_INDEX" --store-id p23-r01 --json
"$CLI" compare --catalog "$RESEARCH_INDEX" \
  --run-ref p21-runner:cross-strategy --run-ref p23-r01:btc-eth-october-risk --json
"$CLI" reuse --catalog "$RESEARCH_INDEX" \
  --run-ref p21-runner:cross-strategy --run-ref p23-r01:btc-eth-october-risk --json
```

`requirements.json`：

```json
{
  "data_type": "bars_1h",
  "symbols": ["BTCUSDT", "ETHUSDT"],
  "fields": ["open_time", "open", "close"],
  "frequency": "1h",
  "start": "2026-10-01T00:00:00Z",
  "end": "2026-11-01T00:00:00Z",
  "end_exclusive": true,
  "version": "d24299b8dd75f0b731db8a20225d3aeee1089e9aa2230e7e82ea3c7017f8ef6a"
}
```

`$REGISTRY` 使用 [Research Catalog 合同](../../research/research-catalog.md) 的显式 roots/sources。`p23-r01` 指向本次唯一正式 `$NEW_RUN/tracker`；`p21-runner` 指向已有 `p21-02-pinned-dispatch-v2/local/tracker`。原始收据仍是权威来源，不手工写入或复制 Run 到其他 Tracker。

跨历史 Run 比较预期拒绝：P21 的安装态 Run 为 synthetic，样本和评价协议不同。本轮金融比较是同一次正式 `cross_strategy` study 内五个方法对共同区间的配对评价，不把不合格的跨库组合强行排名。重复需求先查询已登记的本轮成功 Run，不再次执行 `local`；`reuse` 的证据完整性判定与发现既有 Run 是不同结论。

生产复现仅沿既有证书及运维身份读取正式状态对象、Watcher、Outbox/邮件审计、Timer 注册和既有资源观测。灾备、故障和邮件实验沿用 P23-01 原证据，不执行触发命令。
