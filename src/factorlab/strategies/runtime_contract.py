"""Concrete, old-interpreter-compatible executor boundary measurements."""
import inspect


# This function is injected into both interpreters, including releases predating
# this module. Its inputs contain typed JSON, never executable captured source.
def measure_contract(payloads):
    from contextlib import closing
    import dataclasses
    from decimal import Decimal
    from enum import Enum
    from hashlib import sha256
    import json
    from pathlib import Path
    import tempfile

    from factorlab.strategies import protocol
    from factorlab.strategies.loader import LoadedStrategy
    from factorlab.trading import storage

    def value(node):
        if dataclasses.is_dataclass(node) and not isinstance(node, type):
            fields = {}
            for field in dataclasses.fields(node):
                item = getattr(node, field.name)
                default = field.default
                if default is dataclasses.MISSING and field.default_factory is not dataclasses.MISSING:
                    default = field.default_factory()
                if default is dataclasses.MISSING or item != default:
                    fields[field.name] = value(item)
            return {'type': type(node).__name__, 'fields': fields}
        if isinstance(node, Enum):
            return {'enum': type(node).__name__, 'value': value(node.value)}
        if isinstance(node, Decimal):
            return {'decimal': str(node)}
        if isinstance(node, dict):
            return {'map': [[key, value(item)] for key, item in node.items()]}
        if isinstance(node, (tuple, list)):
            return [value(item) for item in node]
        if node is None or isinstance(node, (str, int, float, bool)):
            return node
        # Datetimes and dates have a typed codec, as do all other durable values.
        return json.loads(storage.dumps(node))

    def schema(cls):
        fields = {}
        for field in dataclasses.fields(cls):
            default = field.default
            if default is dataclasses.MISSING and field.default_factory is not dataclasses.MISSING:
                default = field.default_factory()
            fields[field.name] = dict(type=str(field.type), required=default is dataclasses.MISSING)
            if default is not dataclasses.MISSING:
                fields[field.name]['default'] = value(default)
        return fields

    types = {cls.__module__ + '.' + cls.__name__: cls for cls in storage._TYPES.values()}
    types.update({cls.__module__ + '.' + cls.__name__: cls for cls in (
        protocol.StrategySpec, protocol.StrategySpecV2, protocol.Decision, protocol.DecisionV2)})
    schemas = {name: schema(cls) for name, cls in types.items()}
    enums = {cls.__module__ + '.' + cls.__name__: {item.name: value(item.value) for item in cls}
             for cls in storage._ENUMS.values()}
    primitives = [None, True, 17, 'text', Decimal('0.125'),
                  {'sequence': 3, 'nested': [Decimal('2.50'), None]}]
    corpus = [storage.dumps(item) for item in primitives] + list(payloads)
    roundtrips = []
    for text in corpus:
        decoded = storage.decode(json.loads(text))
        restored = storage.decode(json.loads(storage.dumps(decoded)))
        if value(restored) != value(decoded):
            raise ValueError('executor codec changes a persisted value')
        roundtrips.append(sha256(json.dumps(value(restored), sort_keys=True,
            separators=(',', ':')).encode()).hexdigest())

    # Exercise the real one-shot loader/worker boundary, not an in-process stand-in.
    source = '''from decimal import Decimal
from factorlab.strategies.protocol import StrategySpec, Decision
class ContractStrategy:
    def describe(self):
        return StrategySpec('runtime-contract', '1', 'target', ['TEST'], [60], ['closed_bar'])
    def decide(self, event, state):
        return Decision(target_weight=Decimal(event['weight']), state={'sequence': state['sequence'] + 1})
'''
    with tempfile.TemporaryDirectory(prefix='factorlab-runtime-contract-') as directory:
        path = Path(directory) / 'strategy.py'
        path.write_text(source, encoding='utf-8')
        with closing(LoadedStrategy(path, trusted=True, class_name='ContractStrategy', version='1')) as strategy:
            spec = protocol.spec_payload(strategy.spec)
            first = strategy._call('decide', {'symbol': 'TEST', 'weight': '0.25'}, {'sequence': 7})
            retry = strategy._call('decide', {'symbol': 'TEST', 'weight': '0.25'}, {'sequence': 7})
            if first != retry:
                raise ValueError('executor worker retry changes explicit-state decision')
        declaration = dict(strategy_id='runtime-contract', version='2', market='ALPACA_US_EQUITY',
            account_id='contract', symbols=['TEST'], decision_kind='target_weights',
            data=dict(data_types=['closed_bar'], history_limit=1, historical_observations=False),
            schedule=dict(kind='interval', interval_seconds=60),
            state=dict(version='2', migration='migrate', from_versions=['1']),
            capital=dict(currency='USD', requested=Decimal('1000')),
            execution=dict(order_types=['LIMIT'], time_in_force=['DAY'], shorting=False,
                           fractional_quantities=False, reduce_only=False))
        path.write_text('from decimal import Decimal\nfrom factorlab.strategies.protocol import StrategySpecV2\n'
            'class ContractStrategy:\n'
            '    def describe(self): return StrategySpecV2(**' + repr(declaration) + ')\n'
            '    def migrate_state(self, state, from_version):\n'
            '        return dict(state, migrated_from=from_version)\n', encoding='utf-8')
        with closing(LoadedStrategy(path, trusted=True, class_name='ContractStrategy', version='2')) as strategy:
            v2_spec = protocol.spec_payload(strategy.spec)
            migrated = strategy.migrate_state({'sequence': 8}, '1')
            decision = protocol.DecisionV2('target_weights', targets={'TEST': Decimal('0.25')},
                                           state=migrated).validate(strategy.spec)
            wire = protocol.decision_payload(decision)
            if protocol.decision_payload(protocol.read_decision(wire).validate(strategy.spec)) != wire:
                raise ValueError('executor V2 decision roundtrip changed')
    compute = measure_compute_contract()
    symbols = sorted(set(compute) | set(schemas) | set(enums) | {
        storage.dumps.__module__ + '.' + storage.dumps.__name__,
        storage.decode.__module__ + '.' + storage.decode.__name__})
    return dict(schemas=schemas, enums=enums, compute=compute, roundtrips=roundtrips,
                worker=dict(spec=spec, decision=first, v2_spec=v2_spec,
                            v2_decision=wire, migrated=migrated), symbols=symbols, state=None)


