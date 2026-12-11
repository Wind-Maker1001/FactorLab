# Historical validation evidence

现行文档见 [主题入口](../../README.md)。本页按来源提交定位历史原稿和证据。包内保留原仓库相对路径，原始 Git 对象也可从下列基线取得。来源提交定位原稿，不替代各实验的执行提交、依赖及获授权输入；文件可恢复不等于执行或金融结论已复验。

<a id="docs-cleanup"></a>

## 2026-12-11 公共文档与审计载荷

- 来源提交：`25b3004eb7050bf23e7e52bb3f3c031349b1f118`（远端主线可达）；[逐文件索引](DOCS-CLEANUP-INDEX.csv)记录 167 个原路径、工作树字节数与 SHA-256。
- 长期包：`E:/FactorLab/ColdArchive/DOCS-CLEANUP/history-25b3004.zip`，共 43,344,361 工作树字节，ZIP 2,995,315 字节。既有工具创建时完成全部成员恢复校验，PASS；对应 Git blob 共 42,420,360 字节，换行差异不改写原始归档身份。
- 范围：A03-R01–R04、AUDIT-CLOSE、R01/R02/R04/R05/R05B/R06–R10，以及 AUDIT-03 的结构化定向证据和测量脚本。R05B consumer-closure、migration-map、remaining-file-inventory、test-decisions 和 historical-reproduction-index 均保留原内容。历史报告和负结果一并归档，不将其旧状态提升为当前结论。
- 当前保留：[AUDIT-03 最终报告](../audit-03-final/REPORT.md)、[许可增补及其制品清单](../audit-r03/LICENSE_SCOPE_ADDENDUM.md)，以及原有 `docs/migration/` 三项分发/安全/上游验证器输入。后者有实际消费者，不因位于文档目录而迁出。
- 具体历史研究归属及尚未解耦的公共消费者见[仓库边界](../../research/repository-boundary.md)。Catalog/Tracker 原始定位符不会自动迁址；需要原目录的历史操作先恢复到独立目录或检出原提交，不让当前运行时隐式加载档案。

AUDIT-03 最终报告的本地独有结项修改另存于同一 E 盘目录的 `AUDIT-03-FINAL-REPORT.md` 和 `.patch`，来源为上述提交的验收工作树；报告现已纳入当前文档。完整离线运行保留 **14,476 passed / 11 failed / 59 skipped**，最终重叠定向复验为 **37 passed**，不是单次全套零失败。原始日志、JUnit、依赖、失败/跳过对比、运行收据及原验收 wheel 保全于 `audit03-merged-20261211.zip`，成员索引为同目录 `AUDIT03-MERGED-INDEX.csv`；该本地证据包不随公共仓库发布。初始激活根因未明、实际 Azure 容量未认证、稳态与构建/恢复成本的区别继续以最终报告为准。

```sh
python tools/evidence/history_archive.py restore \
  --bundle E:/FactorLab/ColdArchive/DOCS-CLEANUP/history-25b3004.zip \
  --index docs/validation/history/DOCS-CLEANUP-INDEX.csv \
  --destination local-restored-audits \
  --path docs/validation/audit-r05b/migration-map.json
```

无本地包时，从远端公共历史导出原路径，在新的空目录解压：

```sh
git fetch origin main
git -c core.autocrlf=false archive --format=tar --output=historical-audits.tar \
  25b3004eb7050bf23e7e52bb3f3c031349b1f118 docs/validation/audit-r05b
mkdir local-restored-audits
tar -xf historical-audits.tar -C local-restored-audits
```

索引按原路径和来源身份查找，不跨批次相加统计。以下旧包仍位于 T 盘，`D:/Code/FactorLab-archives` 是同一设施的别名，不是独立副本；它们不是 E 盘新包的别名。已有 FLR-PRESERVE-01 的选择性 ZIP 与 Git bundles 继续按各自 manifest/恢复说明使用，不重复打包，也不把选择性保存视为整个目录的备份。

<a id="docs-history-20261204"></a>

## 2026-12-04 文档与历史证据

