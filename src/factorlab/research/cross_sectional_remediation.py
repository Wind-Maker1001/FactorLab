"""Source-bound differential replay of the separately frozen neutrality repair."""
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from factorlab.dataset.identity import file_hash
from factorlab.research.automatic import write_json
from factorlab.research.cross_sectional_checkpoint import append_journal, load_completed

ORIGINAL_ADVERSE_ROOT = Path('D:/Code/FactorLab-local/evidence/p11-05-selected-adverse-20261130')


def _read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def _digest(values):
    return hashlib.sha256(np.ascontiguousarray(values, dtype=float).tobytes()).hexdigest()


def rank_valid(records, limit):
    return sorted((r for r in records if r['fully_liquidated'] and not r['default']),
                  key=lambda r: (-r['net_return'], r['id']))[:limit]


def compare_targets(old, new, beta, *, k, signed, windows):
    """Compare complete inherited paths, with decision-time exposure diagnostics."""
    if not old.index.equals(new.index) or not old.columns.equals(new.columns):
        raise ValueError('target axes differ')
    a, b = old.to_numpy(), new.to_numpy()
    changed = (a != b).any(axis=1)
    rows = []
    for name, frame in [('old', old), ('new', new)]:
        values = frame.to_numpy()
        long = (values > 0).sum(axis=1)
        short = (values < 0).sum(axis=1)
        active = (values != 0).any(axis=1)
        shortage = active & ((long < k) | (short < k)) if signed else active & (long < k)
        exposure = frame.mul(beta.reindex_like(frame)).sum(axis=1, min_count=1)
        for period, window in dict(full=None, **windows).items():
            mask = np.ones(len(frame), dtype=bool) if window is None else (
                (frame.index >= pd.Timestamp(window[0])-pd.Timedelta(hours=1)) & (frame.index < pd.Timestamp(window[1])))
            rows.append(dict(version=name, period=period, dates=int(mask.sum()),
                changed_dates=int(changed[mask].sum()), shortage_dates=[t.isoformat() for t in frame.index[mask & shortage]],
                min_long=int(long[mask].min()) if mask.any() else 0,
                min_short=int(short[mask].min()) if mask.any() else 0,
                max_gross=float(np.abs(values[mask]).sum(axis=1).max()) if mask.any() else 0.,
                max_abs_net=float(np.abs(values[mask].sum(axis=1)).max()) if mask.any() else 0.,
                max_abs_beta=float(exposure.iloc[np.flatnonzero(mask)].abs().max()) if mask.any() else None))
    return changed, rows


def _binding(data, definition_path, factor_root, original_root):
    from factorlab.portfolio import construction
    from factorlab.research import cross_sectional_portfolios, cross_sectional_portfolios_frozen
    source = Path(__file__).parent
    paths = [Path(definition_path), Path(factor_root)/'validation-locks.json',
             Path(data)/'qualification_manifest.json']
    paths.extend(sorted(Path(factor_root).joinpath('scores').glob('*.parquet')))
    manifest = _read(Path(data)/'qualification_manifest.json')
    for symbol in manifest['symbols']:
        paths.extend(Path(data)/symbol/name for name in ('bars_1h.parquet', 'funding.parquet'))
    for name in ('cross_sectional_economics.py', 'cross_sectional_combinations.py',
                 'cross_sectional_parallel.py', 'cross_sectional_checkpoint.py',
                 'multi_mechanism_execution.py', 'cross_sectional_audit.py',
                 'cross_sectional_economic_data.py', 'cross_sectional_data.py',
                 'cross_sectional_factors.py', 'cross_sectional_remediation.py'):
        paths.append(source/name)
    paths.extend([Path(construction.__file__), Path(cross_sectional_portfolios.__file__),
                  Path(cross_sectional_portfolios_frozen.__file__)])
    paths.extend(sorted(Path(original_root).glob('*/validation-*.jsonl')))
    paths.extend(sorted(Path(original_root).glob('*/economic-validation-lock.json')))
    paths.extend(sorted(Path(original_root).glob('*/parallel-task-manifest.json')))
    for evidence in (Path(original_root), ORIGINAL_ADVERSE_ROOT):
        for pattern in ('*/*/*/summary.json', '*/*/*/daily.csv', '*/*/*/terminal.json'):
            paths.extend(sorted(evidence.glob(pattern)))
    tool_root = source.parents[2]/'tools'/'research'
    postprocess = tool_root/'complete_cross_sectional_remediation.py'
    if postprocess.exists():
        paths.append(postprocess)
    return {str(p.resolve()): file_hash(p) for p in paths}


