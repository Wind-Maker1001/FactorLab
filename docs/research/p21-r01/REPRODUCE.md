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

统计解释沿用原P21-02/P21-04正式检验及置信区间，新算术不新增p值。主基线文档为`docs/validation/p21-{01,02,03,04}`。新增原始数据、正式P21-05/P21-06版本或独立评价样本必须另绑定和冻结，不覆盖本轮先导结果。