def measure_state(database):
    """Open a SQLite backup with the selected runtime and retain its latest checkpoint."""
    from contextlib import closing
    import json
    from pathlib import Path
    import sqlite3
    import tempfile

    from factorlab.strategies.deployment import DeploymentStore
    from factorlab.trading.storage import decode, dumps

    def semantic(node):
        import dataclasses
        if dataclasses.is_dataclass(node) and not isinstance(node, type):
            fields = {}
            for field in dataclasses.fields(node):
                item = getattr(node, field.name)
                default = field.default
                if default is dataclasses.MISSING and field.default_factory is not dataclasses.MISSING:
                    default = field.default_factory()
                if default is dataclasses.MISSING or item != default:
                    fields[field.name] = semantic(item)
            return {'type': type(node).__name__, 'fields': fields}
        if isinstance(node, dict):
            return {key: semantic(item) for key, item in node.items()}
        if isinstance(node, (list, tuple)):
            return [semantic(item) for item in node]
        return json.loads(dumps(node))

    with tempfile.TemporaryDirectory(prefix='factorlab-runtime-state-') as directory:
        copy = Path(directory) / 'deployment.sqlite3'
        source = Path(database).resolve()
        with closing(sqlite3.connect(source.as_uri() + '?mode=ro', uri=True)) as original:
            with closing(sqlite3.connect(copy)) as target:
                original.backup(target)
        with closing(DeploymentStore(copy)) as store:
            owners = [row[0] for row in store.db.execute(
                'SELECT instance_id FROM strategy_registry ORDER BY instance_id')]
            checkpoints = []
            payloads = []
            for owner in owners:
                store.instance_id = owner
                snapshot = store.snapshot()
                binding = store.binding()
                row = store.db.execute('SELECT version,watermark,input_identity,result '
                    'FROM instance_decisions WHERE instance_id=? ORDER BY rowid DESC LIMIT 1',
                    (owner,)).fetchone()
                if row is not None:
                    # A compact receipt may reference state blocks. Use the runtime's
                    # actual reader rather than interpreting storage internals here.
                    try:
                        from factorlab.strategies.deployment_receipts import decode_receipt
                    except ModuleNotFoundError:
                        receipt = decode(json.loads(row[3]))
                    else:
                        receipt = decode_receipt(store.db, row[3])
                    payloads.append(dumps(receipt))
                    row = [*row[:3], json.loads(dumps(receipt))]
                checkpoints.append(dict(instance_id=owner, snapshot=snapshot, binding=binding,
                    latest=row, outstanding=store.outstanding(snapshot['active'])
                    if snapshot['active'] is not None else []))
            # Controller and portfolio stores own UNKNOWN order identities and
            # account claims independently of the strategy checkpoint.
            from factorlab.trading.storage import PaperStore
            from factorlab.trading.portfolio_execution import PortfolioStore
            from hashlib import sha256
            from factorlab.strategies.identity import content_identity
            frozen_inputs = []
            def committed(owner, package, event_id):
                return store.db.execute('SELECT 1 FROM instance_decisions '
                    'WHERE instance_id=? AND version=? AND watermark=?',
                    (owner, package, event_id)).fetchone() is not None

            def retain_input(text, owner=None, package=None, event_id=None, filename=None):
                if committed(owner, package, event_id):
                    return
                event = decode(json.loads(text))
                if owner is None:
                    binding = event.get('binding', {})
                    binding_key = [[key, binding[key]] for key in sorted(binding)]
                    for version, in store.db.execute('SELECT version FROM instance_decisions '
                            'WHERE instance_id=? AND watermark=?',
                            (binding.get('instance_id'), event.get('event_id'))):
                        key = sha256(dumps([binding_key, version, event['event_id']]).encode()).hexdigest()
                        if key == filename:
                            return
                payloads.append(dumps(event))
                frozen_inputs.append(content_identity(event))

            for path in sorted((source.parent / 'events').glob('*.json')):
                retain_input(path.read_bytes(), filename=path.stem)
            ledgers = []
            candidates = [source.parent / 'portfolio.sqlite3']
            candidates.extend(source.parent.glob('*/portfolio.sqlite3'))
            candidates.extend(source.parent.glob('*/controller.sqlite3'))
            candidates.extend(source.parent.glob('*/protocol.sqlite3'))
            for index, ledger in enumerate(sorted(path for path in candidates if path.is_file())):
                destination = Path(directory) / ('ledger-' + str(index) + '.sqlite3')
                with closing(sqlite3.connect(ledger.as_uri() + '?mode=ro', uri=True)) as original:
                    with closing(sqlite3.connect(destination)) as target:
                        original.backup(target)
                constructor = PortfolioStore if ledger.name == 'portfolio.sqlite3' else PaperStore
                with closing(constructor(destination)) as journal:
                    loaded = journal.load()
                    if loaded is not None:
                        payloads.append(dumps(loaded))
                    rows = {}
                    for name, in journal.db.execute("SELECT name FROM sqlite_master WHERE type='table' "
                            "AND name NOT LIKE 'sqlite_%' AND name NOT IN "
                            "('snapshot','snapshot_core','snapshot_records') ORDER BY name"):
                        identifier = '"' + name.replace('"', '""') + '"'
                        columns = journal.db.execute('PRAGMA table_info(' + identifier + ')').fetchall()
                        names = [column[1] for column in columns]
                        digests = {name: sha256() for name in names}
                        projection = ','.join('"' + name.replace('"', '""') + '"' for name in names)
                        sql = journal.db.execute('SELECT sql FROM sqlite_master WHERE name=?', (name,)).fetchone()[0]
                        keys = [column[1] for column in sorted(columns, key=lambda column: column[5]) if column[5]]
                        order = (','.join('"' + key.replace('"', '""') + '"' for key in keys)
                                 if 'WITHOUT ROWID' in sql.upper() else 'rowid')
                        count = 0
                        for row in journal.db.execute('SELECT ' + projection + ' FROM ' + identifier + ' ORDER BY ' + order):
                            # Every column uses the same stable row order, retaining
                            # associations without reserializing growing row prefixes.
                            for key, item in zip(names, row, strict=True):
                                digests[key].update(dumps(item).encode())
                                digests[key].update(b'\n')
                            if count == 0 and name != 'demo_instance_inputs' and 'payload' in names:
                                text = row[names.index('payload')]
                                if isinstance(text, str) and text.startswith('{'):
                                    node = json.loads(text)
                                    if set(node) & {'type', 'map', 'decimal', 'enum'}:
                                        payloads.append(text)
                            if name == 'demo_instance_inputs':
                                retain_input(row[names.index('payload')], row[names.index('instance_id')],
                                    row[names.index('package_id')], row[names.index('event_id')])
                            count += 1
                        digests = {key: digest.hexdigest() for key, digest in digests.items()}
                        rows[name] = dict(columns=[list(column[1:]) for column in columns], digests=digests,
                            count=count)
                    ledgers.append(dict(path=ledger.relative_to(source.parent).as_posix(),
                        snapshot=semantic(loaded), tables=rows))
            return dict(checkpoints=json.loads(dumps(checkpoints)), ledgers=ledgers,
                        frozen_inputs=sorted(set(frozen_inputs)), payloads=payloads)


