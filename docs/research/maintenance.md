# 周期维护

维护 CLI 使用已安装包的 `factorlab.maintenance` entry-point 注册表。新增维护对象提供 `provider(registry, configuration)`，注册处理器和可选日历，再返回合同；公共协调器无需修改。

```text
factorlab-maintenance tick --config <config.json> --store <maintenance.sqlite> --output <jobs-directory>
factorlab-maintenance status --config <config.json> --store <maintenance.sqlite> --output <jobs-directory>
```

持久化数据库和输出目录必须位于长期保留的研究端磁盘。不要共享 SQLite 到远程文件系统。每次 tick 有界；Windows 常驻触发使用 `tools/research/schedule_maintenance.ps1`，显式绑定已安装研究 wheel 的 Python、配置、数据库、输出目录与任务名。任务使用 `IgnoreNew` 和 `StartWhenAvailable`，协调器同时复用进程所有的 controller lock。

## 注册合同

合同包含 `schema_version=1`、`id`、`version`、`trigger`、`nodes` 与 `configuration`。节点按拓扑顺序声明 `id`、`handler`、`version`、`depends_on`、`parameters`、`resources={cpu,memory_mb}`、`retry={attempts,backoff_seconds}`。

触发支持：
- interval：`start`、`seconds`、`catchup_limit`；每次有界发现尚未持久化的周期。
- calendar：`start`、已注册 `calendar`；日历返回稳定 `period`、`due_at`、`knowledge_cutoff`、可选 `deadline`。
- event：`start`、`event`；输入事件使用稳定 `period` 和上述时间字段。

显式时刻必须带时区。合同版本改变代表新维护定义；补充快照路径不改变已发现周期，也不改变已经冻结的任务输入。

处理器接口：
- `prepare(context) -> Work(inputs, parameters, payload)`：验证数据及知识截止并产生不可变计算身份；依赖结果在 `context.dependencies`。`inputs` 和 `parameters` 决定共享计算键，`payload` 存执行位置等非计算绑定。
- `recover(work, directory, operation) -> receipt | None`：先核对既有外部事实。仍执行或等待激活抛 `NotReady`；无既有结果返回 `None`。
- `execute(work, directory, operation) -> receipt`：副作用必须接受稳定 `operation` 并可在中断后重查；计算任务交给已有 Research Runner。

`NotReady` 不花费失败重试；`Retryable` 使用有界指数退避；`ValueError` 表示永久合同拒绝。未声明的异常向调用端传播，保留中断位置供下一次核对。工件收据应记录类型、版本、内容身份、有效期和生效边界；类型语义及自动迁移能力属于注册处理器，不由公共调度器推断。

## V179/V182

已注册 provider 为 `ridge`。配置顶层：`provider`、`resources={cpu,memory_mb,workers}`、`configuration`。训练在研究端，不能在小型 Azure 交易实例上配置此 provider 执行训练。

configuration 绑定：`id`、`start`、commit-pinned wheel 的 `commit`、`snapshot_root`、`baseline_artifact_path`、本地 `releases`、`consumers` 和 `owner`。消费者各提供 `strategy=v179|v182`、现有 `instance_id/account_id/capital`；`expected_active` 可省略，由远程 owner 首次准备时捕获并持久化。显式历史补跑可配置 per-period `baselines`，不能复用当前数据冒充历史。

快照位置为 `<snapshot_root>/YYYY-MM/snapshot.json`，也可用 `snapshots` 显式映射。快照声明 `benchmark_series="^SP500TR"`、`available_at`、`knowledge_cutoff`，以及 `inputs`：八原证券和 `^SP500TR` 到相对 parquet 路径的映射。文件须包含首个交易日的完整 close，不包含知识截止后的交易日。配置 `research_history_root` 时，消费者在冻结前从原研究 Yahoo 来源自动追加新会话，保留原历史行，以重叠区调整因子验证口径；不一致则拒绝，不改写历史。采集保留原响应、URL、取得时间与摘要，核对缺失交易日。没有配置自动采集时，快照由既有数据准备链提供；未到达时等待，不训练旧月份。

owner 配置绑定实际 `database/releases/ssh_host/ssh_identity/python`；可指定 `ssh_known_hosts`、单独安装的轻量 `helper_path`，以及服务账户运行设置。只上传冻结包并请求原部署控制器，不启动新 owner，不替换运行时服务。更新需要完整 AST/历史工件兼容验证，拒绝时保留原活动包和账本。

模型生成、发布与实例激活是不同事实。真实运行须分别保留 Runner/Tracker 收据、共享工件身份、两包发布身份及实例激活结果。下一周期日历验证不能代替未来标签成熟后的真实训练。
