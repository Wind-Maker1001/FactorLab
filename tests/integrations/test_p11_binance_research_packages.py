from datetime import datetime, timedelta, timezone
import json

from factorlab.strategies.package import install_package
from factorlab.strategies.loader import LoadedStrategy
from tools.prepare_p11_01_binance import prepare


def synthetic_market():
    start = datetime(2024, 1, 1, tzinfo=timezone.utc)
    return dict(observed_at=(start + timedelta(hours=49)).isoformat(), symbols={
        symbol: dict(contract=dict(filters=[
            dict(filterType='LOT_SIZE', stepSize='0.001', minQty='0.001'),
            dict(filterType='PRICE_FILTER', tickSize='0.001', minPrice='0.001'),
            dict(filterType='MIN_NOTIONAL', notional='5')]),
            closed_bars=[dict(close=str(anchor + (index % 5 - 2) * .001),
                closed_at=(start + timedelta(hours=index + 1)).isoformat())
                for index in range(49)])
        for symbol, anchor in [('DOGEUSDT', 1), ('XRPUSDT', 2)]})


def test_research_packages_keep_ownership_and_execute_causal_grid_events(tmp_path):
    from test_demo_adaptive_grid_lifecycle import strategy_event
    market = synthetic_market()
    bindings = [(family,dict(market='BINANCE_USDM',account_id='account',instance_id=family,
        allocation_id=family+'-capital',strategy_id=family),symbol)
        for family,symbol in [('funding','DOGEUSDT'),('volatility','XRPUSDT')]]
    output=tmp_path/'packages'
    result=prepare(output,bindings=bindings,market=market,revision='a'*40)
    assert result['capital_applied'] is False
    identities=json.loads((output/'packages.json').read_text())
    assert {v['symbol'] for v in identities} == {'DOGEUSDT','XRPUSDT'}
    for value in identities:
        release,manifest=install_package(output/value['archive'],tmp_path/'releases')
        loaded=LoadedStrategy.from_strategy_package(release,trusted=True,demo_validation=True)
        assert loaded.spec.account_id == 'account'
        assert loaded.spec.decision_kind == 'orders'
        assert loaded.spec.capital['requested'] == 10
        assert manifest['validation_scope'] == 'DEMO_ONLY'
        assert manifest['evidence']['champion_promotion'] is False
        assert manifest['configuration']['lifecycle'] == 'F11_F08'
        from datetime import datetime, timedelta
        from decimal import Decimal as D
        _,event=strategy_event(value['research_family'])
        symbol=value['symbol']
        sample=market['symbols'][symbol]
        close=D(sample['closed_bars'][-1]['close'])
        at=datetime.fromisoformat(sample['closed_bars'][-1]['closed_at'])+timedelta(hours=1)
        event.update(binding=value['binding'],event_time=at)
        observations=event['symbols'].pop('NVDAUSDT')
        event['symbols'][symbol]=observations
        observed_bar=observations['observations']['closed_bar']
        observed_bar.update(observed_at=at,effective_at=at)
        observed_bar['payload'].update(symbol=symbol,opened_at=at-timedelta(hours=1),closed_at=at,
            open=close,high=close,low=close,close=close)
        if 'funding_settlement' in loaded.spec.data['data_types']:
            for offset,observation in zip((25,1),observations['history']['funding_settlement']):
                observation.update(observed_at=at,effective_at=at-timedelta(hours=offset))
        else:
            observations['history'].pop('funding_settlement')
        context=event['context']
        context['package_id']=manifest['package_id']
        account=context['grid_accounts'].pop('NVDAUSDT')
        account.update(instrument_id=symbol,available=D(10),equity=D(10))
        context['grid_accounts'][symbol]=account
        filters={item['filterType']:item for item in sample['contract']['filters']}
        context['grid_rules']={symbol:dict(step_size=D(filters['LOT_SIZE']['stepSize']),
            tick_size=D(filters['PRICE_FILTER']['tickSize']),min_quantity=D(filters['LOT_SIZE']['minQty']),
            min_notional=D(filters['MIN_NOTIONAL']['notional']))}
        event['allocation']['capital']=D(10)
        decision=loaded.decide(event,{})
        assert decision.orders
        assert all(D(5) <= order.quantity*order.limit_price <= D(7) for order in decision.orders)