def verify_binding(binding):
    for name, digest in binding.items():
        if file_hash(Path(name)) != digest:
            raise ValueError(f'frozen input changed: {name}')


def _persist_array(root, key, values):
    path = root/(key+'.npy')
    if not path.exists():
        np.save(path, values, allow_pickle=False)


def run_impact(data, definition_path, factor_root, original_root, output, *, resume=False):
    from factorlab.research.cross_sectional_data import load_public_panel, eligibility
    from factorlab.research.cross_sectional_factors import forward_labels
    from factorlab.research.cross_sectional_combinations import combine_scores
    from factorlab.portfolio.construction import construct_targets
    from factorlab.research.cross_sectional_portfolios_frozen import construct_targets as original_targets
    output, factor_root, original_root = map(Path, (output, factor_root, original_root))
    roots = [Path(data).resolve(), factor_root.resolve(), original_root.resolve()]
    if any(output.resolve() == p or output.resolve().is_relative_to(p) for p in roots):
        raise ValueError('supplement must not overwrite original evidence')
    binding = _binding(data, definition_path, factor_root, original_root)
    if (output/'supplemental-contract.json').exists():
        raise ValueError('impact cannot modify a frozen supplement')
    output.mkdir(parents=True, exist_ok=resume)
    if resume:
        if _read(output/'input-binding.json') != binding:
            raise ValueError('impact resume input identity changed')
    else:
        write_json(output/'input-binding.json', binding)
    definition = _read(definition_path)
    write_json(output/'definition.json', definition)
    panel = load_public_panel(Path(data))
    symbols = definition['eligible_symbols']
    close = panel.field('close').reindex(columns=symbols)
    returns = close.pct_change(fill_method=None)
    volatility = returns.rolling(168, min_periods=168).std()
    settings = definition['contract']['universe']
    allowed = eligibility(panel, **{k: settings[k] for k in ('min_history_hours', 'liquidity_hours',
        'min_quote_volume', 'completeness_fraction', 'max_assets')}).reindex_like(close)
    market = returns.where(allowed).mean(axis=1)
    beta = returns.rolling(720, min_periods=720).cov(market).div(
        market.rolling(720, min_periods=720).var(), axis=0)
    beta.to_parquet(output/'beta.parquet')
    volatility.to_parquet(output/'volatility.parquet')
    market.to_frame('market_return').to_parquet(output/'market.parquet')
    panel.field('open').reindex(columns=symbols).to_parquet(output/'open.parquet')
    labels = forward_labels(panel, 1).reindex(columns=symbols)
    scores = {p.stem: pd.read_parquet(p).reindex(columns=symbols) for p in sorted((factor_root/'scores').glob('*.parquet'))}
    folds, matrix = [], []
    for lock in _read(factor_root/'validation-locks.json'):
        fold = lock['fold']
        root = output/fold['id']
        root.mkdir(exist_ok=resume)
        signals = {r['id']: scores[r['score']]*r['direction'] for r in lock['factors']}
        for method in definition['combinations']:
            if lock['factors']:
                signals['multi-'+method], _ = combine_scores(scores, lock['factors'], fold, labels,
                    method=method, alpha=definition['contract']['portfolio']['ridge_alpha'])
        members = []
        original_manifest = _read(original_root/fold['id']/'parallel-task-manifest.json')
        original_aliases = {m['id']: t['target_key'] for t in original_manifest['tasks'] for m in t['members']}
        # The original preparation manifest can omit already completed tasks. Its
        # persisted full target arrays remain the independent reference in that case.
        old_root = original_root/fold['id']/'target-inputs'
        for version in ('old', 'new'):
            (root/version).mkdir(exist_ok=resume)
        for signal_name, signal in signals.items():
            for candidate in definition['candidates']:
                identity = signal_name+'--'+candidate['id']
                args = (signal, volatility.reindex(signal.index), beta.reindex(signal.index))
                old = original_targets(*args, **candidate['parameters'])
                new = construct_targets(*args, **candidate['parameters'])
                old_key, new_key = _digest(old.to_numpy()), _digest(new.to_numpy())
                if identity in original_aliases and original_aliases[identity] != old_key:
                    raise ValueError(f'original alias differs: {identity}')
                reference = np.load(old_root/(old_key+'.npy'), mmap_mode='r')
                original_index = np.load(old_root/'index.npy', mmap_mode='r')
                if not np.array_equal(original_index, old.index.as_unit('ns').asi8):
                    raise ValueError(f'original target index differs: {identity}')
                if not np.array_equal(reference, old.to_numpy()):
                    raise ValueError(f'original reconstruction differs: {identity}')
                for version, target, key in [('old', old, old_key), ('new', new, new_key)]:
                    _persist_array(root/version, key, target.to_numpy(dtype=float))
                    _persist_array(root/version, 'index', target.index.as_unit('ns').asi8)
                parameters = candidate['parameters']
                changed, details = compare_targets(old, new, beta, k=parameters['k'],
                    signed=parameters['method'] in ('notional_neutral', 'beta_neutral', 'risk_budget'),
                    windows={key: fold[key] for key in ('validation', 'test')})
                member = dict(id=identity, signal=signal_name, candidate=candidate['id'],
                    method=parameters['method'], old_key=old_key, new_key=new_key,
                    changed=bool(changed.any()), validation_changed=bool(any(
                        r['changed_dates'] for r in details if r['period'] == 'validation')),
                    test_changed=bool(any(r['changed_dates'] for r in details if r['period'] == 'test')),
                    original_alias=original_aliases.get(identity, old_key))
                members.append(member)
                matrix.extend(dict(fold=fold['id'], id=identity, **r) for r in details)
        folds.append(dict(fold=fold, members=members,
            original_selected=_read(original_root/fold['id']/'economic-validation-lock.json')['selected']))
    pd.DataFrame(matrix).to_parquet(output/'impact-matrix.parquet', index=False)
    manifest = dict(data=str(Path(data).resolve()), definition_path=str(Path(definition_path).resolve()),
        factor_root=str(factor_root.resolve()), original_root=str(original_root.resolve()), symbols=symbols,
        folds=folds, identities=sum(len(f['members']) for f in folds),
        original_unique_targets=sum(len({m['old_key'] for m in f['members']}) for f in folds),
        changed_identities=sum(m['changed'] for f in folds for m in f['members']))
    if manifest['identities'] != 7840 or manifest['original_unique_targets'] != 5712:
        raise ValueError('reconstructed registry differs from the original 7840 identities / 5712 targets')
    write_json(output/'impact-manifest.json', manifest)
    return manifest


