"""Exact candidate scope, historical knowledge and separated valuation contracts."""
from copy import deepcopy
from dataclasses import asdict
from decimal import Decimal
import importlib.util
from pathlib import Path

import pytest

from factorlab.data.evidence import json_bytes, sha256
from factorlab.data.market_evidence_sidecar import (
    POLICY, SAFETY, SCHEMA, load_sidecar,
)
from tests.research.evidence_scope import ALLOWED, SUSPENSION_DATES, SCOPE
from factorlab.backtest.rules import PriceLimitSchedule
from factorlab.errors import DataQualityError


@pytest.fixture
def case(tmp_path):
    manifest = b'{"test_source":"synthetic"}'
    public = b'synthetic independent issuer suspension and risk notice'
    digest = sha256(public)
    obs = dict(security="009992.SZ", date="2051-04-25", field="raw_close",
               status="OBSERVED_RAW_CLOSE", price="14.24", volume=100,
               source_sha256=sha256(b'synthetic observed price shard'))
    observation_bytes = json_bytes(obs)
    documents = {digest: public, sha256(observation_bytes): observation_bytes,
                 obs["source_sha256"]: b'synthetic observed price shard'}
    rows = []
    def row(security, day, field, value, evidence):
        return dict(target_security=security, target_date=day, field=field,
            original_value=None, candidate_value=value, evidence_class=evidence,
            source_uri="synthetic://document", source_document_sha256=digest,
            source_publication_time="2051-04-26", known_at_status="EX_POST_ONLY",
            retrospectively_verified_at="2054-11-11T12:00:00+08:00",
            verification_status="DOCUMENT_CONFIRMED", consumption_scope="RESEARCH_CANDIDATE_ONLY",
            limitation="Synthetic evidence does not authorize trading")
    for day in SUSPENSION_DATES:
        rows.append(row("009992.SZ", day, "suspension_confirmed", True, "ISSUER_CONFIRMED_SUSPENSION"))
        carry = row("009992.SZ", day, "valuation_mark", "14.24", "MODEL_VALUATION_ASSUMPTION")
        carry.update(source_document_sha256=sha256(observation_bytes), valuation_policy=POLICY,
            valuation_policy_version="1", valuation_status="MODEL_VALUATION_ASSUMPTION",
            valuation_source_date="2051-04-25", valuation_source_price="14.24",
            valuation_source_price_identity=obs["source_sha256"], nontradable=True)
        rows.append(carry)
    st = row("009991.SZ", "2051-05-08", "is_st", True, "ISSUER_RISK_DESIGNATION")
    st.update(known_at_status="SIGNAL_TIME_STATE_KNOWN", source_publication_time="2051-04-29")
    rows.append(st)
    rows.append(row("009991.SZ", "2051-05-08", "trading_observed", True, "EX_POST_TRADING_CONFIRMED"))
    rows[-1]["source_publication_time"] = "2051-05-10T02:46:00+08:00"
    rows.append(row("009991.SZ", "2051-05-08", "execution_price_available", True, "EXECUTION_PRICE_AVAILABLE"))
    payload = dict(schema=SCHEMA, version=1, source_manifest_sha256=sha256(manifest), safety=list(SAFETY), candidates=rows)
    originals = {k: None for k in ALLOWED}
    def load(p=None, m=None, original=None, docs=None):
        path = tmp_path / "sidecar.json"
        path.write_bytes(json_bytes(payload if p is None else p))
        return load_sidecar(path, scope=SCOPE, source_manifest=manifest if m is None else m,
            originals=originals if original is None else original, documents=documents if docs is None else docs)
    return payload, obs, load, originals, documents


@pytest.fixture
def targeted_009991(case):
    payload, _, load, _, documents = case
    source = b'synthetic 009991 observed April 28 shard'
    observation = dict(security='009991.SZ', date='2051-04-28', field='raw_close',
        status='OBSERVED_RAW_CLOSE', price='1.32', volume=240000, source_sha256=sha256(source))
    capsule = json_bytes(observation)
    documents[sha256(source)] = source
    documents[sha256(capsule)] = capsule
    row = deepcopy(payload['candidates'][1])
    row.update(target_security='009991.SZ', target_date='2051-05-04', candidate_value='1.32',
        source_document_sha256=sha256(capsule), valuation_source_date='2051-04-28',
        valuation_source_price='1.32', valuation_source_price_identity=sha256(source),
        suspension_evidence=dict(security='009991.SZ', start_date='2051-05-04',
            resume_date='2051-05-05', document_sha256=sha256(documents[payload['candidates'][0]['source_document_sha256']]),
            publication_time='2051-04-29', evidence_class='ISSUER_CONFIRMED_SUSPENSION',
            verification_status='DOCUMENT_CONFIRMED'))
    payload['candidates'].append(row)
    return observation, row, load, documents


