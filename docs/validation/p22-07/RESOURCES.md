# Optional stdio resource observation

The Windows Python 3.14 installed-wheel observation used MCP SDK 1.30.0 and
`tools/research/measure_research_mcp.py`. These are single observations, not
latency distributions or production sizing recommendations.

| Measurement | Observed |
|---|---:|
| Initialize | 2.5735 s |
| Initialize plus tool discovery | 2.5758 s |
| First capabilities call | 0.0548 s |
| Tools | 10 |
| Serialized tool-list response | 5,956 UTF-8 bytes |
| Serialized capabilities response | 107,445 UTF-8 bytes |
| MCP process-tree RSS | 80,125,952 bytes |
| Processes in measured tree | 3 |
| Idle CPU over 1.0032 s | 0.0% |

The RSS includes the launcher and descendants, not just the Windows Python
launcher. CPU is summed process CPU-time change divided by the observation
window; 100% represents one fully occupied logical CPU. The response size includes
both JSON text content and structured content. It is not a token measurement.
Capabilities are relatively large; this interface does not establish that MCP
reduces discovery payload or total Agent cost.

The endpoint is client-owned and exits with the stdio session. It is not installed
on the production simulation VM and has no listening network endpoint. SDK network
libraries are dependencies, not enabled transports in this adapter.

## Optional dependency and license boundary

`factorlab[research-mcp]` adds `mcp>=1.26,<2`; core installation does not require
it. The observed SDK 1.30.0 declares Python >=3.10 and an MIT license (copyright
2024 Anthropic PBC). The measured Windows dependency closure contains MIT,
BSD-3-Clause, Apache-2.0, MPL-2.0 and Python Software Foundation license metadata.
In particular, certifi reports MPL-2.0, and Windows pywin32 contributes roughly
20.5 MB of installed files. Optional does not mean dependency-free.

The measurement script records each installed distribution's version, declared
license/classifiers and installed file bytes, following active dependency markers.
Those installed-byte totals include package files and are not wheel download size,
process RSS, or incremental disk deduplication. Preserve those machine-readable
records with a reproduced measurement; dependency resolution can change within
the supported SDK range.
