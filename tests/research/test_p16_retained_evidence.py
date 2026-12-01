"""Retained evidence must preserve failed accounts and the full declared family."""
import json
from pathlib import Path

import numpy as np
import pytest

from factorlab.metrics.robustness import holm_adjust

ROOT = Path(__file__).resolve().parents[2]/'docs/research/p16-r01/evidence'


def test_all_accounts_audits_and_full_holm_family_are_retained():
    liquidity = json.loads((ROOT/'liquidity-carry.json').read_text())
    family = json.loads((ROOT/'account-family.json').read_text())
    provenance = json.loads((ROOT/'provenance.json').read_text())
    accounts = liquidity['accounts']+family['basis_accounts']
    assert len(accounts) == len({r['id'] for r in accounts}) == 54
    assert all(r['audit']['passed'] for r in accounts)
    assert len(family['primary']) == family['primary_family_size'] == 18
    assert sum(r['primary_p_value'] is None for r in family['primary']) == 6
    adjusted = holm_adjust([np.nan if r['primary_p_value'] is None else r['primary_p_value']
        for r in family['primary']], 18)
    for row, expected in zip(family['primary'], adjusted, strict=True):
        if np.isfinite(expected):
            assert row['holm_p_value'] == pytest.approx(expected, abs=1e-12)
        else:
            assert row['holm_p_value'] is None
        assert row['holm_reject'] is False
    assert provenance['conclusion'] == 'NO_QUALIFIED_CANDIDATE'
    assert any(not r['summary']['fully_liquidated'] for r in liquidity['accounts'])
    for row in family['basis_accounts']:
        if '--candidate--' in row['id']:
            assert row['summary']['net_return'] < 0


def test_compact_evidence_has_no_private_path_bindings():
    for path in ROOT.glob('*.json'):
        text = path.read_text()
        assert 'D:/Code/' not in text
        assert 'D:\\\\Code' not in text
        assert 'T:/TEMP' not in text
