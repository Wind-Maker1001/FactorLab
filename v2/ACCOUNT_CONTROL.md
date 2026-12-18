# Offline account controls

## Dispatch on upgrade to 2.65.0

Before each first send, a READY buy is held if available funds are negative or any pending sell for the same symbol has a limit at or below the buy limit. Zero available funds alone does not block the send. A held buy stays READY with its reservation; this does not stop recovery or eligible reductions. For a reduction, owner allocations must cover the order quantity exactly. Subtract all pending sales of that symbol, including this order, from each owner's position. No owner may go short, and pending buys do not count as holdings.

Use `p = host.portfolio` or a standalone `Portfolio`. `p.stop(now)` blocks the account; `p.halt(now)` also supersedes STOPPED. `p.clear_stop(now)` and `p.clear_halt(now)` return only the corresponding state to RUNNING. A stop cannot downgrade a halt. `p.resume(now)` is order recovery, not permission to restart trading. Inspect `p.account.control` and `p.account.control_time`; older journals and checkpoints default to RUNNING and −1.

Controls use nondecreasing integer UTC seconds and consume no decision slot. The release timestamp is eligible if not already decided. Account transitions do not change instance pauses, bindings or private state.

`host.status` reads one committed journal snapshot per market. For each pending order, `send_before` is the submission deadline, not the expiry of an accepted order. `tif` and `end` describe order validity. A LIVE GTC order with `end: null` can remain reserved after `send_before`, including across midnight. Times are UTC seconds. An omitted key means the journal projection lacks that evidence; an explicit null is a recorded value. Neither a deadline nor a missing field proves cancellation or releases a reservation.

Both blocked states suppress dispatch, switches, order recovery and cancellation. `p.reconcile(now)` explicitly imports venue facts without sending or querying absence. An external synthetic venue can still fill outstanding orders; stopping is neither cancellation nor liquidation. A local READY order has no sending record and is terminated as `unsent` in the same journal transaction as the stop or halt. UNKNOWN, LIVE and outstanding fill obligations retain their reservations until resolved by evidence. Clearing the state does not itself dispatch anything.

A control request takes effect on commit. If another writer holds the market lock and the request fails, the existing worker can still send. `host.status` shows committed `control` and `instances[owner].paused`, not queued or failed requests. Pausing an instance suppresses new strategy decisions for it, not recovery or first send of its existing READY orders.

`host.retire-plan.preview` is read-only and limited to local simulations. For the specified decision and complete original child set, `ready: true` means every child is `CONFIRMED_UNSENT` or `LOCALLY_RETIRED`. It can remain true after a stop or halt closes every child. Inspect each child's `status` and `evidence`; `NOT_PROVEN_UNSENT` does not prove transmission. The preview neither authorizes dispatch nor retires orders. Compare it with `host.status` only at matching `asset`, `simulation_id` and `seq`.
