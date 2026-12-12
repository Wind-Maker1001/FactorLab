"""V1-only export using the pinned test broker and real PortfolioExecutor."""
from contextlib import closing
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from test_portfolio_allocations import Broker, NOW, PortfolioExecutor, PortfolioStore, allocate, plan, run


with TemporaryDirectory() as tmp:
    broker = Broker()
    path = Path(tmp, 'paper.sqlite')
    trace = []
    owners = ['one', 'two']
    with closing(PortfolioStore(path)) as store:
        executor = PortfolioExecutor(broker, store, clock=lambda: NOW)
        for owner, amount in zip(owners, ('40', '60')):
            allocate(executor, owner, amount)
        plans = [plan(executor, owner) for owner in owners]
        for key in plans:
            run(executor, key)
            run(executor, key)
            trace.append(dict(cash=str(sum(store.cash('paper', o) for o in owners)),
                              positions={o: int(store.holdings('paper', o).get('AAPL', 0)) for o in owners},
                              posts=len(broker.posts)))
    with closing(PortfolioStore(path)) as store:
        executor = PortfolioExecutor(broker, store, clock=lambda: NOW)
        assert run(executor, plans[0]).phase == 'COMPLETE'
        assert len(broker.posts) == 2
    print(json.dumps(trace))