def test_compute_repair_repackages_without_changing_parameters_or_binding(tmp_path):
    from contextlib import closing
    from tools.prepare_p11_01_binance import rebuild

    market = synthetic_market()
    prepared = tmp_path / 'original'
    prepare(prepared, bindings=[('volatility', dict(market='BINANCE_USDM', account_id='account',
        instance_id='volatility', allocation_id='capital', strategy_id='volatility'), 'XRPUSDT')],
        market=market, revision='a' * 40)
    identities = json.loads((prepared / 'packages.json').read_text())
    source, original = install_package(prepared / identities[0]['archive'], tmp_path / 'releases')
    repaired = tmp_path / 'repaired'
    result = rebuild(repaired, releases=tmp_path / 'releases', identities=identities, revision='b' * 40)
    assert result['capital_applied'] is False and result['official_orders_submitted'] is False
    replacement_identity = json.loads((repaired / 'packages.json').read_text())[0]
    release, replacement = install_package(repaired / replacement_identity['archive'], tmp_path / 'releases')
    assert replacement_identity['binding'] == identities[0]['binding']
    assert replacement['package_id'] != original['package_id']
    assert replacement['code_commit'] == 'b' * 40
    assert replacement['evidence']['supersedes'] == original['package_id']
    assert {k:v for k,v in replacement.items() if k not in {'package_id','code_commit','evidence'}} == {
        k:v for k,v in original.items() if k not in {'package_id','code_commit','evidence'}}
    assert (release / 'strategy.py').read_bytes() == (source / 'strategy.py').read_bytes()
    with closing(LoadedStrategy.from_strategy_package(release, trusted=True, demo_validation=True)) as loaded:
        assert loaded.spec.strategy_id == 'volatility'
        assert loaded.spec.capital['requested'] == 10


def test_research_replacement_requires_exact_active_packages_and_preserves_bindings(tmp_path):
    from contextlib import closing
    import pytest
    from factorlab.strategies.deployment import DeploymentController, DeploymentStore, OfflineAdapter
    from tools.activate_p10_12_binance import activate
    from tools.prepare_p10_12_binance import prepare as prepare_bounded

    root = tmp_path/'owner'
    root.mkdir()
    bounded = tmp_path/'bounded'
    prepare_bounded(bounded, account_id='account', symbols=['DOGEUSDT', 'XRPUSDT'], revision='a'*40)
    activate(root, bounded)
    original = json.loads((bounded/'packages.json').read_text())
    expected = {item['binding']['instance_id']:item['package_id'] for item in original}
    with closing(DeploymentStore(root/'strategy-deployment.sqlite3', demo_validation=True)) as registry:
        for item in original:
            with closing(registry.for_instance(item['binding']['instance_id'])) as view:
                with closing(LoadedStrategy.from_strategy_package(root/'strategy-releases'/item['package_id'],
                        trusted=True, demo_validation=True)) as loaded:
                    DeploymentController(view, OfflineAdapter(), load_strategy=lambda _: loaded).step()
                    assert view.snapshot()['active'] == item['package_id']
    market = synthetic_market()
    research = tmp_path/'research'
    prepare(research, bindings=[(family,item['binding'],symbol)
        for family,item,symbol in zip(('funding','volatility'), original, ('DOGEUSDT','XRPUSDT'))],
        market=market, revision='b'*40)
    with pytest.raises(ValueError, match='stale promotion'):
        activate(root, research, expected_active={key:'stale' for key in expected})
    activate(root, research, expected_active=expected)
    with closing(DeploymentStore(root/'strategy-deployment.sqlite3', demo_validation=True)) as registry:
        for item in original:
            with closing(registry.for_instance(item['binding']['instance_id'])) as view:
                assert view.binding() == item['binding']
                assert view.snapshot()['active'] == item['package_id']
                assert view.pending() is not None
    assert not (root/'portfolio.sqlite3').exists()
