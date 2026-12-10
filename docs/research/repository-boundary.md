# 公共基础设施与科研项目

## 两个仓库

FactorLab 提供可独立安装的公共基础设施：数据资格与金融合同、因子/模型/组合、金融统计、回测与执行、交易恢复、研究编排和运维。`factorlab-research` CLI、Runner、Tracker、Catalog、Batch/Dispatch/Selection/Process/Records、正式注册的金融研究入口仍由 FactorLab 提供。

私有 [FactorLab-Research](https://github.com/Wind-Maker1001/FactorLab-Research) 保存具体项目、冻结复现和专用工具，导入名为 `factorlab_research`。它通过明确提交绑定的 FactorLab 安装包使用公共能力；公共仓库不安装、不导入科研包。两个仓库不通过 submodule、共享可变源码或 `sys.path` 连接。

双仓库分离、科研仓库目录治理及既有历史科研资产保全已完成；这不等于公共模型策略已全部解耦。科研仓库的结构与依赖 pin 以其当前 README、迁移映射及安装声明为准，公共文档不另行指定 pin。

## 当前项目入口

科研仓库按其 README 安装后，可在任意外部工作目录使用：

```sh
python -m factorlab_research.market_structure --help
python -m factorlab_research.market_structure --output /absolute/path/to/new-output
```

这是合成软件演示，仍为 `REAL_RESEARCH_BLOCKED`，不授予交易或数据资格。迁移的项目工具以 `python -m factorlab_research.tools.research.<工具名>` 或 `factorlab_research.tools.data.<工具名>` 调用。它们仍要求各项目的显式授权输入；私有仓库不赋予数据再分发许可。

初次分离的[逐文件迁移映射](https://github.com/Wind-Maker1001/FactorLab/blob/25b3004eb7050bf23e7e52bb3f3c031349b1f118/docs/validation/audit-r05/migration-map.json)及[保留资产](https://github.com/Wind-Maker1001/FactorLab/blob/25b3004eb7050bf23e7e52bb3f3c031349b1f118/docs/validation/audit-r05/retained-assets.json)保持历史身份；后续 R05B 台账从[历史档案](../validation/history/README.md#docs-cleanup)恢复。正式操作指南仍使用的工具、Colab controller/wheel/resource 链及科研专属输入尚未闭包的入口保持原位。

## 历史复现

本次分离的源提交为 `92ce9300d1c600bede6da6bf8d9f8e0cb05ef48a`。历史文档里的 `factorlab.exploratory.market_structure` 和旧工具路径属于其原提交，不是新安装包的兼容别名。复现既有回执时使用回执记录的原提交、依赖环境及授权输入；需要迁移前工作树时可显式检出上述提交，不用新源码冒充旧冻结身份。

旧报告、失败记录和必要证据由[历史索引](../validation/history/README.md)定位其固定提交或既有档案，不要求常驻主分支工作树。Catalog report/maintenance 的绝对定位符不因文档归档自动迁址；Tracker 的来源迁址仍须满足既有证据锚点合同。文件恢复不等于执行成功、数值等价或金融结论等价。

迁移后市场结构报告使用新科研命名空间的源码路径及内容身份，分别记录科研发行版本和 FactorLab 软件身份。旧 DATA_LIMITED、UNPROVABLE、NOT_IDENTICAL、负结果和非因果对照不因仓库变化而升级资格。

## 完整模型策略解耦待办

下表只明确归属，不迁移当前仍被公共实现、注册入口或测试绑定的资产：

| 暂留内容 | 后续归属与闭包条件 |
| --- | --- |
| V69/V179/V182 原生回放、策略示例与组合执行说明 | 具体策略、参数、研究报告归 Research；公共协议、账户/执行语义保留 FactorLab，先闭合 provider、fixture 与历史回执消费者 |
| Ridge maintenance 的八证券、基准、Yahoo 追加及冻结包发布操作 | 项目运维归 Research；保留公共 maintenance 注册、恢复、资源和生命周期接口，先解除具体项目与现有 provider 的绑定 |
| Alpha、funding-carry、grid、Monte Carlo、计量及信用研究的项目定义和实验材料 | 通用计算、统计、数据资格及 Runner/Tracker/Catalog/Dispatch 保留公共仓库；具体假设、参数与结果归 Research 或既有科研存储，逐项区分公开合同与具体实验 |
| 历史研究工具、冻结配置、来源映射及测试快照 | 以 R05/R05B 台账和当前消费者为依据；历史提交、收据与必要公共测试输入不改名、不重新签发 |

TODO：在后续模型策略解耦阶段逐项闭合上述消费者和部署/复现链；本轮不改变实现、注册接口、Research 结构或依赖 pin。全仓架构评分与完整能力缺口调查属于后续全仓复审，不由文档数量或归档状态推导。
