# 公共基础设施与科研项目

## 两个仓库

FactorLab 提供可独立安装的公共基础设施：数据资格与金融合同、因子/模型/组合、金融统计、回测与执行、交易恢复、研究编排和运维。`factorlab-research` CLI、Runner、Tracker、Catalog、Batch/Dispatch/Selection/Process/Records、正式注册的金融研究入口仍由 FactorLab 提供。

私有 [FactorLab-Research](https://github.com/Wind-Maker1001/FactorLab-Research) 保存具体项目、冻结复现和专用工具，导入名为 `factorlab_research`。它通过明确提交绑定的 FactorLab 安装包使用公共能力；公共仓库不安装、不导入科研包。两个仓库不通过 submodule、共享可变源码或 `sys.path` 连接。

## 当前项目入口

科研仓库按其 README 安装后，可在任意外部工作目录使用：

```sh
python -m factorlab_research.market_structure --help
python -m factorlab_research.market_structure --output /absolute/path/to/new-output
```

这是合成软件演示，仍为 `REAL_RESEARCH_BLOCKED`，不授予交易或数据资格。迁移的项目工具以 `python -m factorlab_research.tools.research.<工具名>` 或 `factorlab_research.tools.data.<工具名>` 调用。它们仍要求各项目的显式授权输入；私有仓库不赋予数据再分发许可。

完整路径与暂缓原因见 [逐文件迁移映射](../validation/audit-r05/migration-map.json) 和 [保留资产](../validation/audit-r05/retained-assets.json)。正式操作指南中仍使用的工具、Colab controller/wheel/resource 链及科研专属输入尚未闭包的入口保持原位。

## 历史复现

本次分离的源提交为 `92ce9300d1c600bede6da6bf8d9f8e0cb05ef48a`。历史文档里的 `factorlab.exploratory.market_structure` 和旧工具路径属于其原提交，不是新安装包的兼容别名。复现既有回执时使用回执记录的原提交、依赖环境及授权输入；需要迁移前工作树时可显式检出上述提交，不用新源码冒充旧冻结身份。

旧报告、失败记录和必要证据继续保存在本仓库，[历史索引](../validation/history/README.md) 的保全与恢复入口不变。Catalog report/maintenance 的绝对定位符没有迁址；Tracker 的来源迁址仍须满足既有证据锚点合同。

迁移后市场结构报告使用新科研命名空间的源码路径及内容身份，分别记录科研发行版本和 FactorLab 软件身份。旧 DATA_LIMITED、UNPROVABLE、NOT_IDENTICAL、负结果和非因果对照不因仓库变化而升级资格。
