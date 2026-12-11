"""Independent parallelism, execution and filesystem contracts."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from decimal import Decimal

import json

from pathlib import Path

import numpy as np

import pytest

from factorlab.compute.parallel import (
    chunksize_for_tasks,
    create_process_pool,
    recommended_workers,
    single_thread_blas_initializer,
)

from factorlab.research.monte_carlo import _loss_tail

from factorlab.research.monte_carlo.reliability import tail_statistics

from factorlab.strategies.grid import GridConfig

from factorlab.strategies.grid_execution import GridExecution, GridRules

from factorlab.strategies.loader import LoadedStrategy, StrategyWorkerError

from factorlab.trading.contracts import FundingEvent, Market, OrderIntent, OrderType, Side, funding_event_id

from factorlab.trading.control import RiskLimits, TradingController

from factorlab.trading.paper import Instrument, PaperBroker, Quote

from factorlab.trading.storage import PaperStore, decode, dumps

from factorlab.trading.strategy import ClosedBar

D = Decimal


def _worker_read_blas_env(_: int) -> dict[str, object]:
    import os
    import scipy.linalg  # noqa: F401
    from factorlab.compute.parallel import inspect_threadpools

    pools = inspect_threadpools()
    return {
        "OMP_NUM_THREADS": os.environ.get("OMP_NUM_THREADS"),
        "OPENBLAS_NUM_THREADS": os.environ.get("OPENBLAS_NUM_THREADS"),
        "MKL_NUM_THREADS": os.environ.get("MKL_NUM_THREADS"),
        "pools": pools,
    }


def test_paper_store_fast_serialization_is_byte_identical_and_isolates_tampering():
    now = datetime(2026, 6, 1, 0, 0, tzinfo=timezone.utc)
    broker = PaperBroker(
        Market.BINANCE_USDM,
        "acct-byte",
        (Instrument("NVDAUSDT", "USDT"),),
        {"USDT": D("1000")},
        fee_rate=D("0.0003"),
    )
    store = PaperStore(":memory:", continuous_capacity=True)
    try:
        ctrl = TradingController(
            broker,
            store,
            clock=lambda: now,
            limits=RiskLimits(D("500"), D("500"), D("500"), orders_per_minute=20),
        )
        ctrl.quote(Quote("NVDAUSDT", D("132.89"), now))
        intent = OrderIntent(
            Market.BINANCE_USDM, "NVDAUSDT", Side.BUY, OrderType.LIMIT, D("0.04"), D("132.89"), "ord-1"
        )
        ctrl.submit(intent)
        ctrl.fill("ord-1", D("0.04"), D("132.89"))
        fev = FundingEvent(
            account_id="acct-byte",
            tran_id="t1",
            symbol="NVDAUSDT",
            asset="USDT",
            income_type="FUNDING_FEE",
            amount=D("-0.0123"),
            event_time=now,
            source="test",
            event_id=funding_event_id("FUNDING_FEE", "t1"),
            metadata={"rate": "0.0023"},
        )
        ctrl.replay(fev)

        fast_payload = store._dumps_paper_state(broker.state)
        ref_payload = dumps(broker.state)
        assert fast_payload == ref_payload
        assert decode(json.loads(fast_payload)) == broker.state

        # Mutating in-memory broker.state outside a transaction must not affect authoritative state.
        broker.state.cash["USDT"] = D("1")
        ctrl.quote(Quote("NVDAUSDT", D("133.00"), now))
        assert broker.state.cash["USDT"] != D("1")
        assert store.load() == broker.state
    finally:
        store.close()


def test_partition_tail_statistics_matches_full_sort_reference():
    rng = np.random.default_rng(77)
    for n in (50, 200, 1000):
        losses = rng.normal(0.01, 0.08, size=n)
        for conf in (0.95, 0.99):
            var, cvar = _loss_tail(losses, conf)
            # Naive reference
            ref_var = float(np.quantile(losses, conf))
            desc = np.sort(losses)[::-1]
            mass = (1 - conf) * n
            whole = int(np.floor(mass))
            frac = mass - whole
            ref_cvar = float((desc[:whole].sum() + (frac * desc[whole] if frac else 0.0)) / mass)
            assert var == ref_var
            assert cvar == pytest.approx(ref_cvar, rel=0, abs=1e-15)

        res = tail_statistics(losses, confidences=(0.95, 0.99), resamples=99, seed=13)
        # Recompute bootstrap manually with full sort
        rs = np.random.RandomState(13)
        chunk = max(1, min(32, 262144 // n))
        est = np.empty((99, 2))
        for begin in range(0, 99, chunk):
            cnt = min(chunk, 99 - begin)
            desc = np.sort(losses[rs.randint(0, n, size=(cnt, n))], axis=1)[:, ::-1]
            for j, conf in enumerate((0.95, 0.99)):
                mass = (1 - conf) * n
                whole = int(np.floor(mass))
                frac = mass - whole
                est[begin : begin + cnt, j] = (desc[:, :whole].sum(axis=1) + frac * desc[:, whole]) / mass
        for j, conf in enumerate((0.95, 0.99)):
            lo, hi = np.quantile(est[:, j], [0.025, 0.975])
            assert res[str(conf)]["cvar_interval"]["lower"] == pytest.approx(float(lo), rel=0, abs=1e-15)
            assert res[str(conf)]["cvar_interval"]["upper"] == pytest.approx(float(hi), rel=0, abs=1e-15)


def test_s01_one_shot_worker_isolates_module_globals_and_blocks_escape(tmp_path: Path):
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "strategy.py").write_text(
        "from decimal import Decimal as D\n"
        "from factorlab.strategies.protocol import Decision, StrategySpec\n"
        "COUNT = 0\n"
        "class StatelessTarget:\n"
        "    def describe(self):\n"
        "        return StrategySpec('stateless', '1', 'target', ['NVDAUSDT'], [3600], ['closed_bar'])\n"
        "    def decide(self, event, state):\n"
        "        global COUNT\n"
        "        COUNT += 1\n"
        "        return Decision(target_weight=D(COUNT) / D('10'), state={'count': COUNT})\n",
        encoding="utf-8",
    )
    (pkg / "strategy.json").write_text(
        json.dumps({"file": "strategy.py", "class": "StatelessTarget", "version": "1", "parameters": {}}),
        encoding="utf-8",
    )
    now = datetime(2026, 6, 1, 1, 0, tzinfo=timezone.utc)
    ev = {"kind": "closed_bar", "symbol": "NVDAUSDT", "now": now, "event_id": "b1", "bars": [{"close": D("105")}]}
    strat = LoadedStrategy(pkg, trusted=True)
    # One-shot S04 execution must never carry module-global state across calls
    d1 = strat.decide(ev, {})
    d2 = strat.decide(ev, {})
    assert d1.state == {"count": 1}
    assert d2.state == {"count": 1}

    # Verify audit hook blocks unauthorized filesystem write
    bad_pkg = tmp_path / "bad_pkg"
    bad_pkg.mkdir()
    (bad_pkg / "strategy.py").write_text(
        "from factorlab.strategies.protocol import Decision, StrategySpec\n"
        "class BadStrategy:\n"
        "    def describe(self):\n"
        "        return StrategySpec('bad', '1', 'target', ['NVDAUSDT'], [3600], ['closed_bar'])\n"
        "    def decide(self, event, state):\n"
        "        open('escape.txt', 'w').write('x')\n"
        "        return Decision(state=state)\n",
        encoding="utf-8",
    )
    (bad_pkg / "strategy.json").write_text(
        json.dumps({"file": "strategy.py", "class": "BadStrategy", "version": "1", "parameters": {}}),
        encoding="utf-8",
    )
    bad = LoadedStrategy(bad_pkg, trusted=True)
    with pytest.raises(StrategyWorkerError, match="PermissionError"):
        bad.decide(ev, {})


def test_parallel_helpers_and_real_blas_threadpool_limiting():
    import os

    assert chunksize_for_tasks(100, 8) >= 1
    assert recommended_workers(1) == 1
    assert recommended_workers(64, cpu_count=28) <= 16
    assert recommended_workers(64, io_heavy=True, cpu_count=28) <= 8

    # Ensure create_process_pool does not mutate parent process environment
    parent_before = {k: os.environ.get(k) for k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS")}
    with create_process_pool(2, single_thread_blas=True) as pool:
        results = list(pool.map(_worker_read_blas_env, [0, 1]))
    parent_after = {k: os.environ.get(k) for k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS")}
    assert parent_after == parent_before

    for res in results:
        assert res["OMP_NUM_THREADS"] == "1"
        assert res["OPENBLAS_NUM_THREADS"] == "1"
        pools = res["pools"]
        assert pools, "expected loaded BLAS/OpenMP threadpools to be inspected"
        assert all(int(p["num_threads"]) == 1 for p in pools), f"uncontrolled pools: {pools}"


@pytest.mark.parametrize("initial_meta", [{}, {"rate": "1"}], ids=["empty", "nonempty"])
@pytest.mark.parametrize("origin", ["load", "save", "runtime"])
def test_paper_store_funding_metadata_isolation_all_paths(initial_meta, origin):
    from factorlab.trading.paper import PaperState

    now = datetime(2026, 6, 1, 0, 0, tzinfo=timezone.utc)
    broker = PaperBroker(Market.BINANCE_USDM, "acct-iso", (Instrument("NVDAUSDT", "USDT"),), {"USDT": D("1000")})
    store = PaperStore(":memory:")
    ctrl = TradingController(broker, store, clock=lambda: now, limits=RiskLimits(D("500"), D("500"), D("500"), 50))
    ctrl.quote(Quote("NVDAUSDT", D("100"), now))
    ev = FundingEvent("acct-iso", "tr-1", "NVDAUSDT", "USDT", "FUNDING_FEE", D("-1"), now, "test", "fe-1", dict(initial_meta))
    ctrl.replay(ev)
    try:
        if origin == "runtime":
            state = store.load()
            nested_ev = FundingEvent("acct-iso", "tr-2", "NVDAUSDT", "USDT", "FUNDING_FEE", D("-1"), now, "test", "fe-2", dict(initial_meta))
            state.runtime["nested"] = {"events": [nested_ev]}
            state.runtime["alias"] = state.runtime["nested"]["events"][0]
            store.save(state)
            external = store.load().runtime["nested"]["events"][0]
        elif origin == "save":
            state = store.load()
            store.save(state)
            external = state.funding_events["fe-1"]
        else:
            external = store.load().funding_events["fe-1"]
        external.metadata["uncommitted"] = "bad"
        fresh = store.load()
        actual = fresh.runtime["nested"]["events"][0] if origin == "runtime" else fresh.funding_events["fe-1"]
        persisted = decode(json.loads(store.db.execute("SELECT payload FROM snapshot").fetchone()[0]))
        disk_ev = persisted.runtime["nested"]["events"][0] if origin == "runtime" else persisted.funding_events["fe-1"]
        assert actual.metadata == initial_meta
        assert disk_ev.metadata == initial_meta
    finally:
        store.close()


def test_paper_store_empty_metadata_not_persisted_by_unrelated_transaction_and_reopen(tmp_path: Path):
    now = datetime(2026, 6, 1, 0, 0, tzinfo=timezone.utc)
    path = tmp_path / "acct.sqlite"
    broker = PaperBroker(Market.BINANCE_USDM, "acct-iso", (Instrument("NVDAUSDT", "USDT"),), {"USDT": D("1000")})
    store = PaperStore(path)
    ctrl = TradingController(broker, store, clock=lambda: now, limits=RiskLimits(D("500"), D("500"), D("500"), 50))
    ctrl.quote(Quote("NVDAUSDT", D("100"), now))
    ctrl.replay(FundingEvent("acct-iso", "tr-1", "NVDAUSDT", "USDT", "FUNDING_FEE", D("-1"), now, "test", "fe-1", {}))
    try:
        store.load().funding_events["fe-1"].metadata["uncommitted"] = "bad"
        ctrl.quote(Quote("NVDAUSDT", D("101"), now))
        persisted = decode(json.loads(store.db.execute("SELECT payload FROM snapshot").fetchone()[0]))
        assert persisted.funding_events["fe-1"].metadata == {}
    finally:
        store.close()

    reopened = PaperStore(path)
    try:
        assert reopened.load().funding_events["fe-1"].metadata == {}
    finally:
        reopened.close()


@pytest.mark.parametrize("exc_type", [RuntimeError, KeyboardInterrupt, SystemExit])
def test_controller_atomic_rollback_isolates_empty_funding_metadata(exc_type):
    from copy import deepcopy

    now = datetime(2026, 6, 1, 0, 0, tzinfo=timezone.utc)
    broker = PaperBroker(Market.BINANCE_USDM, "acct-rb", (Instrument("NVDAUSDT", "USDT"),), {"USDT": D("1000")})
    store = PaperStore(":memory:")
    ctrl = TradingController(broker, store, clock=lambda: now, limits=RiskLimits(D("500"), D("500"), D("500"), 50))
    ctrl.quote(Quote("NVDAUSDT", D("100"), now))
    ctrl.replay(FundingEvent("acct-rb", "tr-1", "NVDAUSDT", "USDT", "FUNDING_FEE", D("-1"), now, "test", "fe-1", {}))
    before = deepcopy(broker.state)
    try:
        def op():
            broker.state.funding_events["fe-1"].metadata["uncommitted"] = "bad"
            raise exc_type("injected")

        with pytest.raises(exc_type):
            ctrl._atomic(op)
        assert broker.state == before
        assert store.load() == before
        assert decode(json.loads(store.db.execute("SELECT payload FROM snapshot").fetchone()[0])) == before
    finally:
        store.close()


def test_paper_store_funding_metadata_bool_vs_int_and_mutation_cache_invalidation():
    from factorlab.trading.paper import PaperState

    now = datetime(2026, 6, 1, 0, 0, tzinfo=timezone.utc)
    inst = Instrument("NVDAUSDT", "USDT")
    state = PaperState(Market.BINANCE_USDM, "acct-fund-meta", {"NVDAUSDT": inst}, {"USDT": D("100")}, D("0.0004"))
    ev = FundingEvent(
        account_id="acct-fund-meta",
        tran_id="tr-1",
        symbol="NVDAUSDT",
        asset="USDT",
        income_type="FUNDING_FEE",
        amount=D("-0.1234"),
        event_time=now,
        source="test",
        event_id="fe-1",
        metadata={"flag": 1},
    )
    state.funding_events[ev.event_id] = ev

    store = PaperStore(":memory:")
    try:
        with store.transaction():
            store.save(state)
        for meta in ({"flag": True}, {"flag": False}, {"flag": 0}, {}, {"rate": "2"}):
            cur = store.load()
            cur.funding_events["fe-1"].metadata.clear()
            cur.funding_events["fe-1"].metadata.update(meta)
            with store.transaction():
                store.save(cur)
            row = store.db.execute("SELECT payload FROM snapshot WHERE id=1").fetchone()
            assert row[0] == dumps(cur)
            assert store.load().funding_events["fe-1"].metadata == meta
    finally:
        store.close()


def test_forward_integrity_rejects_ancestor_junction_replacement(tmp_path: Path):
    import os
    import subprocess
    from factorlab.forward import integrity

    if os.name != "nt":
        pytest.skip("Windows junction test")
    repo = tmp_path / "repo"
    original = repo / "src/factorlab"
    original.mkdir(parents=True)
    (repo / "pyproject.toml").write_text('[project]\nname="review"\n', encoding="utf-8")
    (original / "x.py").write_text("REVISION = 1\n", encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "x.py").write_text("REVISION = 2\n", encoding="utf-8")
    entries = integrity._source_entries(repo)
    original.rename(repo / "src/original")
    res = subprocess.run(["cmd.exe", "/c", "mklink", "/J", str(original), str(outside)], capture_output=True, text=True)
    assert res.returncode == 0, res.stdout + res.stderr
    target = next(p for name, p in entries if name.endswith("x.py"))
    try:
        with pytest.raises(integrity.ForwardIntegrityError, match="symlink or reparse point"):
            integrity._read_regular_file(target)
    finally:
        original.rmdir()

