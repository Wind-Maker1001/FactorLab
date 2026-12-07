from copy import deepcopy

import pytest

from factorlab.experiments.research_data_discovery import match_asset, match_catalog


def partition(name, start, end, *, symbol='BTC', source='BINANCE', **changes):
    return dict(asset_id=name, catalog_root='store', source=source, data_type='bars_1h',
                dataset_id='bars_1h', version='v1', frequency='1h', symbols=[symbol],
                fields=['open_time', 'close'], units={'close': 'USDT'},
                price_adjustment='raw', start=start, end=end, gaps=[],
                qualification={'historical_pit': False}, accessibility='NOT_CHECKED',
                location={'path': name}) | changes


REQUEST = dict(symbols=['BTC'], fields=['close'], start='2026-01-31T22:00:00Z',
               end='2026-02-01T02:00:00Z', end_exclusive=True)


def pieces():
    return [partition('jan', '2026-01-31T22:00:00Z', '2026-01-31T23:00:00Z'),
            partition('feb', '2026-02-01T00:00:00Z', '2026-02-01T01:00:00Z')]


def test_full_request_aggregates_months_before_display_paging():
    report = match_catalog(pieces(), REQUEST, limit=1)
    assert report['candidate_scope'] == 'ALL_REGISTERED_ASSETS'
    assert report['examined_assets'] == 2
    assert report['candidate_groups'] == 1
    candidate = report['candidates'][0]
    assert candidate['state'] == 'EXACT_MATCH'
    assert candidate['asset_ids'] == ['jan', 'feb']
    assert candidate['usable'] is None
    assert not report['automatic_selection']
    assert candidate['coverage']['BTC']['missing_intervals'] == []


@pytest.mark.parametrize('change', [dict(source='GATE'), dict(version='v2'),
                                   dict(units={'close': 'USD'}), dict(price_adjustment='hfq'),
                                   dict(dataset_id='another')])
def test_incompatible_partitions_never_fuse(change):
    rows = pieces()
    rows[1].update(change)
    result = match_catalog(rows, REQUEST)
    assert result['candidate_groups'] == 2
    assert all(c['state'] == 'PARTIAL_MATCH' for c in result['candidates'])


def test_internal_gap_and_security_gap_are_explicit():
    rows = pieces()
    rows[0]['gaps'] = ['2026-01-31T23:00:00Z']
    candidate = match_catalog(rows, REQUEST | {'symbols': ['BTC', 'ETH']})['candidates'][0]
    assert candidate['state'] == 'PARTIAL_MATCH'
    assert candidate['coverage']['BTC']['missing_intervals'] == [dict(
        start='2026-01-31T23:00:00+00:00', end='2026-02-01T00:00:00+00:00', end_exclusive=True)]
    assert candidate['coverage']['ETH']['reason'] == 'SECURITY_NOT_COVERED'


def test_right_edge_gap_is_outside_exclusive_request():
    rows = pieces()
    rows[1]['gaps'] = ['2026-02-01T01:00:00Z']
    result = match_catalog(rows, REQUEST | {'end': '2026-02-01T01:00:00Z'})
    assert result['candidates'][0]['state'] == 'EXACT_MATCH'


def test_event_envelope_and_unknown_coverage_do_not_become_complete():
    row = pieces()[0] | {'frequency': None, 'data_type': 'funding', 'gaps': []}
    assert match_catalog([row], REQUEST)['candidates'][0]['state'] == 'UNCONFIRMED'
    row = pieces()[0] | {'gaps': None}
    assert match_catalog([row], REQUEST)['candidates'][0]['coverage']['BTC']['state'] == 'UNCONFIRMED'


def test_grid_alignment_not_assumed():
    row = pieces()[0] | {'start': '2026-01-31T22:30:00Z'}
    result = match_catalog([row], REQUEST)['candidates'][0]
    assert result['coverage']['BTC']['reason'] == 'OBSERVATION_GRID_ALIGNMENT_UNKNOWN'


def test_all_semantic_obstructions_survive():
    row = pieces()[0] | {'accessibility': 'PERMISSION_DENIED', 'purposes': ['internal_research']}
    requirement = dict(units={'close': 'USD'}, price_adjustment='hfq',
                       purpose='redistribution', historical_pit=True, accessibility='READABLE')
    result = match_catalog([row], requirement)['candidates'][0]
    assert {d['state'] for d in result['diagnostics']} == {
        'UNIT_INCOMPATIBLE', 'PRICE_ADJUSTMENT_INCOMPATIBLE', 'LICENSE_RESTRICTED',
        'HISTORICAL_QUALIFICATION_INSUFFICIENT', 'ACCESS_UNAVAILABLE'}