def test_009991_exact_separated_carry(targeted_009991):
    obs, _, load, _ = targeted_009991
    value = load().carry('009991.SZ', '2051-05-04', shares=138800, raw_close=None,
        previous_observation=obs)
    assert value.book_value == Decimal('183216.00')
    assert value.raw_close is None and value.nontradable
    assert value.valuation_status == 'MODEL_VALUATION_ASSUMPTION'
    assert value.valuation_source_date == '2051-04-28'
    with pytest.raises(DataQualityError):
        load().fact('009991.SZ', '2051-05-04', 'suspension_confirmed')
    with pytest.raises(DataQualityError):
        load().fact('009991.SZ', '2051-05-04', 'valuation_mark', purpose='SIGNAL_STATE', cutoff='2051-05-04')


@pytest.mark.parametrize('field,value', [('security','009992.SZ'), ('start_date','2051-04-28'),
    ('resume_date','2051-05-08'), ('publication_time','2051-05-05'),
    ('verification_status','UNKNOWN'), ('evidence_class','VENDOR_FILL'), ('document_sha256','0'*64)])
def test_009991_independent_suspension_binding(targeted_009991, field, value):
    _, row, load, _ = targeted_009991
    row['suspension_evidence'][field] = value
    with pytest.raises(DataQualityError):
        load()


@pytest.mark.parametrize('day', ['2051-04-28', '2051-05-05', '2051-05-08'])
def test_009991_no_adjacent_carry(targeted_009991, day):
    obs, _, load, _ = targeted_009991
    with pytest.raises(DataQualityError):
        load().carry('009991.SZ', day, shares=138800, raw_close=None, previous_observation=obs)


@pytest.mark.parametrize('shares,raw_close', [(0,None), (-1,None), (True,None), (138800,1.32)])
def test_009991_no_new_holding_or_observed_close_carry(targeted_009991, shares, raw_close):
    obs, _, load, _ = targeted_009991
    with pytest.raises(DataQualityError):
        load().carry('009991.SZ', '2051-05-04', shares=shares, raw_close=raw_close, previous_observation=obs)


def test_009991_wrong_last_observation_refused(targeted_009991):
    obs, row, load, documents = targeted_009991
    wrong = dict(obs, date='2051-04-25')
    capsule = json_bytes(wrong)
    documents[sha256(capsule)] = capsule
    row.update(source_document_sha256=sha256(capsule), valuation_source_date='2051-04-25')
    with pytest.raises(DataQualityError):
        load()


@pytest.mark.parametrize("day", SUSPENSION_DATES)
def test_exact_suspension_and_existing_holdings(case, day):
    _, obs, load, _, _ = case
    result = load().carry("009992.SZ", day, shares=13300, raw_close=None, previous_observation=obs)
    assert result.book_value == Decimal("189392.00")
    assert result.nontradable and result.raw_close is None
    assert result.valuation_status == "MODEL_VALUATION_ASSUMPTION"
    assert result.valuation_source_date == "2051-04-25"
    assert result.valuation_source_price_sha256 == obs["source_sha256"]


def test_no_observed_or_execution_price_injection(case):
    _, obs, load, _, _ = case
    raw = dict(raw_open=None, raw_close=None)
    result = load().carry("009992.SZ", "2051-04-26", shares=13600,
                          raw_close=raw["raw_close"], previous_observation=obs)
    assert raw == dict(raw_open=None, raw_close=None)
    assert not {"raw_open", "execution_price", "fill_price"} & asdict(result).keys()
    with pytest.raises(DataQualityError):
        load().fact("009992.SZ", "2051-04-26", "valuation_mark", purpose="EXECUTION")


@pytest.mark.parametrize("security,day,field", [
    ("002409.SZ", "2051-04-26", "valuation_mark"),
    ("009992.SZ", "2051-04-25", "valuation_mark"),
    ("009992.SZ", "2051-05-05", "valuation_mark"),
    ("009992.SZ", "2051-04-26", "raw_open"),
    ("009991.SZ", "2051-05-09", "is_st"),
    ("009991.SZ", "2051-05-08", "trade_status"),
])
def test_scope_does_not_expand(case, security, day, field):
    with pytest.raises(DataQualityError):
        case[2]().fact(security, day, field)