def freeze_remediation(output, comparison_family_path):
    output = Path(output)
    binding = _read(output/'input-binding.json')
    verify_binding(binding)
    family = _read(comparison_family_path)
    if not isinstance(family, list) or not family or len({r['id'] for r in family}) != len(family):
        raise ValueError('comparison family requires unique explicit hypothesis identities')
    manifest = _read(output/'impact-manifest.json')
    artifacts = [output/'impact-manifest.json', output/'impact-matrix.parquet', output/'definition.json']
    artifacts.extend(output/name for name in ('beta.parquet', 'volatility.parquet', 'market.parquet', 'open.parquet'))
    artifacts.extend(sorted(Path(__file__).parent.glob('cross_sectional_neutrality*.py')))
    if (output/'protocol.json').exists():
        artifacts.append(output/'protocol.json')
    postprocess = Path(__file__).parents[3]/'tools'/'research'/'complete_cross_sectional_remediation.py'
    if postprocess.exists():
        artifacts.append(postprocess)
    artifacts.extend(sorted(output.glob('*/old/*.npy')))
    artifacts.extend(sorted(output.glob('*/new/*.npy')))
    frozen = dict(input_binding=binding, artifact_binding={str(p.resolve()): file_hash(p) for p in artifacts},
        comparison_family=family, scope='HISTORICAL_OBSERVED_NOT_FRESH_OOS',
        affected=[dict(fold=f['fold']['id'], id=m['id']) for f in manifest['folds'] for m in f['members'] if m['changed']],
        neutral_tolerance=1e-10, audit_tolerance_usdt=1e-6,
        selection='FULLY_LIQUIDATED_NONDEFAULT_NET_RETURN_DESC_ID_ASC',
        beta='CONTEMPORANEOUS_720H_ROLLING_QUALIFIED_MARKET', volatility_hours=168)
    path = output/'supplemental-contract.json'
    if path.exists():
        if _read(path) != frozen:
            raise ValueError('supplemental freeze cannot be changed')
    else:
        write_json(path, frozen)
    return frozen


