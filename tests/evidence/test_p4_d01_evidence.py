"""An evidence inventory is not a formal market qualification."""
import pytest


def test_real_formal_gate_still_rejects_evidence_inventory():
    from factorlab.data.admission import assert_formal_market_admission
    from factorlab.errors import ProviderError
    with pytest.raises(ProviderError, match='qualification'):
        assert_formal_market_admission(object(), membership=None, calendar=None, bars=None,
            benchmark=None, research_start='2018-01-02', research_end='2018-12-28')