@pytest.mark.parametrize("field,value", [
    ("price", None), ("price", "0"), ("date", "2051-05-05"),
    ("status", "MODEL_VALUATION_ASSUMPTION"), ("security", "009991.SZ"),
    ("volume", 0), ("source_sha256", "0" * 64),
])
def test_bad_previous_observation_refused(case, field, value):
    _, obs, load, _, _ = case
    p = dict(obs, **{field: value})
    with pytest.raises(DataQualityError):
        load().carry("009992.SZ", "2051-04-26", shares=13300, raw_close=None, previous_observation=p)


def test_missing_previous_observation_refused(case):
    with pytest.raises(DataQualityError):
        case[2]().carry("009992.SZ", "2051-04-26", shares=1, raw_close=None, previous_observation=None)


def test_missing_independent_suspension_refused(case):
    payload, obs, load, _, _ = case
    payload["candidates"] = [r for r in payload["candidates"] if r["field"] != "suspension_confirmed"]
    with pytest.raises(DataQualityError):
        load().carry("009992.SZ", "2051-04-26", shares=1, raw_close=None, previous_observation=obs)


def test_observed_resumption_not_carried(case):
    _, obs, load, _, _ = case
    with pytest.raises(DataQualityError):
        load().carry("009992.SZ", "2051-05-05", shares=1, raw_close=13.52, previous_observation=obs)
    import pandas as pd
    from factorlab.backtest.execution import AShareExecutionBacktester
    dates = pd.to_datetime(["2051-04-24", "2051-04-25", "2051-04-26", "2051-05-05"])
    bars = pd.DataFrame(dict(date=dates, symbol="009992.SZ", raw_open=[14.24, 14.24, None, 14.26],
        raw_close=[14.24, 14.24, None, 13.52], volume=[100000, 100000, 0, 100000],
        trade_status=[1, 1, 0, 1], is_st=False))
    benchmark = pd.DataFrame(dict(date=dates, adj_open=1., adj_close=1.))
    targets = pd.DataFrame([dict(date=dates[0], symbol="009992.SZ", target_weight=.1)])
    result = AShareExecutionBacktester().run_target_weights(targets, bars, benchmark)
    held = result.positions.set_index("date")
    assert held.loc[dates[2], "mark_price"] == 14.24
    assert held.loc[dates[3], "mark_price"] == 13.52
    assert not (result.trades.execution_date == dates[2]).any()
    assert pd.isna(bars.loc[2, "raw_close"])


def test_unknown_status_and_st_are_not_defaults(case):
    _, _, load, originals, _ = case
    evidence = load()
    assert all(v is None for v in originals.values())
    with pytest.raises(DataQualityError):
        evidence.fact("009991.SZ", "2051-05-08", "trade_status")
    assert evidence.fact("009991.SZ", "2051-05-08", "is_st", purpose="SIGNAL_STATE",
                         cutoff="2051-05-05T15:00:00+08:00").candidate_value is True
    with pytest.raises(DataQualityError):
        evidence.fact("009991.SZ", "2051-05-08", "is_st", purpose="SIGNAL_STATE", cutoff="2051-04-28")


def test_ex_post_does_not_authorize_signal_or_execution(case):
    evidence = case[2]()
    for purpose in ("SIGNAL_STATE", "EXECUTION"):
        with pytest.raises(DataQualityError):
            evidence.fact("009991.SZ", "2051-05-08", "trading_observed", purpose=purpose,
                          cutoff="2051-05-08T09:30:00+08:00")
    payload = deepcopy(case[0])
    payload["candidates"][-2]["known_at_status"] = "SIGNAL_TIME_STATE_KNOWN"
    with pytest.raises(DataQualityError):
        case[2](payload)


def test_unknown_limit_evidence_never_authorizes_order(case):
    with pytest.raises(DataQualityError):
        case[2]().fact("009991.SZ", "2051-05-08", "execution_price_available", purpose="EXECUTION")
    blocked, bounds = PriceLimitSchedule.a_share_default().blocks(
        "009991.SZ", "2051-05-08", "sell", 1.20, 1.26, is_st=True)
    assert blocked and bounds.lower == 1.20


