# Application health publication

Each VM replaces one block blob every minute in the private
`factorlab-app-health` container. A separate cloud timer reads both blobs and
sends major faults and confirmed recoveries through an integrated ACS Email
adapter using the watcher's managed identity. The publisher reads application health snapshots
through the existing health evaluators. It runs in a separate systemd service
without any dependency from a trading service. The watcher can raise a
publication fault while either VM is unreachable.

## Status contract for Dot

| Node | Unsigned HTTPS read URL | Expected role |
| --- | --- | --- |
| demo-01 | `https://<account>.blob.core.windows.net/factorlab-app-health/demo-01.json` | `PRIMARY` |
| arm-01 | `https://<account>.blob.core.windows.net/factorlab-app-health/arm-01.json` | `STANDBY` |

Use a Microsoft Entra bearer token with scope
`https://storage.azure.com/.default` and request header
`x-ms-version: 2023-11-03`. For Dot's existing certificate client, use its
existing client assertion with the Storage scope. Read the expected node's
URL from trusted configuration.

The deployed account is `flp23healthc2fde7`. The existing Dot application
`9ffd03ba-ee3c-4b30-bcd2-69ec6a444137` has container-scoped Blob Data Reader
assignments for both the status container and `factorlab-app-health-monitor`.
Read the durable incident state with authenticated
`GET https://flp23healthc2fde7.blob.core.windows.net/factorlab-app-health-monitor/watch.json`;
its `demo-01/PUBLICATION`, `demo-01/APPLICATION`, `arm-01/PUBLICATION` and
`arm-01/APPLICATION` entries contain `incident_id`, `revision`, `reported`
and `pending` events. An empty pending list is not a notification delivery receipt.
A missing outbox before first execution is not a healthy-node verdict.

Classify HTTP 401 as token/audience authentication failure, 403 as denied
permission, 404 as missing state, 429 as throttling, and transport/5xx as
unavailable. None establishes application health. Do not follow redirects
with bearer credentials. Expired or invalid status is UNKNOWN, never HEALTHY.
The registered Dot certificate expires on `2027-03-02T18:41:41Z`; renewal
and a cloud certificate-authenticated Storage read receipt are required
before claiming external acceptance. The private key stays in Dot's cloud
credential location.

Each version-1 receipt has `node`, `role`, `sampled_at_utc`,
`valid_for_seconds` and `applications`. Authenticate the GET and compare
the returned schema, node and role with the requested object and the
reader's trusted deployment configuration. The table gives the default
roles. For a planned role change, explicitly configure the new expected
roles in the watcher and Dot to match the publishers. Reject timestamps
more than 30 seconds ahead and treat a sample at least 180 seconds old as
expired. Use UTC from the running reader.

Read both nodes independently. An authentication, HTTP, timeout or network
failure yields `STATUS_READ_UNAVAILABLE`. A missing blob yields
`STATUS_MISSING`, invalid data yields `STATUS_INVALID`, a mismatched role
yields `STATUS_ROLE_MISMATCH`, and an expired sample yields `STATUS_EXPIRED`.
Each is a `PUBLICATION` fault with `application_health` set to `UNKNOWN`.
The watcher can deliver these events while its separate outbox and the relay
are available. An outbox read or write failure surfaces as a watcher error.

