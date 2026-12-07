# P23-03 复现

## 安装与入口

使用 Python 3.14 和源码树外 venv，从指定 Git 提交构建并安装 Wheel：

```sh
python -I tools/research/build_research_wheel.py --repository . --commit "$COMMIT" --output "$WHEEL_OUTPUT"
python -m venv "$CORE_ENV"
"$CORE_ENV/Scripts/python.exe" -m pip install "$WHEEL"
"$CORE_ENV/Scripts/factorlab-research.exe" research-catalog configure --catalog "$CATALOG" --registry "$REGISTRY" --json
"$CORE_ENV/Scripts/factorlab-research.exe" research-catalog refresh --catalog "$CATALOG" --json
"$CORE_ENV/Scripts/factorlab-research.exe" results --catalog "$CATALOG" --limit 50 --json
```

登记合同、过滤、分页、来源覆盖与复用证据要求见 [research-catalog.md](../../research/research-catalog.md)。根目录由使用者显式指定；不自动寻找机器上的科研数据。

## 历史验收

`tools/validation/p23_03_research_catalog.py` 只查询已有来源，并创建独立、明确标记的工程元数据夹具。它不会执行金融研究、重新训练模型或产生交易。

```sh
"$CORE_ENV/Scripts/python.exe" -I tools/validation/p23_03_research_catalog.py \
  --catalog "$PRIVATE_OUTPUT/catalog.sqlite" \
  --output "$PRIVATE_OUTPUT/acceptance" \
  --research-root "$HISTORICAL_RESEARCH_ROOT" \
  --repository-root "$REPOSITORY"
```

历史根包含脚本常量中明确列出的 P19 grid、P20 model/standard suite、P22 joint/final/CLI/real Tracker，以及 P21 natural/historical maintenance；报告来自指定 repository 中四份正式报告。迁移机器时修改登记清单中的显式 locator，不通过扫描补齐来源。

脚本输出：
- `private/`：原始 CLI JSON、stderr、执行 argv、登记清单与受控夹具，仅保留在本地。
- `public-summary.json`：允许发布的汇总计数、覆盖状态、性能与夹具检查，不含原始数据、私有 locator 或金融结论内容。

工程夹具独立验证同 ID、可比/不可比、一个新 Run 增量刷新、暂时失联与登记迁移。夹具不是额外的金融样本。

## 测试

```sh
python -m pytest tests/research/test_research_catalog*.py
python -m pytest tests/research/test_experiment_tracker.py tests/research/test_research_query_cli.py tests/research/test_research_service.py tests/research/test_research_discovery.py
"$CORE_ENV/Scripts/python.exe" -I -m pytest -o pythonpath= tests/research/test_research_catalog*.py
```

安装态命令从 site-packages 导入 factorlab，不通过 editable install 或 PYTHONPATH 替换包。核心目录测试不要求 numpy、pandas、scipy 或 mcp；既有数值 Tracker 测试使用仓库科研环境。金融研究自身不在本次执行范围。
