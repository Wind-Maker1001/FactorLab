"""Cross-check deterministic stress paths against the PM-03 Decimal account adapter."""
import argparse
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import importlib.util
import json
import math
from pathlib import Path
import subprocess
import sys


def run(pm03_source):
    # Explicit source boundary allows validation before the independent research PRs merge.
    sys.path.insert(0, str(pm03_source.resolve()))
    from factorlab.prediction.replay.account import VirtualAccount

    root = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location('pm04_scenario_model',
                root / 'src/factorlab/prediction/stress/model.py')
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    basket = module.Basket.read(json.loads((root / 'configs/research/pm04_scenario.json').read_text()))
    at = datetime(2026, 1, 1, tzinfo=timezone.utc)
    D = Decimal
    results = []
    for case, index, payouts, refunds in (
            ('normal', 0, ('1', '0'), ('0', '0')),
            ('one_platform_refund', 2, ('0', '0'), ('1', '0'))):
        accounts = [VirtualAccount('polymarket', 'USD', D(100)), VirtualAccount('kalshi', 'USD', D(100))]
        for i, (account, price) in enumerate(zip(accounts, ('0.46', '0.48'))):
            account.buy(str(i), D(20), D(price), D(20) * D(price) * D('.002'), at, event_id=f'buy:{i}')
            account.resolve(str(i), at + timedelta(days=2), payout=D(payouts[i]),
                            refund_fraction=D(refunds[i]), event_id=f'resolve:{i}')
        cash_at_resolution = sum(a.cash for a in accounts)
        for i, account in enumerate(accounts):
            account.pay(str(i), at + timedelta(days=5), event_id=f'pay:{i}')
        views = [a.view(at + timedelta(days=5), {}, fx=D(1)) for a in accounts]
        actual = sum(a.cash for a in accounts) / D(200) - 1
        probabilities = tuple(float(i == index) for i in range(3))
        modeled = module.simulate((replace(basket, probabilities=probabilities),
                                  module.Friction(shared_loading=0, settlement_loading=0, settlement_delay_days=3),
                                  404, 0, 1, .5, 100., 20.))
        utilization = sum(a.capital_seconds for a in accounts) / (D(5 * 86400) * D(200))
        if not math.isclose(float(actual), modeled['terminal_return'], abs_tol=1e-12):
            raise ArithmeticError('Decimal account and stress terminal cashflow disagree')
        if not math.isclose(float(utilization), modeled['utilization'], abs_tol=1e-12):
            raise ArithmeticError('Decimal account and stress capital-time disagree')
        results.append(dict(case=case, decimal_return=str(actual), stress_return=modeled['terminal_return'],
                            decimal_utilization=str(utilization), stress_utilization=modeled['utilization'],
                            available_cash_at_resolution=str(cash_at_resolution),
                            available_cash_after_payment=str(sum(a.cash for a in accounts)),
                            account_views=views))
    return dict(evidence='ISOLATED_DETERMINISTIC_DECIMAL_CROSSCHECK',
                pm03_commit=subprocess.check_output(['git', '-C', str(pm03_source.parent), 'rev-parse', 'HEAD'], text=True).strip(),
                pm03_source_state='working tree at execution time; versioned final source must be identified separately',
                cases=results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pm03-source', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = run(args.pm03_source)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('x') as stream:
        json.dump(result, stream, indent=2, default=str, allow_nan=False)
    print(json.dumps(dict(output=str(args.output), cases=len(result['cases']))))


if __name__ == '__main__':
    main()