@pytest.mark.parametrize('requirement', [dict(units=['USD']), dict(units={'close': ''}),
    dict(end_exclusive=1), dict(purpose=''), dict(security_ids='BTC')])
def test_new_requirement_validation(requirement):
    with pytest.raises(ValueError):
        match_catalog([], requirement)


@pytest.mark.parametrize('matcher', [match_asset, lambda row, req: match_catalog([row], req)['candidates'][0]])
def test_missing_member_obstructs_without_access_constraint(matcher):
    row = pieces()[0] | {'accessibility': 'MEMBER_MISSING'}
    result = matcher(row, {})
    assert result['state'] == 'ACCESS_UNAVAILABLE'
    assert matcher(row, {'accessibility': 'MEMBER_MISSING'})['state'] == 'ACCESS_UNAVAILABLE'


@pytest.mark.parametrize('explicit_access', [False, True])
def test_access_and_bindings_only_use_requested_security_and_time(explicit_access):
    rows = [partition('old', '2025-12-01', '2025-12-31', accessibility='MEMBER_MISSING'),
            partition('eth', '2026-01-31T22:00:00Z', '2026-02-01T01:00:00Z',
                      symbol='ETH', accessibility='PERMISSION_DENIED'),
            *[row | {'accessibility': 'READABLE'} for row in pieces()],
            partition('after', REQUEST['end'], '2026-02-02', accessibility='MISSING')]
    req = REQUEST | ({'accessibility': 'READABLE'} if explicit_access else {})
    candidate = match_catalog(rows, req)['candidates'][0]
    assert candidate['state'] == 'EXACT_MATCH'
    assert candidate['asset_ids'] == ['jan', 'feb']
    assert [binding['asset_id'] for binding in candidate['bindings']] == ['jan', 'feb']


@pytest.mark.parametrize('frequency,kind,start,middle,last,end', [
    ('5min', 'open_interest', '2026-01-01T00:00:00Z', '2026-01-01T00:05:00Z',
     '2026-01-01T00:10:00Z', '2026-01-01T00:15:00Z'),
    ('1d', 'onchain', '2026-01-01', '2026-01-02', '2026-01-03', '2026-01-04')])
def test_producer_regular_frequencies_prove_coverage_and_report_gaps(frequency, kind, start, middle, last, end):
    row = partition('regular', start, last, frequency=frequency, data_type=kind, dataset_id=kind)
    req = dict(symbols=['BTC'], start=start, end=end, end_exclusive=True)
    assert match_catalog([row], req)['candidates'][0]['state'] == 'EXACT_MATCH'
    candidate = match_catalog([row | {'gaps': [middle]}], req)['candidates'][0]
    assert candidate['state'] == 'PARTIAL_MATCH'
    assert candidate['coverage']['BTC']['missing_intervals'] == [dict(
        start=middle.replace('Z', '+00:00') if 'T' in middle else middle + 'T00:00:00+00:00',
        end=last.replace('Z', '+00:00') if 'T' in last else last + 'T00:00:00+00:00',
        end_exclusive=True)]


@pytest.mark.parametrize('exclusive,expected', [(True, 'EXACT_MATCH'), (False, 'PARTIAL_MATCH')])
def test_legacy_end_coverage_respects_half_open_opt_in(exclusive, expected):
    row = partition('hour', '2026-01-01T00:00:00Z', '2026-01-01T01:00:00Z')
    req = dict(start=row['start'], end='2026-01-01T02:00:00Z')
    if exclusive:
        req['end_exclusive'] = True
    assert match_asset(row, req)['state'] == expected


@pytest.mark.parametrize('exclusive,expected', [(True, 'EXACT_MATCH'), (False, 'PARTIAL_MATCH')])
def test_legacy_right_edge_gap_respects_half_open_opt_in(exclusive, expected):
    row = partition('hour', '2026-01-01T00:00:00Z', '2026-01-01T02:00:00Z',
                    gaps=['2026-01-01T02:00:00Z'])
    req = dict(start=row['start'], end=row['end'])
    if exclusive:
        req['end_exclusive'] = True
    assert match_asset(row, req)['state'] == expected


def test_missing_catalog_query_does_not_create_index(tmp_path):
    from factorlab.experiments import research_service
    path = tmp_path / 'missing.sqlite'
    with pytest.raises((OSError, ValueError)):
        research_service.match({}, catalog=path)
    assert not path.exists()