Applications are `binance`, `alpaca` and `tradfi`. Each contains service
status, market freshness, trading connectivity, reconciliation, risk and
fixed fault-code lists. `REST_REACHABLE` records recent signed REST evidence
from Binance reconciliation. Binance readiness comes from its existing
evaluator, including the V2 instance fleet and disabled legacy grid. Operational
market/account freshness uses the existing 90-second observation window; the
five-second order-admission checks remain unchanged. A running worker whose
operational evidence is current but whose instantaneous admission is blocked
publishes `READINESS_BLOCKED` without promoting that condition to a major
application fault. UNKNOWN orders and actual account recovery failures retain
their independent protection and alert paths. A
`BINANCE_PROTECTION_STOP` alert identifies a current process reporting
`HALTED` or the failed unit invocation's `SAFETY_BLOCKED` refusal record.
The publisher sends the fixed code and keeps journal messages on the VM.
Alpaca reports its trade stream and the market
calendar's closed state. Its `reconciliation` describes account recovery only.
The additive Alpaca fields `strategy_state` and `execution_state` project
allowlisted runtime states; absent or unrecognized states are `UNKNOWN`.
`task_reconciliation` is independent: `RECONCILE_REQUIRED` preserves an
execution reason of that name, a reconciling execution, or a strategy
(including an instance) requiring previous-task reconciliation. This is a
major `ALPACA_RECONCILE_REQUIRED` fault even outside market hours and even
when the account is recovered. Only an explicit `COMPLETE` execution supplies
`RECONCILED`; explicitly disabled execution supplies `NOT_APPLICABLE`.
Other task states remain `UNKNOWN`, not inferred from account recovery.
No task identities, symbols, instance identities or raw reasons are published. Binance's budget gate supplies the reported Binance
risk value. The Alpaca health receipt has no separate risk assessment, so
its risk is `UNKNOWN`. The TradFi observer supplies no trading or risk
assessment. Its quote health is visible even when stale outside trading
hours. A masked, inactive application on the standby node is expected and
has `NOT_APPLICABLE` trading dimensions. The receipt projects only the
listed fields and enumerated values.

## Isolated execution acceptance API

`POST /api/watcher-diagnostic/{test_id}` accepts a UUID test identifier.
The HTTP binding does not require a Function Key. Deployment must first
apply platform-enforced Entra authentication with an exact tenant, API
audience, client application allowlist and principal object-ID allowlist.
No diagnostic route may be excluded from platform authentication. Reject
unauthenticated requests with 401 and authenticated unauthorized callers
with 403 before they reach function code. Restore a key-protected package
before disabling platform authentication during rollback.

The response identifies the runtime InvocationID and start/end UTC times.
Storage probes use the Function's own system-assigned identity, not the
caller's identity. They retain ETags, Storage request IDs, HTTP status and
non-secret identity claims. The package read probe hashes an existing
immutable private deployment object. Outbox create/read/conditional-update
and delete-denial probes use a unique diagnostic object; the status-write
denial probe also uses an isolated name, never a production node object.
This latter probe proves container-level denial for that isolated path,
not an attempted overwrite of a production receipt. The health state
machine runs in memory with notification delivery disabled.

Linux deployment ZIPs must grant runtime read access to files and traversal
access to directories. Use `deploy/azure/health_package.py` to normalize
archive permissions before uploading an immutable package. A successful
upload does not establish that the runtime can read the mounted files.

`POST /api/email-acceptance/{test_id}/{stage}` uses the same enforced Entra
allowlists and accepts only the deployment's `FACTORLAB_EMAIL_ACCEPTANCE_ID`.
Stages are `fault` and `healthy`; two distinct healthy samples confirm recovery.
The real state machine, conditional outbox and ACS adapter run against an
`email-acceptance/<test_id>/` prefix, never production node objects or `watch.json`.
Acceptance and production share the configured watch account/container's quota
ledger. Responses distinguish provider acceptance, send-operation success and
external delivery confirmation and include the real InvocationID. Remove the
acceptance ID setting when acceptance ends; the route then returns 404.

## Azure and mail configuration

- Reuse a suitable Hot LRS Blob account with private containers and
  authenticated network reachability from both VMs, the watcher and Dot.
  Create `factorlab-app-health` for the two receipts and
  `factorlab-app-health-monitor` for the watcher's durable outbox.
- Give each VM's system-managed identity the blob write DataAction at the
  status container scope, restricted with an Azure ABAC blob path condition
  to its own object. Give Dot's existing principal `Storage Blob Data Reader`
  at the status container scope.