def measure_compute_contract():
    """Validate causal funding and public allocation constraints, not source equivalence."""
    import json
    import numpy as np
    import pandas as pd
    from factorlab.factors.market import funding_sum
    from factorlab.portfolio.construction import construct_targets

    index = pd.date_range('2020-01-01', periods=8, freq='D', tz='UTC')
    scores = pd.DataFrame([[4., 3., 2., 1.], [1., 2., 3., 4.]] * 4,
                          index=index, columns=list('ABCD'))
    volatility = scores * 0 + .2
    beta = scores * 0 + 1.
    cumulative = scores.cumsum()
    for hours in (1, 3):
        pd.testing.assert_frame_equal(funding_sum(cumulative, hours), cumulative - cumulative.shift(hours))
        pd.testing.assert_frame_equal(funding_sum(cumulative.iloc[:5], hours),
                                      funding_sum(cumulative, hours).iloc[:5])
    methods = ('equal', 'risk_adjusted', 'inverse_volatility', 'rank_buffer',
               'notional_neutral', 'beta_neutral', 'risk_budget')
    for method in methods:
        options = dict(method=method, k=1, gross=.8, minimum_holding_days=2,
                       rebalance_days=2, exit_buffer=1)
        result = construct_targets(scores, volatility, beta, **options)
        if not result.index.equals(index) or not result.columns.equals(scores.columns):
            raise ValueError('allocation axes contract changed')
        values = result.to_numpy()
        if not np.isfinite(values).all() or (np.abs(values).sum(axis=1) > .8 + 1e-10).any():
            raise ValueError('allocation finite/gross contract changed')
        neutral = method in ('notional_neutral', 'beta_neutral', 'risk_budget')
        expected = np.array([.4, 0., 0., -.4]) if neutral else np.array([.8, 0., 0., 0.])
        if not np.allclose(values[0], expected, atol=1e-10):
            raise ValueError('allocation selected exposure contract changed')
        if not np.allclose(values[1], values[0], atol=1e-10):
            raise ValueError('allocation scheduled holding contract changed')
        reversed_scores = scores.copy()
        reversed_scores.iloc[1:] = [1., 2., 3., 4.]
        reversed_result = construct_targets(reversed_scores, volatility, beta,
            method=method, k=1, gross=.8, minimum_holding_days=2)
        if not np.allclose(reversed_result.iloc[1], expected, atol=1e-10):
            raise ValueError('allocation minimum holding contract changed')
        reversed_expected = expected[::-1]
        if not np.allclose(reversed_result.iloc[2], reversed_expected, atol=1e-10):
            raise ValueError('allocation holding expiry contract changed')
        scheduled = construct_targets(reversed_scores, volatility, beta,
            method=method, k=1, gross=.8, rebalance_days=2, minimum_holding_days=0)
        if (not np.allclose(scheduled.iloc[1], expected, atol=1e-10)
                or not np.allclose(scheduled.iloc[2], reversed_expected, atol=1e-10)):
            raise ValueError('allocation rebalance schedule contract changed')
        buffered_scores = scores.copy()
        buffered_scores.iloc[1:] = [3., 4., 2., 1.]
        buffered = construct_targets(buffered_scores, volatility, beta,
            method=method, k=1, gross=.8, exit_buffer=1)
        if method == 'rank_buffer' or neutral:
            if not np.allclose(buffered.iloc[1], expected, atol=1e-10):
                raise ValueError('allocation exit buffer contract changed')
        if neutral:
            if not np.allclose(values.sum(axis=1), 0., atol=1e-10):
                raise ValueError('allocation neutrality contract changed')
            first, state = construct_targets(scores.iloc[:4], volatility.iloc[:4], beta.iloc[:4],
                                             return_state=True, **options)
            json.dumps(state, allow_nan=False)
            if set(state) != {'previous', 'entered', 'last_rebalance'}:
                raise ValueError('allocation continuation schema changed')
            second = construct_targets(scores.iloc[4:], volatility.iloc[4:], beta.iloc[4:],
                                       initial_state=state, **options)
            pd.testing.assert_frame_equal(pd.concat([first, second]), result)
        elif (values < 0).any():
            raise ValueError('long-only allocation contract changed')
        pd.testing.assert_frame_equal(construct_targets(scores.iloc[:5], volatility.iloc[:5],
            beta.iloc[:5], **options), result.iloc[:5])
    for change in (dict(method='unknown'), dict(k=0), dict(gross=2), dict(rebalance_days=0),
                   dict(minimum_holding_days=-1), dict(exit_buffer=-1),
                   dict(weight_change_threshold=-1), dict(max_adjustment=0)):
        options = dict(method='notional_neutral', k=1)
        options.update(change)
        try:
            construct_targets(scores, volatility, beta, **options)
        except ValueError:
            pass
        else:
            raise ValueError('allocation invalid parameter accepted')
    return {'factorlab.factors.market.funding_sum': 'causal-hourly-difference-v1',
            'factorlab.portfolio.construction.construct_targets': 'allocation-controls-continuation-v1'}


