# 复现

本轮初始安装身份为 `fbf87018675feabdaa1d480bab740a20edc8cd5c`。下列路径是参数示例；输出使用全新目录，不覆盖既有研究。Wheel 必须由对应固定提交构建，正式研究从源码目录之外的独立环境运行。

```sh
"$BUILD_PYTHON" -I "$REPO/tools/research/build_research_wheel.py" \
  --repository "$REPO" --commit "$COMMIT" --output "$NEW_WHEEL_DIRECTORY"
"$BASE_PYTHON" -I -m venv "$NEW_ENV"
"$NEW_ENV/Scripts/python.exe" -I -m pip install "$WHEEL"
"$NEW_ENV/Scripts/python.exe" -I -c "import factorlab; print(factorlab.__file__)"
"$NEW_ENV/Scripts/factorlab-research.exe" capabilities --json
```

先保留核心无数值依赖的安装结果，再在科研环境安装项目已有 `research`、`research-econometrics`、`research-mcp` extras 及 pytest、packaging、threadpoolctl、exchange-calendars。不得通过其他环境的 `.pth` 绕过 worker 守卫。

## CLI 与联合科研

```sh
"$PY" -I "$REPO/docs/validation/p22-06/acceptance.py" \
  --python "$PY" --commit "$COMMIT" --work "$NEW_CLI_WORK" --output "$NEW_CLI_EVIDENCE"

"$PY" -I "$REPO/docs/validation/p22-r01/prepare_joint.py" \
  --repo "$REPO" --econometrics-source "$RETAINED_P22_03_PREPARED" \
  --output "$NEW_JOINT_INPUT" --commit "$COMMIT"
"$CLI" validate --manifest "$NEW_JOINT_INPUT/manifest.json" --json
"$CLI" local --manifest "$NEW_JOINT_INPUT/manifest.json" --output "$NEW_JOINT_RUN"
"$CLI" results --tracker "$NEW_JOINT_RUN/tracker" --limit 25 --json

"$PY" -I "$REPO/docs/validation/p22-r01/strategy_acceptance.py" \
  --repo "$REPO" --output "$NEW_STRATEGY_RUN" --commit "$COMMIT"
```

代表计量输入消费既有 P22-03 `prepared-v4` 的 definitions 和冻结 parquet，不下载新行情。保留原九项声明家族，代表执行不重算完整家族的校正推断。原始固定 Gate/Bitget/Binance 数据版本、时间窗口及限制见 `../p22-03/PROTOCOL.json` 和 `../p22-03/REPORT.md`。

策略双 worker 脚本复用原短合成 fixture，产生两个有效配置和一个无效声明。脚本 `--collect-only` 仅用于读取已完成结果并导出 SearchEvidence，不执行任务；本轮用它修正导出 role 错误，未重复回放。

## 安装态代表测试

在仓库根执行 pytest，但禁止通过 pythonpath 导入源 factorlab；保留 installed provenance 断言：

```sh
FACTORLAB_ROUND2_WHEEL_COMMIT="$COMMIT" "$PY" -I -m pytest -o pythonpath= \
  tests/research/test_component_installed_runner.py \
  tests/research/test_composed_predictions.py \
  tests/research/test_research_mcp.py tests/research/test_research_service.py -q

"$PY" -I -m pytest -o pythonpath= \
  tests/research/test_datahub.py tests/research/test_alpha_workflow.py \
  tests/research/test_research_data_versions.py tests/research/test_experiment_lifecycle.py \
  tests/trading/test_strategy_pipeline.py tests/trading/test_portfolio_accounting.py \
  tests/trading/test_shared_capital_snapshot.py \
  tests/integrations/test_binance_demo_fill_closed_loop.py \
  tests/integrations/test_alpaca_execution.py tests/integrations/test_tradfi_dispatch.py \
  tests/integrations/test_disaster_recovery.py tests/integrations/test_offsite_backup.py \
  tests/integrations/test_lifecycle_checkpoint_recovery.py -q
```

原始实验位置由 evidence-index 锚定，原实验提交身份不改写。禁止为复现本报告重复运行完整24变体、776因子、大规模 Monte Carlo 或付费 Agent 配对。MCP 的现有900/180秒超时及协议复现合同见 `../p22-07/REPRODUCE.md`。

## 修复期源码定向回归

以下使用源码导入，只证明集中修复回归，不替代固定提交 Wheel 安装态验收：

```sh
"$PY" -m pytest tests/research/test_strategy_package_replay.py -q
"$PY" -m pytest tests/research/test_research_pipeline.py \
  tests/research/test_market_data_qualification.py -q
"$PY" -m pytest tests/research/test_cli_phase2.py -q
"$PY" -m pytest tests/research/test_financial_risk_primitives.py \
  tests/research/test_signal_propagation.py \
  tests/research/test_p22_r01_metric_boundaries.py -q
"$PY" -m pytest tests/integrations/test_alpaca_market_data.py \
  tests/integrations/test_alpaca_execution.py \
  tests/integrations/test_alpaca_signed_admission.py -q
"$PY" -m pytest tests/research/test_research_batch.py \
  tests/research/test_research_service.py tests/research/test_research_mcp.py -q
"$PY" -m pytest tests/integrations/test_alpaca_deployment.py -q
bash -n tools/install_alpaca_paper_runtime.sh
```

部署相关测试只生成临时命令和配置；不要运行 installer 来复现科研验收。完整 CLI 测试需要已有 `suppliers` extra，缺失依赖的首次失败与修正记录见 `failures.json`。

## 仅纠正历史 turnover 派生量

```sh
"$PY" -I "$REPO/docs/validation/p22-r01/turnover_correction.py" \
  --local "$RETAINED_FACTORLAB_LOCAL" --output "$NEW_TURNOVER_OUTPUT" \
  --evidence "$NEW_TURNOVER_EVIDENCE_JSON"
```

该脚本只读取保留的 sequential、parallel、variant_03 恢复 bundle 及参数面，写入独立纠正派生文件，不运行策略、不覆盖原证据。具体输入路径见脚本参数 `--local` 下的既有目录名称。使用原 evaluation 的十位小数序列化数值，不宣称恢复了未保存的执行精度。

最终修复 Wheel 固定源码提交为 577455ff9cd944a36a1cd4dc924c8a3b1c52673a；设置 COMMIT 为该值。最终安装态回归 453 项及十项联合科研任务证据见 INSTALLED_ACCEPTANCE.md、final-installed-tests.xml 和 final-joint-acceptance.json。
