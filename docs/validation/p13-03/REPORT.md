# P13-03 历史代码退出

基线：`433cd82900689424b43b44fca2cd8dc4dcdc123a`。

## 消费者与退出

| 分类 | 当前处理 | 消费者依据 |
|---|---|---|
| 当前公共契约 | 保留 | 三个安装 CLI、V1/V2、manifest 注册、隔离 Worker、动态策略和恢复路径 |
| 有效研究与金融协议 | 保留 | Paper/FIFO/资金费率、R09/R10/R11、F03/F04/F06、OOS/shared portfolio；统一 workflow 未完整覆盖这些协议 |
| 一次性历史工具 | 已删除8个 | 两个 migration validator、两个 review recompute、F01/F02 planner 与 reporter；没有集合外 Python/当前 CLI/部署调用，历史报告复现改用固定提交 |
| 历史专题发布 | 已退出13个 publisher、风险图工具及 F06 reporter | 无当前消费者的出版入口直接删除；OOS 独有身份/完整性校验接入当前 runner，shared 复用已有 verify_binding；F06 金融断言合入核心统计/审计状态测试，纯出版结构测试退出 |
| 已替代入口 | 已删除 run_research_batch.py | 唯一当前说明引用指向与公共 factorlab-research 相同的实现，统一使用公共 CLI/模块入口 |
| 固定历史分析/补算 | 已删除16个 | P11-05/P11-03 固定结果分析、优化前等价采样及整改复用；无集合外代码/配置/CI/部署消费者，底层金融审计和实际被动态测试调用的能力保留 |
| 一次性来源调查 | 已删除2个 | inspect_p9_d04_sources.py、investigate_p9_d04.py 绑定已完成的三个停复牌调查窗，仅历史 receipt/源码身份记录引用 |

已退出工具均位于 `tools/research/`：`validate_v69_migration.py`、`validate_v179_v182_migration.py`、`recompute_p8_r10_review.py`、`recompute_p8_r11_review_fixes.py`、`plan_mc05_f01.py`、`plan_mc05_f02.py`、`report_mc05_f01.py`、`report_mc05_f02.py`。没有仓库内复制或归档源码。

## 历史复现映射

下表的完整源码均可从基线提交取得；它是最后完整源码定位，不替代原 receipt 中的实际执行提交、输入和环境身份。在独立 checkout 使用原依赖环境与输入，写入新输出目录，不覆盖正式证据。

