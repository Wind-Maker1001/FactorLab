# Health operations validation

Date: 2026-12-09. Base: `88437634662f21ccfebf0d79b81be7694afd3162`.

## AUD-H-001

Terminal email failure and unknown delivery must release the affected node/channel queue without claiming send success or recipient delivery. The retained email audit is the authority after interruption between email persistence and watcher acknowledgement. Recovery remains independently reportable when the preceding fault was not successfully reported.

Offline validation on Windows, Python 3.14.0:

```text
python -m pytest -q tests/integrations/test_app_health_email.py tests/integrations/test_app_health_publication.py tests/integrations/test_demo_cloud_backup_systemd.py -k 'not systemd_termination'
71 passed in 1.45s
```

Fake Blob/ACS cases exercised HTTP 400, provider Failed/Canceled, exhausted original-operation queries, expired repeatability windows, HTTP 429, monthly budget denial, process interruption and outbox ETag conflict after terminal audit persistence, and ETag conflicts at claim, budget reservation and terminal audit persistence. Subsequent escalation, recovery and recurrent fault progression were exercised, including recovery after an unsuccessful fault, preservation of a prior successful report, and closure after terminal recovery failure. Original-operation GET and same-request replay coverage remains included. No production notification was sent.

## AUD-H-002

The shipped mailbox backup drop-in now uses the explicit scheduled `--drill-restore` option. Four real argparse cases parsed the complete effective base/mailbox ExecStart and ExecStopPost commands with synthetic environment values. A sentinel stops execution immediately after parsing, before backup dispatch. These cases are included in the 71 passing tests above. Formal callers and documentation were searched for the obsolete standalone `--drill`; no other occurrence required replacement. No backup or restore was executed.

## AUD-H-005

Affected configuration: `deploy/systemd/factorlab-app-health-publish.service`. The additional hidden directories are `/etc/factorlab-alpaca-paper` and `/etc/factorlab-dr`. The existing identity, capability bounding set, other restrictions and read-only health projections remain unchanged.

Actual namespace verification used the local isolated WSL2 `FactorLab-Research` systemd manager, Python 3.12.3, synthetic roots and transient services; never the publisher command.

```sh
FACTORLAB_TEST_SYSTEMD_NAMESPACE=1 python3 -I tests/integrations/test_app_health_publish_systemd.py
```

Result: **1 test passed in 0.139s**, including both baseline and fixed transient units. Baseline paper and DR synthetic secrets were readable. Fixed `/etc/factorlab-alpaca-paper` and `/etc/factorlab-dr` secret reads failed with ENOENT inside their masked directories. Existing demo/legacy Alpaca exclusions also denied reads. All three authorized projections (`cloud-health.json`, `health.json`, `tradfi-health.json`) remained readable and rejected writes in both modes. Root-filesystem writes were denied. The fixed probe ran as UID 0 with `CapEff=0000000000000004` (`CAP_DAC_READ_SEARCH`), retaining the publisher's configured capability rather than weakening test privileges.

The first invocation was blocked by Git Bash path conversion before probe execution. Initial namespace attempts then exposed harness issues: optional host-absolute restrictions did not target the synthetic root; masked child reads produced ENOENT rather than EACCES; MountAPIVFS replaced the synthetic `/run/credentials` fixture. The final harness maps exclusions relative to RootDirectory, recognizes hidden-child ENOENT with an existing directory, and limits secret assertions to the actual synthetic `/etc` fixtures. The deployed `/run/credentials` restriction remains unchanged. Test-only RootDirectory, runtime binds and MountAPIVFS do not alter production configuration.

## Independent review

Separate read-only reviews covered the Outbox/Watcher changes and production callers, and the backup/systemd changes. The Outbox review found no concrete correctness defect and independently ran the focused email suite (29 passed). The backup/systemd review found no privilege widening or parser-execution defect; its identified hidden-file ENOENT assertion issue was corrected in the namespace probe.

No production account configuration, VM, Azure permission or cloud resource is changed. The existing 2 vCPU/1 GiB execution constraint and US$2.50/month (US$30/year) health budget remain unchanged. Alpaca transaction handling and backup verification/retention logic are outside these changes.
