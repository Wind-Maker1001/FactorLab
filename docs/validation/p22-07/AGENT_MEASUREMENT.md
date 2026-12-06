# Real Agent paired measurement

## Fixed setup

Both arms use the existing CC client, configured model `gpt-6.1-sol`, high effort,
35-turn cap, 900-second process-tree timeout and fresh sessions. Research inputs
are copied from the same controlled fixture, seed 2206, two strategies, 80 daily
observations, equal/minimum-variance allocation and 32 bootstrap paths. Each arm
submits exactly one batch containing the study and a deterministic replication.
The installed wheel is pinned to commit
`2e06717733684fd3539d2ec3da9f915da266c9af`.

The CLI arm has Read/Write/Bash; the MCP arm has Read/Write and session-local
research MCP tools. Both disable other MCP configuration, slash commands and
session persistence. These interface-specific tool permissions are intentional;
client, model, effort, task and numerical runtime are otherwise held fixed.
The prompt asks for discovery, description, metadata matching, input preparation,
validation, planning, one submission, status, page-size-one traversal, individual
result, comparison and reproduction inspection.

## Completed CLI arm

The batch and both tasks succeeded. The Agent traversed four immutable Tracker
records, including two start snapshots, to the terminal page; compared the two
completed runs; and inspected reproduction without executing it.

| Observation | CLI |
|---|---:|
| Tool calls (including file tools) | 19 |
| Assistant events | 25 |
| Tool argument JSON UTF-8 bytes | 8,441 |
| Tool result content JSON UTF-8 bytes | 78,053 |
| Tool-result error flags | 5 |
| End-to-end wall time | 132.965 s |
| Batch execution time | 15.957 s |
| Native final modelUsage inputTokens | 30,650 |
| Native final modelUsage cacheReadInputTokens | 336,768 |
| Native final modelUsage outputTokens | 3,358 |
| Native reported costUSD | 0.405584 |

The served model matches the configured model. Native final `usage` and aggregate
`modelUsage` differ; the table explicitly uses the latter, not the mostly-zero
per-message usage blocks. Reported cost has `costBasis: unknown` and is not an
independently verified bill. Byte counts serialize captured tool arguments and
result content, not full network traffic. Batched shell calls are not equivalent
to individual research operations.

Both runs were reported comparable, with no issues. Direct parsed comparison of
the two persisted study.json artifacts found exact equality of the entire study,
including protocol identity, daily trajectories, decisions and inference; no
normalization or numerical tolerance was needed. This verifies within-CLI
deterministic replication, not CLI/MCP equivalence. Minimum variance minus equal
allocation had annualized volatility difference +0.0049837091 over 69 paired
observations, risk-reduction p=1 and Holm p=1. The observed direction is adverse
to the proposed risk reduction. The qualification remains SYNTHETIC /
CONDITIONAL_SYNTHETIC and FIXED_RETURN_REPLAY. This is interface acceptance, not
historical market evidence or strategy admission.

## Preserved failed pilot

Before the paired runtime was corrected, a separate CLI pilot failed on missing
scikit-learn before either task produced a recorded outcome. The research state
was FAILED despite client exit 0. It consumed 16 tool calls, 20 assistant events,
118.497 seconds end-to-end, 6,378 argument bytes and 50,179 result bytes, with five
tool-result error flags. Native modelUsage reported 22,672 input, 250,112 cached
input and 2,587 output tokens, costUSD 0.303091. These costs are retained rather
than folded into or hidden behind the successful fresh CLI arm.

The missing dependency came through the existing HAC inference import into model
training modules. The experiment environment was corrected for both fresh arms;
no statistical implementation was changed.

## MCP arm: timed out before submission

The MCP session reached the 900-second timeout (900.692 seconds measured), with
13 tool calls, 17 assistant events, 1,853 argument bytes, 24,037 result bytes and
six tool-result error flags. No batch state or recorded research outcome was
created. Its final native completion/modelUsage record is absent: aggregate token
usage and cost are UNKNOWN, not zero.

The Agent repeatedly supplied invented discover entry names (`*`, `capabilities`,
`list`, `registry`, `help`, `all`) rather than omitting the optional entry property.
It successfully described cross_strategy and prepared the unchanged manifest,
then its last recorded call was validate. This evidence does not by itself locate
the subsequent stall in the client, provider or transport. The process-tree
timeout retained partial transcript statistics.

The discover tool description has subsequently been clarified with the exact
empty-object listing call and an exact-name description example. That change is
not part of this evaluated wheel and is not counted as a successful retry.

The pair therefore demonstrates a successful CLI workflow and a failed MCP
workflow, not complete cross-arm numerical equivalence. Lower MCP byte/call counts
reflect incomplete work and cannot support an efficiency or token-savings claim.
CLI remains the demonstrated working entry for this task. A fresh complete pair
is required before making a positive MCP workflow-utility conclusion.

## Bounded corrected discovery probes

Two subsequent read-only probes used the same client/model/effort and a 180-second
cap. They retain separate exclusive transcript files, and are explicitly marked
DISCOVERY_PROBE rather than full-workflow measurements.

| Installed commit | Calls | Assistant events | Argument bytes | Result bytes | Error flags | Wall seconds | Outcome |
|---|---:|---:|---:|---:|---:|---:|---|
| efefc1ab | 8 | 12 | 197 | 6,298 | 4 | 180.540 | TIMED_OUT |
| e665ee30 | 4 | 4 | 166 | 5,466 | 0 | 180.596 | TIMED_OUT |

The first probe still invented entry names. Its native client initialization
listed no data tool, although direct SDK tools/list exposed it. The data schema
used top-level oneOf. The next installed commit removed that combinator, retained
exactly-one-source validation in the existing shared service, and split discover
(empty object) from describe (required exact entry). No business aliases were
added. These are interface/schema changes; the original full-workflow prompt was
not revised into a new CLI baseline.

The final probe correctly called discover {}, describe cross_strategy, data with
returns requirements, then validate. Captured results confirm successful capability
listing, description and EXACT_MATCH metadata-only matching. No validate result
was captured before timeout. Direct installed validation of the same absolute
manifest completed successfully. The cause of the missing client-visible response
is unresolved; neither an adapter deadlock nor a provider fault is established.
The native discovery response was persisted by the client as an oversized output
(about 49.4 KB); the visible-byte metric counts its preview/reference, not the full
payload. Therefore those bytes do not represent total protocol traffic.

Both probes lack final aggregate usage/cost records: token usage and cost are
UNKNOWN. No Runner submission occurred, no corrected full CLI/MCP pair was
launched, and no cross-arm financial equivalence is claimed. Further paid probes
were stopped after the second bounded attempt. The optional adapter remains
experimental for this client/model combination; CLI is the primary research
interface. Full MCP Agent acceptance is not complete.

Raw original failure and probe transcripts remain in distinct local evidence
directories and were not overwritten. They are not published because native
client records include private machine/session context. Public tables retain
failed attempts and timeouts rather than presenting partial-work metrics as wins.