| 退出链 | 配置与输入 | 原始证据/环境定位 |
|---|---|---|
| V69 migration | `tests/fixtures/v69_original`、oracle source manifest | `docs/migration/v69-f02`；工具修改提交 `ec4144b2f0fe7b261e089066e26c6bced87adcb3`；同输入 oracle 不等于完整市场历史回放 |
| V179/V182 migration | `tests/fixtures/v179_v182_original`、replay config、示例 ridge artifacts；完整归档为外部输入 | [P10-03 归档](../history/README.md#research-outputs)，原路径 `docs/validation/p10-03`；工具修改提交 `935fac50cb7ae299f8c8412b876e8c42fdeb1e83` |
| R10 review | `configs/research/p8_r10_strategy_{a_fixed,b_funding_sensitive,c_vol_adaptive}.json`、R04B snapshot/cache | [P8-R10 归档](../history/README.md#research-outputs)，原路径 `docs/validation/p8-r10/review_recompute.json`；原比较基线 `a5cd71d3589272ca3ede272d3159ae8b0bbef633` |
| R11 review | `configs/research/p8_r11_unified_lifecycle_study.json`、R04B snapshot/cache | `docs/validation/p8-r11`；工具修改提交 `822a0d2d0388da103e89801d78cbfe98728b000f` |
| MC F01/F02 planning/report | `configs/mc05_f01_grid_tail.json`、`configs/mc05_f02_grid_tail.json`、R04B snapshot、run definition/groups/paths | `docs/validation/mc-05-f01`、`mc-05-f02`；原 run definition 的 Python/依赖/命令；预冻结规划账户不计入正式样本 |

退出的专题发布组还包括 `publish_{evidence_consumption,oos_recovery,p9_d04,p9_d06,p9_s01,p9_s01b,grid_exposure_benchmark,grid_inventory_risk,grid_temporal_stability,regime_risk_budget,risk_comparison}.py` 及 `plot_risk_comparison.py`。分别对应 P9-D02/P9-02/P9-D04/P9-D06/P9-S01/P9-S01B、P7-R06/R09/R07/R14、P7-02 的历史交付；保留相应 runner、金融核心和测试。原 publisher 的参数和原报告命令在完整源码基线及对应原报告中可查，不将一次性历史对照发布视作新的公共研究能力。

F06 reporter 对应 `configs/research/mc05_f06.json`、完整 population/selected-prices 与 `T:/FactorLab-mc05-f06/archives/` 外部归档。保留核心状态门槛、全总体统计及审计语义，没有新建发布 API。

文档正文和证据归档沿既有对应工作处理，本表提供源码复现映射。

P11 历史工具退出清单（均位于 `tools/research/`）：`analyze_cross_sectional_attribution.py`、`analyze_grid_execution_economics.py`、`assess_cross_sectional_candidate.py`、`audit_cross_sectional_results.py`、`compare_cross_sectional_gross_controls.py`、`compare_cross_sectional_tracks.py`、`consolidate_cross_sectional_audits.py`、`profile_cross_sectional_replay.py`、`reuse_cross_sectional_remediation.py`、`summarize_cross_sectional_{diagnostics,economics,impact,performance,stability}.py`、`summarize_p11_03_bh_diagnostics.py`、`verify_cross_sectional_targets.py`。P11-05 冻结配置对应 attribution/candidate/target-gross/paired/performance/neutrality-remediation 等原证据；BH 诊断对应 `p11_03_bh_lifecycle_frozen.json` 与 `p11-03/bh-lifecycle`。独立 FIFO/funding 审计工具、remediation 输入绑定工具和两个 benchmark 保留。

## 减量

实际删除42个研究工具、1个报告专用测试文件：`tools/research` Python 文件133→91，减少31.6%；Python 源码增加154行、删除4546行，净减少4392行。没有将源码迁入归档目录。删除清单可由 `git diff --name-only --diff-filter=D 433cd82..HEAD` 取得。

`experiments` 仍为61个文件；安装包 `src` 净增加22行，来自历史复现提示及保留的 OOS 校验。未达到 experiments 30–40、tools 60–80 或生产 src 净减10%–20%的参考值：动态策略、恢复、当前研究、金融机制与冻结对照仍有消费者，本轮不通过删除这些有效能力凑数。

## 回归与入口

Python 3.13.9：迁移等价及 R10/R11 回归74项通过；注册 grid_scan、batch/workloads/process/dispatch 共86项通过；OOS/shared 与 F06核心/统计/审计70项通过（包括原生CPU和Paper审计）。首次 OOS 测试迁移出现4项 `KeyError: metrics`，已按当前 runner 的真实嵌套账户结构修复后重跑完整文件通过。金融断言未放宽，未添加 skip 或历史降级，未改 CI 历史矩阵。

提交 `2a19b7ddbea009307a6f29226dd3ffef3a0fc5cc` 绑定的 wheel 安装后，经 `factorlab-research plan/local` 执行 gbm/bootstrap/static_grid/grid_scan 四类 CPU 任务全部成功（16.44秒，四个独立 Worker PID，声明产物齐全）。验收环境安装 research、monte-carlo-benchmark、monte-carlo-native extras；此前缺少隔离环境依赖导致的失败记录保留，补齐声明依赖后在新输出目录通过。`factorlab-research`、manifest 与 V1/V2 公共入口不变；当前研究不再承诺调用已退出的一次性脚本。R10/R11 报告生成的历史重算指引已注明固定源码提交。