本节记录该批次归档时的消费者关系；下文“当前”“仍使用”等措辞仅指当时快照，不构成现行工具对已归档目录的可用性保证。现行输入以调用方配置和当前接口文档为准，历史重放须恢复完整原始输入。TODO：在完整模型策略解耦阶段，闭包公共控制台与历史研究配置的原始目录引用，不以透明归档回退掩盖缺失输入。

- 来源提交为 `0e10f13a98041b7838d89bd208f95cd20cf72fca`。它定位迁出前的文件，实验执行提交以原报告和收据为准。
- 包位于 `T:/FactorLab-archives/docs-history-20261204-0e10f13a/history.zip`。[逐文件索引](DOCS-HISTORY-20261204-INDEX.csv) 也存于同一目录的 `INDEX.csv`，记录原路径、Git 原始字节数和 SHA-256。
- ZIP 包含 156 个成员，共 19,450,581 个原始字节，压缩后 2,338,725 字节。其中 136 个文件从主树迁出，另存 20 份整合前的正文。创建工具已对全部成员完成一次恢复及字节校验。

<a id="retired-ci"></a>

### 退役 CI

在逐文件索引中按 `docs/validation/ci-01/` 至 `ci-06/`、`ci-perf-04/`、`ci-perf-05/`、`docs/validation/v2/` 和 `docs/ci/` 筛选。原失败矩阵、V1/V2 覆盖矩阵、性能采样和旧集成说明均可恢复。当前入口为 [本地验证分层](../../ci/VALIDATION_LAYERS.md)。

<a id="migration-evidence"></a>

### 独立软件迁移

按 `docs/migration/` 筛选历史安装环境、打包清单、导入依赖审计和验证收据。工作树保留 `full-failure-review.json`（本地安全报告与历史重放）、`upstream-verifiers/verify_migration.py`（本地软件验收输入和 PIT 验证器）与 `EXTRACTION_FILE_MANIFEST.json`（分发扫描）。

<a id="tri-source-evidence"></a>

### 三源审计