def test_manifest_drift_refused(case):
    with pytest.raises(DataQualityError):
        case[2](m=b'changed')


def test_conflicting_source_refused(case):
    payload = deepcopy(case[0])
    conflicting = dict(payload["candidates"][0], candidate_value=False)
    payload["candidates"].append(conflicting)
    with pytest.raises(DataQualityError):
        case[2](payload)


def test_changed_document_refused(case):
    docs = dict(case[4])
    docs[next(iter(docs))] = b'changed'
    with pytest.raises(DataQualityError):
        case[2](docs=docs)


@pytest.mark.parametrize("value", [0, False])
def test_null_original_is_not_zero_or_false(case, value):
    originals = dict(case[3])
    originals[("009991.SZ", "2051-05-08", "is_st")] = value
    with pytest.raises(DataQualityError):
        case[2](original=originals)


def test_safety_cannot_upgrade(case):
    assert case[2]().safety == SAFETY
    payload = deepcopy(case[0]); payload["safety"] = []
    with pytest.raises(DataQualityError):
        case[2](payload)


@pytest.mark.parametrize("field,value", [("verification_status", "UNKNOWN"),
    ("candidate_value", False), ("evidence_class", "EX_POST_TRADING_CONFIRMED")])
def test_unproven_st_not_promoted(case, field, value):
    payload = deepcopy(case[0]); payload["candidates"][-3][field] = value
    with pytest.raises(DataQualityError):
        case[2](payload)


def test_missing_original_price_source_refused(case):
    docs = dict(case[4]); del docs[case[1]["source_sha256"]]
    with pytest.raises(DataQualityError):
        case[2](docs=docs)


@pytest.mark.parametrize("vendor", ["CSMAR", "CNRDS"])
def test_bounded_vendor_reader(tmp_path, vendor):
    import io
    import zipfile
    from openpyxl import Workbook
    from factorlab.data.bounded_evidence import sorted_workbook_rows
    workbook = Workbook(); sheet = workbook.active
    if vendor == "CSMAR":
        for _ in range(3):
            sheet.append(["header"] * 27)
        row = [None] * 27
        row[:10] = ["009991", "2051-05-08", 4, 3, "0", 2., 2., 2., 2., 1200]
        sheet.append(row)
        for day in SUSPENSION_DATES:
            sheet.append(["009992", day, 4, 1, "1", 9., 9., 9., 9., 0])
        sheet.append(["002409", "2051-04-25"])
        member = "TRDNEW_Dalyr.xlsx"
    else:
        sheet.append(["header"] * 19); sheet.append(["description"] * 19)
        for day in SUSPENSION_DATES:
            sheet.append(["009992", "synthetic", day, 9., 9., 9., 9.])
        sheet.append(["002409", "synthetic", "2051-04-25"])
        member = "2023/个股日回报率-2023_1.xlsx"
    stream = io.BytesIO(); workbook.save(stream)
    archive = tmp_path / "vendor.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr(member, stream.getvalue())
    keys = {('009992', day) for day in SUSPENSION_DATES} | {('009991', '2051-05-08')}
    result = sorted_workbook_rows(archive, member=member,
        first_row=4 if vendor == 'CSMAR' else 3, width=27 if vendor == 'CSMAR' else 19,
        date_column=1 if vendor == 'CSMAR' else 2, keys=keys)
    result['suspension_filled_rows'] = sum(str(row[0]) == '009992' and str(row[4]) == '1'
        and float(row[9]) == 0 for _, row in result['rows']) if vendor == 'CSMAR' else 0
    result['target_009991_rows'] = sum(str(row[0]) == '009991' for _, row in result['rows'])
    assert result["target_rows"] == (5 if vendor == "CSMAR" else 4)
    assert result["scanned_prefix_rows"] == (6 if vendor == "CSMAR" else 5)
    if vendor == "CSMAR":
        assert result["suspension_filled_rows"] == 4
    else:
        assert result["target_009991_rows"] == 0


@pytest.mark.parametrize("field,value", [("target_security", "000001.SZ"),
    ("target_date", "2051-05-05"), ("field", "raw_close"),
    ("nontradable", False), ("valuation_status", "OBSERVED_RAW_CLOSE")])
def test_forged_valuation_contract_refused(case, field, value):
    payload = deepcopy(case[0]); payload["candidates"][1][field] = value
    with pytest.raises(DataQualityError):
        case[2](payload)
