# AUDIT-R05：科研资产迁移与仓库收敛

## 交付与身份

公共基线 `92ce9300d1c600bede6da6bf8d9f8e0cb05ef48a` 包含 R01–R04、R07–R10、R06-A/B/C/D。公共实现及安装验证提交为 `15521280e0eb097dee9d26c134ce409682e6c37a`；后续证据提交仅补齐材料和测试 selector，不改变公共运行实现。

私有 [FactorLab-Research](https://github.com/Wind-Maker1001/FactorLab-Research) 已推送 `432aead180cd793cc98b024607f11f7f7640cda1`，GitHub 提交接口确认可访问。科研包明确绑定基线 FactorLab 完整提交，命名空间 `factorlab_research`，依赖方向仅为科研仓库 → FactorLab；无 submodule、共享可变源码或源码路径注入。

219 个原始候选均存在于基线。逐项处置见 `migration-map.json` 和 `retained-assets.json`。经 review 闭包修正后，本轮迁移 82 个文件，包括市场结构项目、42 个工具和附随测试/元数据：先复制、安装验证、提交推送，再移除公共原文件。82 包含原始候选之外的附随测试，不能与 219 直接相加比较。跨项目保全测试拆留公共仓库；一个仍有公共消费者的配置仅复制为科研测试 fixture，原件保留。

## 保留与暂缓依据

- 公共注册入口、Data Hub/PIT/HFQ、金融统计、模型、执行与恢复、Runner/Tracker/Catalog、Colab 构建及资源链保持 FactorLab 所有权；不复制公共算法。
- 市场结构合成项目迁为 `factorlab_research.market_structure`，只调用安装的公共能力。
- 冻结 MC/P8 外壳的 checkout 资源定位、旧报告读取和来源身份仍绑定原调用链，S02 的 14 个冻结外壳本轮原位保留。TODO：完成各 HOLD 项的资源、消费者与历史身份闭包后再迁移，不以 re-export 伪造旧身份。
- P16 basis 仍有源码/原配置绑定导出器；liquidity 含冻结路径与字节合同，两者保留，不修改旧 hash。
- statistical_audit 仍依赖相邻探索合同、发布与报告机制；prediction 正式采集与 PM04 入口保留，不整体搬走或提前移除 Z3 可选依赖。
- 当前正式消费者引用的工具保持原位；显式输入且可通过公共安装包执行的项目工具迁入科研命名空间。源码注入和 checkout-only 闭包未解决项逐项保留。
- C-008 大文件、唯一结果、负结果和失败记录不删除。Catalog report/maintenance 原绝对定位符保持原位，没有执行 Tracker 来源迁址。

## 历史身份与许可

旧提交、回执、资格和 Forward framing 不重写。新市场结构源码路径和字节建立新身份；回执分别记录科研 distribution/version 和 FactorLab identity，`tested_commit=None`。两个历史验证控制器按原字节保存为原 checkout 专用快照，不当作当前安装入口。

迁入内容为自有源码、项目测试及包元数据，保留 LICENSE 和 NOTICE；不迁供应商原始数据、市场响应、凭据或生产账户。私有可见性不代表数据授权；输入必须由调用者提供有权使用的位置。

## 验证与审查

科研环境：CPython 3.14、源码外非 editable 安装，291 项测试通过；54 个当前模块从 site-packages 导入，模块检查禁止供应商网络；pip check 通过。环境清单及材料随科研提交保留。exchange_calendars 通过既有 FactorLab cross-market extra 声明，不增加公共生产依赖。

公共环境：既有 commit-pinned wheel 构建器构建并非 editable 安装，未安装科研包。清空 pytest 默认 checkout pythonpath 后，279 项定向测试通过，覆盖科研 CLI 输入、Batch、Catalog 集成及严格复用拒绝、Colab controller、分钟门和交易执行。`public-installation.json` 记录原五个 console scripts、安装位置及科研包缺席。

两环境均执行原 R06-B fixed-income manifest 的 Runner → Tracker → Catalog：预期 FAILED/SUCCEEDED/SUCCEEDED，2 条成功 Tracker 记录、6 条 Catalog 记录，CONTROLLED/DATA_LIMITED，严格复用仍不支持。公共 wheel 保留 Colab controller/resources。对应证据为 `research-runner-tracker-catalog.json` 和 `public-runner-tracker-catalog.json`。

首轮公共收集因无关模型测试缺 sklearn 中断，并发现项目默认 pytest 配置注入源码；最终定向安装态测试显式清空该配置后通过，没有放宽断言。原历史保全测试保持原基线与断言，由既有历史分层执行，不混入安装态运行合同验证。

独立限域审查覆盖两仓库实际迁移 diff、路径/导入消费者、公共接口、文档与历史身份。科研侧无确认缺陷；公共侧发现保全测试拆分后的两个旧 selector，已更新 `tools/ci/run_checks.py` 和 `tests/research/test_c01_source_reachability.py`，冻结历史 inventory 不变。见 `independent-review.json`。

## 同口径量化

`architecture-comparison.json` 采用同一 R06-A 显式边口径、排除 TYPE_CHECKING，保留 top/all 模块和包 SCC、动态引用及部署入口。模块 861 → 851，内部边 3544 → 3519；未追求 SCC 归零。五个公共生产/科研 fresh-process 导入闭包均不加载科研包；各测一次且环境依赖集合不同，不作性能结论。

跨仓库转移原文件 476,614 字节、10,459 物理行；纯删除 0、内部移动 0、共享 fixture 复制 1。第一实现提交快照的 Python 文件净减 83、物理行净减 10,686，工具净减 45、测试 Python 文件净减 28，文档净增 2；该快照排除忽略的验证材料，不能当作后续证据加入后的最终净值。新增公共内容为文档、验证材料和保全测试拆分，无新增运行兼容层。

同构建链 wheel 为 3,082,674 → 3,051,943 字节。当前文件逻辑字节和 Windows FileStandardInfo 分配空间单独记录；无历史分配空间基线，不宣称磁盘节约量。Git 历史不变，跨仓库迁移不代表两仓库合计内容减少。

Azure B2ats v2 / 2 vCPU / 1 GiB / Ubuntu 24.04 x64 / 最短一分钟周期及生产依赖不变。不部署生产、不发布 PyPI/sdist、不重跑全部历史研究。交付独立 PR，等待合并与最终复审。

## PR #420 review 闭包修正

公共 notice helper 恢复原位，分类 KEEP/ACTIVE_TOOL；P22 RSS 测量器及 study 原 sibling 闭包保持 HOLD。原 85 文件批量核查另确认 `docs/validation/p22-r01/prepare_joint.py` 的 runpy 消费者，恢复 `p22_04_prepare.py` 并 HOLD。三个科研副本没有当前消费者，已删除，避免长期双份维护；科研修复提交 `9945b4db4b7050ba31390900bb1912cc79f9924b` 位于 `fix/audit-r05-review-closure`。原科研初次交付提交及 291/279 测试材料保持历史证据，不作为此次重跑结果。

此次 `test_p3_d05.py` 9 项全部通过；真实 measure → study 安装态子进程以既有 invalid-window 合成负例通过，保留 NOT_COMPUTABLE 与原原因；采样期间观察到进程退出枚举竞态，已将 NoSuchProcess 处理覆盖树枚举。`p22_04_prepare` 生成输入与 manifest 通过，不执行历史研究。科研清理本地旧 build 输出后非 editable 重装，确认三个副本不再安装。

依赖补齐且不安装科研包的默认 `pytest --collect-only` 收集 14729 项（2 项 deselect），没有迁移引入的模块收集错误；唯一错误为原基线也缺少 `.github/workflows/market-admission.yml` 的历史安全控制前置条件，另有可选 torch skip。没有删除测试、跳过该错误或放宽断言。批量核查和实际验证见 `review-consumers.json`、`review-validation.json` 及本轮 XML。

科研修复分支最终提交 `b75a20cc5fb33ef2da54f2ecc989a16dca9e7420`。含此次证据的规模快照相对迁移基线：Python 文件净减 76、物理行净减 10,245、工具净减 42、测试文件净减 27；文档净增 21，逻辑字节净增 463,245。该值为加入最终说明前的标记快照，不将新增验证材料当作源码减量。公共 wheel 和模块图未改变，无需重复构建或架构测试。

本轮限域独立复审完成：覆盖恢复工具、科研三副本删除、RSS 进程退出采样竞态与真实子进程回归，未发现可操作正确性缺陷；对原 85 来源独立补扫未发现第四处真实消费者遗漏。`check_migration_consumers.py` 是候选引用扫描，配合语义复核，不是完整 sys.path 或路径数据流解析。P1/P2 两条 review threads 已回复并解决，公共修复提交 `aac8ca39`；科研修正见 [Research PR #1](https://github.com/Wind-Maker1001/FactorLab-Research/pull/1)，未自动合并。