- Give the watcher identity status-container read access and read/write
  access to its outbox container. Keep Functions host and package access
  on its approved host storage, away from unrelated shared data. Use the
  identity-based `AzureWebJobsStorage` connection and deployment storage
  authentication. [Container RBAC](https://learn.microsoft.com/azure/storage/common/storage-auth-aad-rbac-portal)
  and [blob path conditions](https://learn.microsoft.com/azure/storage/blobs/storage-auth-abac-examples)
  describe the scopes. The Timer schedule monitor calls Create Container
  before writing schedule status even when `azure-webjobs-hosts` already
  exists. Its container write grant must remain host-container-scoped;
  do not add host management permissions to the application outbox role.
  Container write also permits host-container property/metadata updates,
  not only creation.
- Assign the watcher MI a custom role with only CommunicationServices
  Read/Write at the dedicated ACS resource. This is resource-scoped minimum
  RBAC, not strict send-only. No keys or client secrets are used.
- Configure fixed `FACTORLAB_ACS_ENDPOINT`, `FACTORLAB_ACS_SENDER` and
  `FACTORLAB_ACS_RECIPIENT`. Subjects identify the health transition; the
  body contains the published event, never trading/account records.
- Keep provider acceptance, send-operation success and recipient delivery
  separate. A successful send operation acknowledges the watcher event,
  while its independent audit remains in `email/<transition SHA256>.json`.
  Only a correlated provider delivery report or recipient receipt establishes
  actual delivery. Dot's mail trigger must validate sender authentication.
- The adapter uses REST API 2025-09-01. Persist the original request body,
  operation ID, Repeatability-Request-Id and IMF-fixdate Repeatability-First-Sent
  before POST. After uncertainty query the original operation first; a 404
  permits at most one identical replay within five minutes. An unresolved
  operation is retained as DELIVERY_UNKNOWN, never resent with fresh IDs.
  FAILED and DELIVERY_UNKNOWN terminate that queue item without setting
  `reported=true`; the independent audit remains queryable under its original
  transition identity. Later faults, escalations and confirmed recoveries can
  proceed. Recovery is sent even when the preceding fault operation failed or
  remained unknown; it does not assert that the preceding mail was delivered.
- The shared conditional quota ledger caps POST at 5/minute, 10/hour and
  120/month, including retries; status reads at 10/minute and 20/hour.
  Each transition permits at most two POSTs and four status reads. Quota
  minute/hour exhaustion defers for one hour, retaining pending events. Monthly
  POST exhaustion schedules the next attempt at 00:00 UTC on the first day of the
  next month, without hourly retries. It does not block GET reconciliation of an
  uncertain send. Pending identity and audit are retained; no automatic deletion
  or unlimited retries.

Dot treats mail as a wake-up signal. It deduplicates repeated `event_id`
values and records a verified logical transition by
`(incident_id, kind, revision)`. The initial `FAULT` uses revision `0`;
`ESCALATION`, `RECOVERY` and a recurrent `FAULT` use increasing revisions. While an application incident remains open, a sample with
any major code first seen in that incident queues an `ESCALATION` with the
next positive revision. The escalation carries the major codes from that
sample. A code that drops out and returns during the same incident keeps
its existing coverage. The watcher persists transitions before delivery
and sends them in order within each incident. Outbox writes use the read
ETag with `If-Match`, or `If-None-Match: *` for initial creation. A conflicting
write fails the invocation before its next send; the next timer invocation
reads current durable state. The ACS path retains nonterminal pending events,
even after their ten-minute wake-up validity expires. Watcher outcomes expose
queue `disposition` separately from `delivered`, which denotes send-operation
success, not recipient delivery. A crash after a terminal operation audit but
before watcher acknowledgement reuses that audit to advance the queue,
not a new POST. The generic webhook path retains its existing expiry renewal
and at-least-once acceptance semantics for other callers.

Dot discards an expired notification and fetches the current blob before
acting on a live notification. A `PUBLICATION` fault is confirmed when an
authenticated, current receipt with the configured role cannot be verified.
An `APPLICATION` fault or escalation requires a current receipt with major
codes. The watcher confirms recovery after two current samples with strictly
increasing timestamps and with the respective fault clear. Duplicate and
older samples do not advance recovery or create escalations. An unknown
application sample preserves the incident and resets the recovery count,
including when a recovery notification is awaiting delivery. Confirmed
recovery is queued after unsent fault and escalation notifications. In the
ACS retained path, recurrence preserves an already queued recovery and appends
a new FAULT revision, since the recovery may already have reached ACS. Original
operation queries continue even when current observations are unknown. Publication
recovery confirms that fresh samples resumed. The applications can still
report faults in those samples.

## Installation

Install the source under `/opt/factorlab-app-health/src` and use Python
3.13 or 3.14 with the execution dependencies for the health evaluators.
Install `deploy/systemd/factorlab-app-health-publish.service` and provision
a root-owned `/etc/factorlab-app-health/publisher.env` from the example.
Set the appropriate node, role, Python interpreter and approved account.

The publisher excludes trading and disaster-recovery credentials, including
`/etc/factorlab-alpaca-paper` and `/etc/factorlab-dr`, from its mount namespace.
Health projections remain read-only binds; do not expose credential directories
through source-path drop-ins. Exercise the sandbox with synthetic fixtures on a
Linux host with a system systemd manager:

```sh
sudo env FACTORLAB_TEST_SYSTEMD_NAMESPACE=1 python3 tests/integrations/test_app_health_publish_systemd.py
```

This opt-in test uses transient units and an isolated synthetic root, compares
secret readability before and after the exclusions, and verifies readable but
unwritable health projections without running the publisher.

- On the primary node, install `app-health-source-paths.example.conf` as
  a drop-in for the publisher, substituting the three paths from the
  effective local health units. Resolve `FACTORLAB_DEMO_STATE_ROOT`,
  `FACTORLAB_ALPACA_STATE_ROOT` and the TradFi `--state-root` from the
  installed services and their drop-ins. The publisher's mount namespace
  exposes only those three receipts under the health source directory. Install
  `app-health-demo-trigger.conf` as a drop-in for
  `factorlab-demo-health.service` to reuse its existing minute timer.
- On the standby node, enable `factorlab-app-health-publish.timer`. It
  verifies that all three application units are both inactive and masked
  each minute. The timer runs the standalone publisher.
- Reload systemd and establish fresh samples from both nodes. Enable the
  watcher after proving authenticated reads for both blobs. Stage contents
  of `deploy/azure/app-health-watch` at the root of the Function deployment
  package. Include the same revision's `src/factorlab` as the package's
  `factorlab/` directory. Install the specified `requirements.txt`
  dependencies with the Functions Python build process. Set
  `FACTORLAB_HEALTH_ACCOUNT`, `FACTORLAB_ACS_ENDPOINT`,
  `FACTORLAB_ACS_SENDER` and `FACTORLAB_ACS_RECIPIENT`. To use a separate account for watch state,
  set `FACTORLAB_WATCH_ACCOUNT`. Container overrides are available via
  `FACTORLAB_HEALTH_CONTAINER` and `FACTORLAB_WATCH_CONTAINER`.
  To override the default roles, set `FACTORLAB_HEALTH_EXPECTED_ROLES`
  to a JSON object naming both nodes, for example
  `{"demo-01":"STANDBY","arm-01":"PRIMARY"}` for a planned switch.
  [Functions package deployment](https://learn.microsoft.com/azure/azure-functions/functions-deployment-technologies)

Use isolated status and outbox containers with a test mail subject for
acceptance. Start with fresh authenticated samples from both VMs. Use a
documented existing protection stop to verify the fault path. Use the
isolated status publication to expire one sample while the cloud timer
keeps running. Present a duplicate, then publish two distinct fresh
samples to verify one recovery. Record the event IDs, transition keys and
authenticated GET verdict in the cloud receiver. Roll back with the
standby publication timer, the cloud timer and the primary publisher's
trigger drop-in. Reload systemd to apply the drop-in change.
