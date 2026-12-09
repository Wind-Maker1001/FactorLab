# AUDIT-R05：科研资产迁移与仓库收敛

## 基线与边界

公共仓库基线：`92ce9300d1c600bede6da6bf8d9f8e0cb05ef48a`，包含 R01–R04、R07–R10、R06-A/B/C/D。科研仓库为私有 `Wind-Maker1001/FactorLab-Research`，依赖方向仅为科研仓库 → FactorLab。

219 个原始候选均存在。`migration-map.json` 记录候选及附随项目测试；`retained-assets.json` 记录保留与暂缓闭包。已将 85 个文件迁入科研仓库（含项目测试及元数据），完成安装验证并推送后移除公共侧原文件。保留或暂缓的候选逐项见映射；85 文件包含原始候选之外的附随测试，不能与 219 候选直接相加比较。

## 处置依据

- 公共注册入口、Data Hub/PIT/HFQ、金融统计、模型、执行与恢复、Runner/Tracker/Catalog、Colab 构建及资源链保持 FactorLab 所有权。
- 市场结构合成项目具有独立闭包，可迁为 `factorlab_research.market_structure`；通用 regime 与冗余计算仍通过 FactorLab 安装包调用。
- 冻结 MC/P8 外壳中的 checkout 资源定位、旧报告读取和来源身份尚与其原始调用链绑定；保留未闭包模块和调用方，不用 re-export 伪造冻结身份。
- P16 basis 的公共侧消费者仍包括源码/原配置绑定的导出器；liquidity 自身含冻结路径与字节合同。两者暂留，不修改旧 hash。
- statistical_audit 外壳仍使用相邻的通用探索合同、发布与报告机制；本轮不为迁移追加公共抽取专项。prediction 的正式采集与 PM04 入口仍保留，不整体搬走或提前移除 Z3 可选依赖。
- 当前文档命令及保全检查引用的工具保持原位；仅显式输入、可通过公共安装包执行的项目工具迁入科研命名空间。源码注入与 checkout-only 依赖未完成适配的工具暂缓。
- 历史大文件、唯一结果、负结果与失败记录不删除。Catalog report 和 maintenance 原绝对定位符保持原位；没有执行 Tracker 来源迁址。

## 历史身份与许可

旧提交、回执、资格和 Forward framing 均不重写。迁移后的市场结构源码路径和字节建立新身份；历史验证控制器作为原 checkout 专用快照保留，不当作新安装入口。跨项目保全断言留在 FactorLab，项目计算测试随代码迁移。

本次迁入文件限定为自有源码、项目测试及包元数据，保留 LICENSE 与 NOTICE；不迁供应商原始数据、市场响应、凭据、生产账户或安装环境。私有可见性不代表数据授权。生产容量与依赖约束不变。

## 验证与量化

架构基线使用 R06-A `measure_architecture.py` 的显式模块边、TYPE_CHECKING 排除及 top/all 两图口径；动态引用另列。源码外安装、定向测试、最终规模和冷导入对照待实际完成后填写，不计规划上限为收益。

科研提交：`432aead180cd793cc98b024607f11f7f7640cda1`，已推送并通过 GitHub API 确认可访问。科研安装态测试 291 项通过，54 个模块在禁用供应商网络的源码外环境导入成功，pip check 通过。原 Runner → Tracker → Catalog 联合验证完成：预期 FAILED/SUCCEEDED/SUCCEEDED，2 条成功 Tracker 记录、6 条 Catalog 记录，CONTROLLED/DATA_LIMITED，严格复用仍拒绝。独立静态迁移审查未发现确认缺陷。公共侧候选安装验证与最终量化进行中。