def audit_capture(capture, task, funding, definition):
    """Independently reconstruct a saved replay, separate from worker execution."""
    from factorlab.research.cross_sectional_audit import audit_replay
    capture = Path(capture)
    terminal = _read(capture/'terminal.json')
    summary = _read(capture/'summary.json')
    from decimal import Decimal
    fills = pd.read_csv(capture/'fills.csv')
    quantities = {}
    for row in fills.to_dict('records'):
        quantities[row['symbol']] = quantities.get(row['symbol'], Decimal(0)) + (
            Decimal(str(row['quantity'])) * (1 if row['side'] == 'BUY' else -1))
    result = dict(fills=fills, terminal=terminal, metrics=summary,
        residuals={s: float(q) for s, q in quantities.items() if q})
    audit = audit_replay(result, funding,
        capital=definition['contract']['portfolio']['initial_capital_usdt'],
        start=pd.Timestamp(task['window'][0]), end=pd.Timestamp(task['window'][1]),
        tolerance=1e-6, adverse_hourly_rate_shift=task['case'].get('adverse_hourly_rate_shift', 0.),
        spot_symbols=definition['contract']['portfolio'].get('spot_symbols', ()),
        spot_capital=definition['contract']['portfolio'].get('spot_initial_capital_usdt'))
    write_json(capture/'independent-audit.json', audit)
    if not audit['passed']:
        raise ValueError(f'independent replay audit failed: {capture}')
    return audit


def _commit(root, records):
    journal = append_journal(root)
    with journal.open('a', encoding='utf-8') as stream:
        for record in records:
            stream.write(json.dumps(record, allow_nan=False)+'\n')
            stream.flush()