PROBE = (inspect.getsource(measure_compute_contract) + '\n' + inspect.getsource(measure_contract)
         + '\n' + inspect.getsource(measure_state))


def require_contract(previous, replacement):
    """Require the replacement to retain old types and persisted-value semantics."""
    for name, fields in previous['schemas'].items():
        current = replacement['schemas'].get(name)
        if current is None or any(current.get(key) != field for key, field in fields.items()):
            raise ValueError('incompatible executor schema: ' + name)
        if any(field['required'] for key, field in current.items() if key not in fields):
            raise ValueError('incompatible executor required field: ' + name)
    for name, members in previous['enums'].items():
        current = replacement['enums'].get(name, {})
        if any(current.get(key) != item for key, item in members.items()):
            raise ValueError('incompatible executor enum: ' + name)
    if previous.get('compute') != replacement.get('compute'):
        raise ValueError('incompatible public computation contract')
    for key in ('roundtrips', 'worker'):
        if previous[key] != replacement[key]:
            raise ValueError('incompatible executor contract: ' + key)
    old_state, new_state = previous['state'], replacement['state']
    if old_state is None or new_state is None:
        if old_state != new_state:
            raise ValueError('incompatible executor state evidence')
        return
    if old_state['frozen_inputs'] != new_state['frozen_inputs']:
        raise ValueError('incompatible executor frozen inputs')
    if old_state['checkpoints'] != new_state['checkpoints']:
        raise ValueError('incompatible executor checkpoint')
    for old, new in zip(old_state['ledgers'], new_state['ledgers'], strict=True):
        if old['path'] != new['path'] or old['snapshot'] != new['snapshot']:
            raise ValueError('incompatible executor ledger snapshot')
        for name, table in old['tables'].items():
            current = new['tables'].get(name)
            if current is None or current['count'] != table['count']:
                raise ValueError('incompatible executor ledger table: ' + name)
            columns = {column[0]: column for column in current['columns']}
            if any(columns.get(column[0]) != column for column in table['columns']):
                raise ValueError('incompatible executor ledger columns: ' + name)
            if any(current['digests'].get(key) != digest for key, digest in table['digests'].items()):
                raise ValueError('incompatible executor ledger contents: ' + name)
