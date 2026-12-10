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

## 通用模型 provider

`provider="models"` 运行于安装 commit-pinned 研究 wheel 的研究端。配置顶层沿用 `resources` 和 `configuration`；后者包含 `id/version/start/commit`、显式 `periods`、`models`、`node_resources`、`retry`、`timeout_seconds`，以及可选 `ensembles/consumers/publication_root`。

每个周期声明 `period/due_at/knowledge_cutoff`。每个模型声明资源及 `snapshots={period: snapshot_path}`。快照包含 `available_at/knowledge_cutoff/training_cutoff`、`train.inputs`、`infer.inputs`、`freeze`、`model_valid_until/prediction_valid_until`。inputs 路径相对快照目录，definition 及数据按摘要固定。训练 inputs 为 definition/data；重用已有工件时为 definition/checkpoint/training，checkpoint 是包裹原保存字节的 tensor-only NPZ，training 是原训练证据。重用路径不拟合模型。FactorScore 声明 `kind="factor_score"`，使用固定权重初始化节点，不调用 fit/train、不生成训练 worker 或 TrainingResult；其 ModelSpec seed 必须为 null（不适用）。freeze 参数见 `freeze_trained_model` API；GRU 输入要求由 ModelSpec 解析。

Runner 任务 `entry="model_lifecycle"` 支持 `stage=train|infer|fuse`。训练 definition 包含 ModelSpec、输入摘要、显式日历及 Train/Validation keys、decision cutoff、成熟标签边界和标签列；推断 definition 包含 target keys、decision times、原工件身份及 provenance。历史重用显式声明 qualification 和 replay_available_at，实际生成及可用时间仍取真实时钟。当前维护执行仅支持 CPU；CUDA 配置明确拒绝，不能绕过 Runner 的 GPU 预算准入。

Runner 输入在各 job 的 submission 目录以硬链接准备，manifest 和生成定义不写回源快照，也不复制完整面板；源输入与 job 输出须位于同一文件系统。模型冻结身份独立于账户；预测身份另绑定模型和推断输入。模型有效期绑定冻结结果，推断快照不能续期。可选 `models.<name>.selection={period: definition}` 声明旧候选，definition 包含 `rolling/decisions/universe/candidates`；每个候选声明 receipt 路径、身份及两项有效期。先剔除过期候选，再执行模型级 rolling 选择；不逐证券回填。选择结果保持原回执身份。

融合声明固定 EnsembleDefinition、当期 universes 和 resources；不学习权重。消费者声明 `source/kind/root/periods`，`ensemble_targets` 的周期参数包含 signal_dates、decisions、rolling_definition、expected_universe 及 Top-K 参数。发布按稳定 operation 不覆盖写入；目标构建不代表实例激活。`inactive` 消费者保持等待。通用预测回执不是 V179/V182 的 Ridge Python 策略包，不得直接替换其发布入口。

## V179/V182

以下为仍与公共 `ridge` provider 绑定的具体项目操作说明，暂留以服务现有消费者，不表示已完成模型策略解耦。证券、基准、历史数据追加、参数及项目发布运维归 Research；公共注册、恢复和生命周期合同保留 FactorLab。待迁移范围见[仓库边界](repository-boundary.md#完整模型策略解耦待办)。

已注册 provider 为 `ridge`。配置顶层：`provider`、`resources={cpu,memory_mb,workers}`、`configuration`。训练在研究端，不能在小型 Azure 交易实例上配置此 provider 执行训练。

configuration 绑定：`id`、`start`、commit-pinned wheel 的 `commit`、`snapshot_root`、`baseline_artifact_path`、本地 `releases`、`consumers` 和 `owner`。消费者各提供 `strategy=v179|v182`、现有 `instance_id/account_id/capital`；`expected_active` 可省略，由远程 owner 首次准备时捕获并持久化。显式历史补跑可配置 per-period `baselines`，不能复用当前数据冒充历史。

快照位置为 `<snapshot_root>/YYYY-MM/snapshot.json`，也可用 `snapshots` 显式映射。快照声明 `benchmark_series="^SP500TR"`、`available_at`、`knowledge_cutoff`，以及 `inputs`：八原证券和 `^SP500TR` 到相对 parquet 路径的映射。文件须包含首个交易日的完整 close，不包含知识截止后的交易日。配置 `research_history_root` 时，消费者在冻结前从原研究 Yahoo 来源自动追加新会话，保留原历史行，以重叠区调整因子验证口径；不一致则拒绝，不改写历史。采集保留原响应、URL、取得时间与摘要，核对缺失交易日。没有配置自动采集时，快照由既有数据准备链提供；未到达时等待，不训练旧月份。

owner 配置绑定实际 `database/releases/ssh_host/ssh_identity/python`；可指定 `ssh_known_hosts`、单独安装的轻量 `helper_path`，以及服务账户运行设置。只上传冻结包并请求原部署控制器，不启动新 owner，不替换运行时服务。更新需要完整 AST/历史工件兼容验证，拒绝时保留原活动包和账本。

模型生成、发布与实例激活是不同事实。真实运行须分别保留 Runner/Tracker 收据、共享工件身份、两包发布身份及实例激活结果。下一周期日历验证不能代替未来标签成熟后的真实训练。