def run_replay(output, *, workers=12, resume=False):
    from factorlab.research.cross_sectional_parallel import bounded_results, stage_inputs, _load_inputs
    from factorlab.research.cross_sectional_economic_data import prepare_execution_panel
    from factorlab.research.cross_sectional_data import load_public_panel
    output = Path(output)
    frozen = _read(output/'supplemental-contract.json')
    verify_binding(frozen['input_binding'])
    verify_binding(frozen['artifact_binding'])
    manifest, definition = _read(output/'impact-manifest.json'), _read(output/'definition.json')
    execution = output/'replay'
    execution.mkdir(exist_ok=resume)
    input_root = output/'parallel-inputs'
    if not input_root.exists():
        bars, funding, rules, _ = prepare_execution_panel(load_public_panel(Path(manifest['data'])),
            *definition['contract']['historical_scope'].split('/'))
        symbols = manifest['symbols']
        stage_inputs(input_root, {s: bars[s] for s in symbols}, {s: funding[s] for s in symbols},
            {s: rules[s] for s in symbols}, definition)
    stage_binding_path = execution/'staged-input-binding.json'
    if stage_binding_path.exists():
        verify_binding(_read(stage_binding_path))
    else:
        write_json(stage_binding_path, {str(p.resolve()): file_hash(p) for p in sorted(input_root.iterdir())})
    _, funding, _, _ = _load_inputs(input_root)
    cases = definition['contract']['cost_cases']
    if len(cases) != 4:
        raise ValueError('supplement requires the four frozen execution cases')
    base = next(c for c in cases if c['id'] == 'base')
    all_selections, all_tests = [], []
    for item in manifest['folds']:
        fold = item['fold']
        root = execution/fold['id']
        root.mkdir(exist_ok=resume)
        completed, _ = load_completed(root)
        original, fragments = load_completed(Path(manifest['original_root'])/fold['id'])
        if fragments:
            raise ValueError('original completed journals contain uncommitted fragments')
        if set(original) != {m['id'] for m in item['members']}:
            raise ValueError('original identity registry mismatch')
        aliases = {}
        reused = []
        for member in item['members']:
            if member['id'] in completed:
                continue
            if not member['validation_changed']:
                reused.append(dict(original[member['id']], reuse_original=True))
            else:
                aliases.setdefault(member['new_key'], []).append(member)
        _commit(root, reused)
        completed.update({r['id']: r for r in reused})
        tasks = []
        for key, members in aliases.items():
            capture = root/'validation'/key
            task = dict(input_root=str(input_root.resolve()), target_root=str((output/fold['id']/'new').resolve()),
                target_key=key, window=fold['validation'], case=base, members=members, capture=str(capture.resolve()))
            if capture.exists():
                if not (capture/'targets.parquet').exists():
                    raise ValueError(f'incomplete validation capture requires explicit recovery: {capture}')
                audit_capture(capture, task, funding, definition)
                records = [dict(id=m['id'], signal=m['signal'], candidate=m['candidate'],
                    **_read(capture/'summary.json'), equivalent_to=members[0]['id'], capture=task['capture']) for m in members]
                _commit(root, records)
                completed.update({r['id']: r for r in records})
            else:
                tasks.append(task)
        write_json(root/'validation-task-manifest.json', tasks)
        for task, result in bounded_results(tasks, workers):
            audit_capture(task['capture'], task, funding, definition)
            records = [dict(id=m['id'], signal=m['signal'], candidate=m['candidate'],
                **result['summary'], equivalent_to=task['members'][0]['id'], capture=task['capture']) for m in task['members']]
            _commit(root, records)
            completed.update({r['id']: r for r in records})
        maximum = definition['contract']['portfolio']['max_validation_selected_finalists']
        selected = dict(A=[completed[r['id']] for r in item['original_selected']],
                        B=rank_valid(completed.values(), maximum))
        for method in ('notional_neutral', 'beta_neutral', 'risk_budget'):
            ids = {m['id'] for m in item['members'] if m['method'] == method}
            selected[method] = rank_valid((r for i, r in completed.items() if i in ids), 1)
        lock = dict(fold=fold, selections=selected, selection_source='VALIDATION_ONLY', attempts=len(completed),
            original_selected=item['original_selected'], original_root=manifest['original_root'],
            target_root=str((output/fold['id']/'new').resolve()),
            members=item['members'])
        lock_path = root/'selection-lock.json'
        if lock_path.exists() and _read(lock_path) != lock:
            raise ValueError('resume changes validation selection lock')
        write_json(lock_path, lock)
        all_selections.append(lock)
        by_id = {m['id']: m for m in item['members']}
        tests = []
        for identity in sorted({r['id'] for rows in selected.values() for r in rows}):
            member = by_id[identity]
            for case in cases:
                original_case_root = (ORIGINAL_ADVERSE_ROOT if case['id'] == 'adverse_funding'
                    else Path(manifest['original_root']))/fold['id']/identity/case['id']
                reuse = (not member['test_changed'] and all((original_case_root/name).exists()
                    for name in ('daily.csv', 'summary.json', 'terminal.json')))
                capture = original_case_root if reuse else root/'test'/member['new_key']/case['id']
                tests.append(dict(input_root=str(input_root.resolve()), target_root=str((output/fold['id']/'new').resolve()),
                    target_key=member['new_key'], window=fold['test'], case=case, id=identity,
                    fold=fold['id'], capture=str(capture.resolve()), reuse_original=reuse))
        all_tests.extend(tests)
        unique = {(t['target_key'], t['case']['id']): t for t in tests if not t['reuse_original']}
        pending = []
        for task in unique.values():
            capture = Path(task['capture'])
            if (capture/'independent-audit.json').exists():
                continue
            if capture.exists():
                raise ValueError(f'incomplete capture requires explicit recovery: {capture}')
            pending.append(task)
        write_json(root/'test-task-manifest.json', tests)
        for task, _ in bounded_results(pending, workers):
            audit_capture(task['capture'], task, funding, definition)
    write_json(execution/'selection-manifest.json', all_selections)
    write_json(execution/'test-task-manifest.json', all_tests)
    return all_selections
