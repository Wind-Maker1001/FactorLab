# 本地研究控制台

安装 FactorLab 后，在任意工作目录运行：

```powershell
python -m factorlab.console
```

打开 <http://127.0.0.1:8765>；`--port 8766` 可更改端口，监听地址固定为 `127.0.0.1`。Ctrl+C 停止。
默认使用随 wheel 安装的 **SYNTHETIC 合成示例**：中性对象计数、数据质量和故意缺失的证据，不是金融结果，不依赖 Research 或历史归档。
仓库中的 `configs/console/public-research.json` 展示同一示例。界面资源本地提供，无前端构建或额外 Console 运行依赖。

具体研究的配置、数据投影和结果由 [FactorLab-Research](https://github.com/Wind-Maker1001/FactorLab-Research) 管理。通过外部配置接入：

```powershell
python -m factorlab.console --config D:/Research/console.json
```

## 声明式配置（console_schema: 1）

路径相对于**配置文件所在目录**解析，不受工作目录影响。`projects[].root` 必须是已存在的允许根目录，`files` 仅接受显式 basename，不支持通配符或目录遍历。
JSON 投影的来源必须已登记在该项目的文件白名单中。配置是操作者的信任边界，不应加入含凭证或未经授权的供应商材料。

```json
{
  "console_schema": 1,
  "projects": [{
    "id": "example",
    "title": "Synthetic example",
    "description": "SYNTHETIC — not financial results",
    "category": "results",
    "root": "approved-summary",
    "files": ["summary.json", "quality.json", "observations.csv", "REPORT.md"],
    "status": {
      "file": "summary.json",
      "field": ["result", "state"],
      "mapping": {"INPUT_READY": "PARTIAL"}
    },
    "evidence": [
      {"file": "summary.json", "fields": {"count": ["result", "count"]}},
      {"file": "quality.json", "key": "quality", "sha256": "quality_sha256"}
    ],
    "provenance": {"source_commit": "original commit", "original_path": "original report location"}
  }],
  "trackers": [],
  "milestones": []
}
```

- `category` 为 `results`、`quality` 或 `evidence`，决定通用导航分组，默认 `evidence`。
- `status.file` 指定状态来源；`field` 是对象键列表，默认 `["status"]`。`mapping` 仅把明确原始状态映射到规范研究状态，原始状态和来源同时保留。
- `evidence` 按列表顺序组合来源。`fields` 把输出名映射到嵌套对象键列表；空列表选择整个对象。未设置 `fields` 时选择整个 JSON 对象，操作者应确认其公开范围。
- `key` 将所选数据放入嵌套字段；未设置时合并对象顶层字段。输出名应互不冲突。`sha256` 保存原始文件字节的摘要，不对脱敏结果计算摘要。
- 来源缺失时字段为 null，嵌套整个来源为 null，摘要为 null；状态来源缺失为 UNKNOWN。独立的其他来源仍可展示，不回退到归档、不生成图表或金融结果。
- `description` 保存项目自己的研究含义和边界；`provenance` 保存原提交、历史路径及归档定位。它们不触发路径读取或外部请求。

复杂科研计算和项目汇总由 Research 在展示前完成。Console 仅做字段选择、状态映射、摘要和分页展示，无 Python 插件、表达式执行或科研计算引擎。

规范状态为 SOFTWARE_ACCEPTED、RESEARCH_COMPLETED、PARTIAL、BLOCKED、NOT_RUN、UNKNOWN；其他未显式映射的值为 UNKNOWN。
SUCCEEDED 只表示执行成功，不自动升级研究状态。文件存在、修改时间或数值正负不构成状态依据。

## Tracker 与浏览

在 `trackers` 中显式登记本地存储，例如：

```json
{"id": "local-research", "root": "approved-experiments", "project": "example", "strategy": "UNKNOWN"}
```

`project` / `strategy` 是显式分组标签，混合存储应使用 UNKNOWN。记录沿用 ExperimentTracker 的 `experiments/*.json` 和 `runs/*.json`。
控制台复用验证、query、compare 和 reproduction，仅在内存建立索引，不访问持久化 SQLite。没有 run 的定义计入定义数，不生成虚构运行。
比较须来自同一存储并满足既有数据、窗口、标签、成本、样本、评估和资格身份规则。

结果、质量、证据视图按项目展示投影摘要、允许的 CSV、已有 PNG 和 Markdown 报告。CSV 按原列名筛选、分页，保留原始数值精度；空单元格为 null，零不变。
表格 API 的 `id`、`offset`、`limit` 专用于资源及分页；列筛选使用 `filter.<原列名>`，例如 `?id=example:observations.csv&filter.id=row-a&filter.limit=10&offset=0&limit=25`。未知列、未命名空间化的额外参数、重复参数和非法分页均拒绝。
请求最多 20 个参数；表格最多同时启用 17 个列筛选（其余 3 个留给资源和分页），响应中的 `max_filters` 公布该边界。所有列仍可浏览和选择；达到上限时，UI 禁用尚未启用列的非空选项并提示，取消一个条件即可选择其他列。取消条件会删除对应请求参数；空筛选值表示不筛选，不用于选择空单元格。直接请求超过 17 个筛选参数（即使省略分页参数）返回 400，空值参数也占用请求额度。列名和值通过 URL 编码传输，`filter.` 后的完整名称按原 CSV 列名验证，不解释为路径或嵌套字段。
未配置类别或缺失材料明确显示。Markdown 以纯文本打开，不执行 HTML；不存在的报告没有虚构链接。
`milestones` 保存显式快照，不是实时 GitHub/CI 状态；只有 HTTPS GitHub URL 形成外链，不认证、同步或轮询。

## 数据访问与安全边界

- 只有固定 API 路由和启动时登记的资源 ID，不接受任意文件路径或命令。
- 每次读取重新解析真实路径；资源及 Tracker 记录必须留在允许根目录，拒绝符号链接逃逸。
- 单文件读取上限 8 MiB；表格每页最多 100 行。修改文件清单后重启以更新资源目录。
- JSON 通过投影和脱敏读取，不提供原文件下载；CSV、Markdown 和 PNG 必须自行确认可公开。
- 原命令、完整进程环境和产物路径不跟随；常见凭证字段与绝对本地路径被遮蔽。复现展示不是执行或产物完整性认证，`artifact_verification` 为 NOT_RUN。
- 仅 GET 读取，其他方法返回 405；无订单、账户、交易、训练、回测或编辑入口。
- 保持本地 Host / Origin 校验和跨站拒绝，无 CORS；CSP 禁止内联脚本、外部资源、表单和嵌入。错误不返回堆栈或本地路径。
- 不通过代理暴露公网；服务不提供同机恶意进程隔离。

定向验证：`python -m pytest tests/research/test_console.py -q`。

始终保持：`NO LIVE MONEY / PIT_UNVERIFIED / HFQ_UNVERIFIED / FORMAL_ADMISSION_BLOCKED`。
