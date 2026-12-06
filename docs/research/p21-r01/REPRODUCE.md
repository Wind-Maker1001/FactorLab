# 复现

基线：`72e0969404d84563ba292a5603f1cc3e8b262586`。从本研究分支仓库根运行，输出必须使用新路径，保留已发布结果。所有命令均为本地有界读取/算术，无生产VM或订单连接，不重跑原九组容量或原漂移正式检验。

A需要现有研究依赖及固定数据仓；B需要numpy、pandas、parquet读取依赖及既有FactorLab研究依赖；C/D仅标准库。原B运行环境为`D:/Code/FactorLab-local/p21-02-env/Scripts/python.exe`，可用同等依赖环境替代。各结果保存实际输入与版本，A同时保留原请求/响应审计。机器绝对路径是本地绑定，不是可移植数据资格。

```sh
# A：先核对bindings-three-venues.json中的固定root/version，不使用LATEST
python -I docs/research/p21-r01/a/describe.py --repo . --bindings docs/research/p21-r01/a/bindings-three-venues.json --output '<NEW_A_JSON>'
python -I docs/research/p21-r01/a/audit_receipts.py --bindings docs/research/p21-r01/a/bindings-three-venues.json --output '<NEW_RECEIPT_JSON>'

# B：保存的权重路径、15个费用单元、分段及共同尾部；不调用优化器
python -I docs/research/p21-r01/b/analyze.py --study-root D:/Code/FactorLab-local/p21-02-historical-v2 --output '<NEW_B_JSON>'
# 单一先冻结的不调资控制
python -I docs/research/p21-r01/b/fixed_capital.py --study-root D:/Code/FactorLab-local/p21-02-historical-v2 --output '<NEW_FIXED_JSON>'

# C：只读取原九组输出，派生会计及敏感性
python -I docs/research/p21-r01/c/derive.py --root . --output '<NEW_C_JSON>'

# D：原对照行和公开摘要的有限描述，不重新预测/拟合
python -I docs/research/p21-r01/d/analyze.py --evidence docs/validation/p21-04 --retained D:/Code/FactorLab-local/p21-04-historical-v2 --output '<NEW_D_JSON>'
```

A绑定`E:/FactorLabData/research/p21-01/{gate,bitget}`与`T:/FactorLab-archives/P14-03/binance-hourly`；若迁移，保持固定版本、原收据与对象身份，不改成最新版本。Binance该版本只有86日。B的cohort指定`T:/FactorLab_Audit_Temp/p10-04/packages/v179_v182/Qlib_v182_v179`两个固定parquet。C所有输入已随仓库保留。D需原warning-contrasts.csv。缺输入应失败并记录，不替换同名数据。

E是已保存数据审计、原生样本与适配器合同的资格复核，不重新扫描大型档案；完整来源和原审计入口保存在`e/qualification-matrix.json`。F是原activation/observation/evaluation记录的读取，不执行采集tick，不把原1日改写为今日新证据；本地绑定见`f/status.json`。

先导统计解释沿用原P21-02/P21-04正式检验及置信区间，新算术不新增p值。主基线文档为`docs/validation/p21-{01,02,03,04}`。新增原始数据或独立评价样本必须另绑定和冻结，不覆盖先导结果。

## 第二阶段：正式P21-06与配置机制

主线接口固定于`092d6b450923be96c7818337af0ac2be53adec2c`，先导输入身份不变。以下A只消费保存的24组详细轨迹，**不调用账户replay**。先验证本地详细study与正式摘要一致，才分析机制。B新增共同725日窗口和有限频率/估计窗，是新增有效对照而非重跑原851日实验。

```sh
D:/Code/FactorLab-local/p21-06-installed-env/Scripts/python.exe -I \
  docs/research/p21-r01/a/phase2/mechanisms.py \
  --repo '<ABSOLUTE_RESEARCH_CHECKOUT>' \
  --bindings docs/research/p21-r01/a/bindings-three-venues.json \
  --study D:/Code/FactorLab-local/p21-06-study-v3/study.json \
  --summary docs/validation/p21-06/RESULTS.json \
  --output '<NEW_A_PHASE2_JSON>'
```

B全量复现（42新单元，不是原851日实验）：

```sh
D:/Code/FactorLab-local/p21-02-env/Scripts/python.exe -I \
  docs/research/p21-r01/b/phase2/analyze.py \
  --source-repo '<ABSOLUTE_RESEARCH_CHECKOUT>' \
  --study-root D:/Code/FactorLab-local/p21-02-historical-v2 \
  --output '<NEW_B_PHASE2_JSON>'
```

加`--resume '<ABSOLUTE_SAVED_RESULTS_FINAL_JSON>'`复用保存路径，仅派生诊断与区间，不重新优化。首跑results.json保留20缺skfolio失败，results-complete.json仅补失败，results-final.json统一尾部及派生期末权重；不同执行环境与失败来源均保留，不覆盖原始文件。

A保存首次导出时因Binance缺端点引发NaN的开发失败说明；新增脚本按冻结缺失合同排除端点并保留分母后成功，无正式接口修改。P21-06输入的费用、规则及结算价格为情景假设，复现算术不升级实际历史资格。第二阶段时点的P21-05接续状态保留于`f/phase2-dependencies.json`；最终状态见下节。

## 最终接续：正式 P21-05

固定合并版本 `10cffc557b33e007c841896c73cf6e338095adb5`，消费 `docs/validation/p21-05/` 的 carry-compatibility、carry-native-diagnostics、natural-contract-v3、natural-prediction-v5、natural-maturity-v4、existing-ridge-inputs、current-ridge-inputs-v1/v2 和 external-account-final JSON。逐项来源／截止和当前资格保存在 `f/final-evidence.json`。先导 `f/status.json` 的1日和第二阶段依赖状态仅代表当时读取，不作为当前计数。

此接续是固定证据读取，不调用采集、observe、维护tick或真实标签供应入口。Carry截至12月6日13:00 UTC为5完整槽/0合格日；同一自然预测的两个维护occurrence不重复计数。之后新增证据须另保留版本，不覆盖本次截止。

最终合并树本地集成命令：

```sh
python -m pytest tests/research/test_prospective_integration.py tests/research/test_maintenance_prospective.py tests/research/test_prospective_carry.py tests/research/test_prospective_contract.py tests/research/test_prospective_natural_labels.py tests/research/test_prospective_natural_model.py tests/research/test_research_data_versions.py
```

实际使用 `D:/Environments/anaconda3/python.exe`（Python3.12.7、pytest9.1.1），67项通过，13.08秒。环境准备的两次未执行测试尝试分别为 p21-05 安装wheel环境缺pytest，以及旧p21-02解释器路径已不存在；没有实验失败或补算，不改写此前运行环境记录。

