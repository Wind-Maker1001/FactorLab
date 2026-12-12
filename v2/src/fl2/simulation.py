"""One frozen policy, independent simulated and exchange order lifecycles."""
import json
from pathlib import Path

from .ledger import Account, plan
from .strategy import decide, rules
from .venues import match


def stream(directory, asset, model, published=None):
    def rows(name):
        return [r for r in json.loads((directory / name).read_text(encoding='utf8'))
                if r['asset'] == asset]
    source = rows('forecasts.json') if published is None else published
    forecasts = sorted((r for r in source if r['model'] == model and r['asset'] == asset),
                       key=lambda r: r['published_at'], reverse=True)
    current = None
    previous = -1
    for tick in sorted(rows('minutes.json'), key=lambda t: t['time']):
        if previous == tick['time']:
            continue
        previous = tick['time']
        while forecasts and forecasts[-1]['published_at'] <= previous:
            current = forecasts.pop()
        yield tick, current


def decision(account, tick, forecast, package):
    if not tick['tradable']:
        return {}, account.state, None
    targets, state = decide(account.asset, tick['time'], forecast, account.state, package)
    return targets, state, plan(account, targets)


def simulate(events, asset, package):
    account = Account(asset)
    for tick, forecast in events:
        account.mark(tick['price'], tick['time'], tick.get('funding', 0))
        fills = list(match(account.pending, tick))
        for fill in fills:
            account.fill(**{k: v for k, v in fill.items() if k != 'kind'})
        targets, account.state, order = decision(account, tick, forecast, package)
        if order:
            account.order(**order)
            account.count += 1
        yield dict(time=account.time, targets=targets, order=order, fills=fills, **account.snapshot())


def report(trace):
    high, drawdown = 10000., 0.
    for row in trace:
        nav = float(row['nav'])
        high = max(high, nav)
        drawdown = max(drawdown, 1 - nav / high)
    return dict(events=len(trace), net_return=nav / 10000 - 1, max_drawdown=drawdown,
                final=trace[-1], decisions=sum(bool(r['targets']) for r in trace))


def compare(output):
    directory = Path(output)
    results = {}
    for asset in ('stock', 'perp'):
        for name, package in [('single', rules('garch11', False)), ('pair', rules('garch11')),
                              ('ewma', rules('ewma'))]:
            events = stream(directory, asset, package['model'])
            trace = list(simulate(events, asset, package))
            key = f'{asset}-{name}'
            (directory / f'{key}.json').write_text(json.dumps(trace), encoding='utf8')
            results[key] = report(trace)
    return results
