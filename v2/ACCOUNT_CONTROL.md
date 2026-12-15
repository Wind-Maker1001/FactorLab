# Offline account controls

Use `p = host.portfolio` or a standalone `Portfolio`. `p.stop(now)` blocks the account; `p.halt(now)` also supersedes STOPPED. `p.clear_stop(now)` and `p.clear_halt(now)` return only the corresponding state to RUNNING. A stop cannot downgrade a halt. `p.resume(now)` is order recovery, not permission to restart trading. Inspect `p.account.control` and `p.account.control_time`; older journals and checkpoints default to RUNNING and −1.

Controls use nondecreasing integer UTC seconds and consume no decision slot. The release timestamp is eligible if not already decided. Account transitions do not change instance pauses, bindings or private state.

Both blocked states suppress dispatch, switches, order recovery and cancellation. `p.reconcile(now)` explicitly imports venue facts without sending or querying absence. An external synthetic venue can still fill outstanding orders; stopping is neither cancellation nor liquidation. A local READY order has no sending record and is terminated as `unsent` in the same journal transaction as the stop or halt. UNKNOWN, LIVE and outstanding fill obligations retain their reservations until resolved by evidence. Clearing the state does not itself dispatch anything.