按 `docs/validation/tri-source/` 筛选已迁出的资产分片、Schema、覆盖与质量表，以及固定样本和语义审计输出。当前 DQ 工具仍读取资产 `inventory.csv`、`provenance.json`，主行情 `input-manifest.json`、`summary.json` 和 `semantics/corporate-actions.csv`。三源回归仍读资产 `summary.json`，DQ03 的身份来源记录仍可定位 `semantics/identity-membership.csv`。更早迁出的语义表从 [P13-04](#p13-04) 恢复。

<a id="prediction-evidence"></a>

### 预测市场

按 `docs/research/prediction/pm-03/figures/` 查找图表和原数表，按 `docs/research/prediction/pm-04/evidence/` 查找费用敏感性和完整测量。PM-03 的协议与摘要、PM-04 冻结的 723 个真实指示成本观测从[原始研究快照](https://github.com/Wind-Maker1001/FactorLab/tree/32ec677f6ae02249ab8a3a2ae6121451b9a33d6b/docs/research/prediction)及其[原始输入配置](https://github.com/Wind-Maker1001/FactorLab/blob/32ec677f6ae02249ab8a3a2ae6121451b9a33d6b/configs/research/pm04_history_anchor.json)恢复；真实观测与私有重放输入仍须满足原始身份和授权要求。

<a id="research-outputs"></a>

### 研究与复现

历史研究原稿、P16 完整账户族与失败结论按[原始 Git 目录](https://github.com/Wind-Maker1001/FactorLab/tree/32ec677f6ae02249ab8a3a2ae6121451b9a33d6b/docs/research)恢复；该来源提交只定位原稿，不替代各实验执行提交。完整重放仍使用原稿声明的配置、数据身份和获授权私有输入，不用当前实现或合成输入重定历史金融结论。

- P6-B01 的采集发现文件和测试输出按 `docs/validation/p6-b01/` 恢复。Binance 研究配置、真实重放、续采和 Windows 稀疏检出仍使用已发布快照的清单、数据表、原始响应及请求缓存。P6 的项目展示配置、原始报告及逐资产定位由 [Research](https://github.com/Wind-Maker1001/FactorLab-Research/tree/main/projects/p6-console) 管理，保存来源为 FactorLab `3e5f93c06aa9b2eb881ebd79c3881194ccbb3b82` 的原 `docs/validation/p6-*` 路径；策略重放仍使用原冻结样本。公共 Console 默认使用独立合成示例，不读取这些归档。
- P4-D02 的收据绑定整套原始响应与配套文档，回归逐文件读验。资金费研究仍使用 P7-R09 的四张真实输入表，P7-R13 的事件、采集摘要与规范化证据供观察重放和回归使用。
- P4-04、P8-R09、P8-R10、P9-D02 preflight、P10-03 和 MC-05-F04C-02 的历史结果按各自原目录筛选。P4-04 和 MC-05-F04C-02 的运行入口仍使用原协议。P8-R11 重放和回归继续读取 P8-R10 的 `summary.json`。
- MC-05-F02 和 MC-05-F03 的冻结运行载荷按[原始 Git 快照](https://github.com/Wind-Maker1001/FactorLab/tree/32ec677f6ae02249ab8a3a2ae6121451b9a33d6b/docs/validation)恢复；当前 F04A 入口由调用方提供完整定义及身份匹配的账户输入。DQ02B 的分片质量和 DQ03 的一月身份歧义数据仍作为当前数据审计输入。

<a id="p13-04"></a>

## P13-04：完整原稿与证据

- 来源提交：`433cd82900689424b43b44fca2cd8dc4dcdc123a`。这是迁移前完整源码和文档的定位点，不表示各历史实验运行于该提交。
- 包：`T:/FactorLab-archives/P13-04-20261130/history.zip`。
- [逐文件索引](P13-04-INDEX.csv) 保留全部 2,051 个原始路径、工作树字节数和 SHA-256，覆盖迁移前全部已跟踪 docs 文件及其他 Markdown；精简后仍留在仓库的正文也保存了原稿。[分类与当前去向](P13-04-MAP.csv) 区分当前领域文档、冻结证据和已归档原稿，并记录替代入口及保留用途。
- 原始工作树共 176,232,168 字节，ZIP 为 35,426,106 字节。归档工具创建时已完整恢复全部成员并校验字节摘要，结果 PASS。
- 当前正文、真实回归夹具和完整历史重放用途不同。小夹具不代表重新完成金融实证；完整重放应恢复原始目录并使用相应冻结配置、原始数据和来源收据。

按 [恢复步骤](#restore) 选择本包与索引。Git 历史保留原路径。

研究综述中记录的历史工具名和命令是原实验的复现身份，不保证仍是当前执行入口。已退出的报告发布器及来源调查工具使用 `433cd82` 的完整源码快照与原始配置重放；当前实现继续使用现有研究 runner/batch 入口，不为旧报告恢复兼容包装。包中保存文档及公开证据，源码从 Git 来源提交取得；私有输入须另行提供原身份绑定的数据，不能用合成数据补足金融证据。

## P13-04 当时保留与最小夹具

以下是该历史批次的消费者说明，不作为当前依赖清单。随后迁出文件以来源提交及后续索引恢复；当前常驻的必要资产见上文 2026-12-11 节。已发表的固定输入和用途限制仍保留其原身份。

- `p7-r09/R04B-base-baseline-{hourly,funding-settlements}.csv` 与 `p7-r09/R07-base-baseline-{hourly,funding-settlements}.csv` 是当前资金费自适应研究、R09 研究及性能入口实际读取的四个真实输入；保留这些文件，不整体保留 R09 输出目录。
- P8-R11 的历史发布一致性回归曾使用 `tests/fixtures/p8_r11`：全部原始 CSV 行的断言列、完整 S02 双份契约及全部扩展场景，保留缺失配对结果和未舍入数值。完整研究发布目录从本包恢复；`FACTORLAB_P8_R11_EVIDENCE` 属于原提交的测试入口，不是当前 CLI 支持承诺。
- P4-D01 的历史字节绑定使用 [`tests/fixtures/p4_d01`](https://github.com/Wind-Maker1001/FactorLab/blob/0e10f13a98041b7838d89bd208f95cd20cf72fca/tests/fixtures/p4_d01/README.md) 中完整的 20 个冻结输入，避免当前规范更新破坏历史收据。新建收据仍绑定当时的工作树，不将快照当成当前实现。
- P11-03、P11-05 和 P10-D02 的完整报告、中间表及轨迹在本包保留；主题金融结论见研究入口。冻结研究配置仍在 `configs/research/`，原始私有数据及其收据要求不因公开输出归档而改变。
- `dq-03/january-identity-ambiguity.csv` 是原 `p10-d01/duplicate-classification.csv` 的真实输入投影：84,514 行中全部 5,300 行 `IDENTITY_AMBIGUITY`，保留 `evidence_id`、`classification`、`candidate_count`。DQ03 只消费这些行列；79,214 行值冲突及完整原始分类仍在归档，不被投影解释为已解决。
- DQ02B 保留 `partition-quality.csv` 与 `verification.json` 供当前 P10-G04 输入资格检查。其字段级统计是报告输出，不是报告生成器的输入；DQ01/DQ02 和其余 DQ02B 输出归档。DQC01 通过显式指定的历史 Git 提交读取冻结证据，不依赖当前工作树副本。
- 本轮进一步拆分了三源审计及旧 CI 载荷。当前消费者与留存文件见 [2026-12-04 文档与历史证据](#docs-history-20261204)。

## P12-01：先前载荷归档

下文记录先前归档包及其原始统计，不能与 P13-04 统计相加作为独立去重后的文件量。

- 基线：`89f2f67756cf02f0f5ed36242ced820d4ff9eac3`（2026-11-30 更新的 `origin/main`）。
- 本地归档：`T:/FactorLab-archives/P12-01-20261130/history.zip`；同一设施也可从 `D:/Code/FactorLab-archives` 访问。
- [逐文件索引](INDEX.csv)：原始仓库路径、迁移前工作树字节数和 SHA-256；ZIP 内路径与索引一致。Windows 文本换行会使工作树大小不同于 Git blob 大小；归档恢复保留迁移前工作树字节，Git 原始字节仍可从基线提交取得。归档目录另存一份索引。
- 已对全部 930 个成员执行一次完整解压恢复及字节摘要核对，通过后才从工作树迁出。
- Git 历史未改写；基线提交也是历史原始文件的恢复来源。

## Restore

选择上文所列的 ZIP 和对应索引，在新的空目录恢复。以下命令使用 2026-12-04 归档：

```sh
python tools/evidence/history_archive.py restore \
  --bundle T:/FactorLab-archives/docs-history-20261204-0e10f13a/history.zip \
  --index docs/validation/history/DOCS-HISTORY-20261204-INDEX.csv \
  --destination local-restored-history
```

追加一个或多个 `--path <原仓库相对路径>` 可仅恢复指定成员。完整实验应从原报告定位运行提交与环境，将工具的输入指向恢复目录，并提供原身份绑定的私有输入。

本地包不可访问时可从 Git 来源提交导出。例如在新的空目录提取旧 CI 性能载荷：

```sh
git archive --format=tar --output=history-source.tar 0e10f13a98041b7838d89bd208f95cd20cf72fca docs/validation/ci-perf-05
tar -xf history-source.tar -C local-restored-history
```

## New outputs

新增研究载荷写入已忽略的 `results/<study>/`，私有数据继续使用现有私有输出目录。不要将完整运行目录复制到 `docs/validation`。该目录默认忽略新生成文件，仅自动接纳 Markdown、YAML 和本索引；必要的新测试样本或复现 JSON 应小型化并显式加入 Git。

重复文件在归档中保留各自原路径，避免改变历史收据的字节和文件集合。没有将相同摘要的不同用途文件直接视为可删除副本。

## Inventory

基线跟踪 4,794 个文件、345,393,348 Git 原始字节（329.39 MiB）。迁出 930 个文件、156,546,982 Git 原始字节（149.29 MiB）；对应迁移前工作树载荷为 160,339,488 字节，ZIP 为 16,600,726 字节（15.83 MiB）。新增归档索引、说明、恢复工具及其测试后，保留 3,868 个跟踪文件、约 180.26 MiB。

迁出集合含 15 组相同字节载荷，共 28 份重复副本、727,322 工作树字节；已一并移出主仓库，归档仍保留原路径。独立无归档删除：0 个文件、0 字节。

对可执行源码、测试、CI、部署及配置中出现的研究目录采取整体保留；另保留 YAML、名称含 config/definition/manifest/protocol/preregistration/lock/input 的复现元数据及全部 Markdown。P12-01 当时保留了 DQ、多源审计、MC 冻结证据和 CI 基线。[2026-12-04 归档](#docs-history-20261204) 记录这些文件的后续去向。

## alp-e01

2 个归档成员，5,835 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/alp-e01/` 筛选。

## alp-e02

4 个归档成员，96,356 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/alp-e02/` 筛选。

## azure-deploy3

2 个归档成员，15,763 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/azure-deploy3/` 筛选。

## ci-perf-03

15 个归档成员，7,585,662 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/ci-perf-03/` 筛选。

## ci-perf-07

1 个归档成员，49,968 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/ci-perf-07/` 筛选。

## ci-perf-08

6 个归档成员，2,161,246 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/ci-perf-08/` 筛选。

## ci-perf-09

1 个归档成员，3,006 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/ci-perf-09/` 筛选。

## ci-risk-selection

2 个归档成员，5,626 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/ci-risk-selection/` 筛选。

## mc-01

4 个归档成员，763,288 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/mc-01/` 筛选。

## mc-02

2 个归档成员，742,627 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/mc-02/` 筛选。

## mc-04

9 个归档成员，28,661 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/mc-04/` 筛选。

## mc-05-f04a

3 个归档成员，351,957 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/mc-05-f04a/` 筛选。

## mc-05-f06

373 个归档成员，131,753,434 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/mc-05-f06/` 筛选。

## mc-colab-01

7 个归档成员，107,075 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/mc-colab-01/` 筛选。

## mc-colab-03

2 个归档成员，14,455 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/mc-colab-03/` 筛选。

## mc-grid-gpu-01

62 个归档成员，630,834 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/mc-grid-gpu-01/` 筛选。

## mc-grid-gpu-02

2 个归档成员，139,636 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/mc-grid-gpu-02/` 筛选。

## p10-01

6 个归档成员，107,624 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p10-01/` 筛选。

## p10-02

8 个归档成员，50,295 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p10-02/` 筛选。

## p10-05

1 个归档成员，51,476 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p10-05/` 筛选。

## p10-14

2 个归档成员，54,422 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p10-14/` 筛选。

## p10-e01

5 个归档成员，21,491 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p10-e01/` 筛选。

## p10-g02

1 个归档成员，1,329 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p10-g02/` 筛选。

## p10-g04

6 个归档成员，14,245 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p10-g04/` 筛选。

## p2-06

3 个归档成员，15,523 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p2-06/` 筛选。

## p2-07

8 个归档成员，299,669 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p2-07/` 筛选。

## p2-08

16 个归档成员，1,189,298 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p2-08/` 筛选。

## p2-09

19 个归档成员，62,528 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p2-09/` 筛选。

## p2-data-02

26 个归档成员，41,652 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p2-data-02/` 筛选。

## p3-01

6 个归档成员，12,230 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p3-01/` 筛选。

## p3-02

2 个归档成员，891 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p3-02/` 筛选。

## p3-03

18 个归档成员，203,446 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p3-03/` 筛选。

## p3-04

4 个归档成员，3,263 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p3-04/` 筛选。

## p3-05

2 个归档成员，1,938 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p3-05/` 筛选。

## p3-06

2 个归档成员，860 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p3-06/` 筛选。

## p3-07a

2 个归档成员，1,566 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p3-07a/` 筛选。

## p3-07b

54 个归档成员，2,406,065 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p3-07b/` 筛选。

## p3-08

6 个归档成员，96,397 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p3-08/` 筛选。

## p3-10

4 个归档成员，9,390 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p3-10/` 筛选。

## p3-r14

18 个归档成员，1,070,322 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p3-r14/` 筛选。

## p3-r15

13 个归档成员，125,707 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p3-r15/` 筛选。

## p4-03

4 个归档成员，125,454 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p4-03/` 筛选。

## p5-d01

2 个归档成员，204,448 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p5-d01/` 筛选。

## p5-r01

3 个归档成员，56,993 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p5-r01/` 筛选。

## p6-b02

3 个归档成员，37,414 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p6-b02/` 筛选。

## p7-03

11 个归档成员，970,263 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-03/` 筛选。

## p7-d01

1 个归档成员，83,702 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-d01/` 筛选。

## p7-d03a

2 个归档成员，5,802 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-d03a/` 筛选。

## p7-m01

2 个归档成员，165,848 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-m01/` 筛选。

## p7-m02a

2 个归档成员，39,501 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-m02a/` 筛选。

## p7-m03

3 个归档成员，17,809 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-m03/` 筛选。

## p7-m05

1 个归档成员，4,869 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-m05/` 筛选。

## p7-m06

4 个归档成员，13,222 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-m06/` 筛选。

## p7-m09d03

1 个归档成员，22,860 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-m09d03/` 筛选。

## p7-m10a

2 个归档成员，13,827 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-m10a/` 筛选。

## p7-m11

1 个归档成员，13,279 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-m11/` 筛选。

## p7-m12a

1 个归档成员，209,249 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-m12a/` 筛选。

## p7-m14

2 个归档成员，5,255 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-m14/` 筛选。

## p7-m15

6 个归档成员，521,035 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-m15/` 筛选。

## p7-m16

5 个归档成员，199,912 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-m16/` 筛选。

## p7-m17

4 个归档成员，29,949 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-m17/` 筛选。

## p7-m19

2 个归档成员，39,927 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-m19/` 筛选。

## p7-m19-f01

2 个归档成员，15,633 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-m19-f01/` 筛选。

## p7-m19-f02

1 个归档成员，2,944 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-m19-f02/` 筛选。

## p7-m19-f03

1 个归档成员，1,523 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-m19-f03/` 筛选。

## p7-m19-f04

1 个归档成员，18,079 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-m19-f04/` 筛选。

## p7-m19-f05

1 个归档成员，1,655 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-m19-f05/` 筛选。

## p7-m19-f12

4 个归档成员，68,001 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-m19-f12/` 筛选。

## p7-r01

2 个归档成员，872,929 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-r01/` 筛选。

## p7-r04b-e04

10 个归档成员，45,305 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-r04b-e04/` 筛选。

## p7-r06

7 个归档成员，95,655 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-r06/` 筛选。

## p7-r06-f01

1 个归档成员，2,931 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-r06-f01/` 筛选。

## p7-r08

5 个归档成员，41,000 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-r08/` 筛选。

## p7-r13-f01

5 个归档成员，83,005 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-r13-f01/` 筛选。

## p7-r13-f02

9 个归档成员，107,656 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-r13-f02/` 筛选。

## p7-r13-f03

6 个归档成员，36,429 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p7-r13-f03/` 筛选。

## p8-perf01

15 个归档成员，211,206 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p8-perf01/` 筛选。

## p8-s01

7 个归档成员，133,491 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p8-s01/` 筛选。

## p8-s03

10 个归档成员，84,344 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p8-s03/` 筛选。

## p9-c03

17 个归档成员，4,605,852 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p9-c03/` 筛选。

## p9-s01

4 个归档成员，76,461 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p9-s01/` 筛选。

## p9-s01b

5 个归档成员，153,242 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p9-s01b/` 筛选。

## p9-s02

13 个归档成员，482,296 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/p9-s02/` 筛选。

## release-01

4 个归档成员，14,549 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/release-01/` 筛选。

## v69-f03

7 个归档成员，95,913 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/v69-f03/` 筛选。

## v69-f04

2 个归档成员，11,715 原始字节；在 [INDEX.csv](INDEX.csv) 中按 `docs/validation/v69-f04/` 筛选。
