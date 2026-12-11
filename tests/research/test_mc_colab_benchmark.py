"""Generic Monte Carlo storage and bootstrap contracts."""
import numpy as np
import pytest

from factorlab.research.monte_carlo import MonteCarloConfig, MonteCarloInput, MonteCarloRunner
from factorlab.research.monte_carlo.examples import make_inputs
from factorlab.research.monte_carlo.storage import allocate_outputs, disk_summary


@pytest.mark.parametrize('model',['gbm','moving_block_bootstrap'])
def test_exact_disk_backed_outputs_and_profile(tmp_path,model):
    cell=dict(model=model,assets=1)
    c=MonteCarloConfig(model=model,n_paths=257,n_steps=7,batch_size=31,seed=13)
    inputs=make_inputs(cell)
    a=MonteCarloRunner(c).run(inputs)
    b=MonteCarloRunner(c).run(inputs,output_directory=tmp_path/'samples',profile=True)
    np.testing.assert_array_equal(a.terminal_values,b.terminal_values)
    np.testing.assert_array_equal(a.maximum_drawdowns,b.maximum_drawdowns)
    for name in ('var','cvar','loss_probability','drawdown_breach_probability'):
        assert getattr(b,name)==pytest.approx(getattr(a,name),abs=1e-14)
    assert b.terminal_quantiles==pytest.approx(a.terminal_quantiles)
    assert b.drawdown_quantiles==pytest.approx(a.drawdown_quantiles)
    assert 'result_statistics' in b.metadata['phase_seconds']
    assert 'phase_seconds' not in a.metadata
    assert all(v>=0 for v in b.metadata['phase_seconds'].values())
    assert b.metadata['compute']['execution']['batch_size']==31
    with pytest.raises(FileExistsError):
        allocate_outputs(tmp_path/'samples',257)



def test_fractional_tail_crosses_batch_boundary(tmp_path):
    terminal,dd=allocate_outputs(tmp_path/'tail',13)
    losses=np.array([-.5,.1,.9,.2,.2,.4,.8,0.,-.1,.3,.7,.5,.6])
    terminal[:]=1-losses
    dd[:]=np.linspace(0,.7,13)
    r=disk_summary(terminal,dd,tmp_path/'tail',initial=1.,confidence=.81,
        quantiles=(0.,.51,1.),threshold=.35)
    var=.6 + .72*(.7-.6)
    cvar=(.9+.8+.47*.7)/2.47
    assert r['var']==pytest.approx(var)
    assert r['cvar']==pytest.approx(cvar)
    assert r['drawdown_breach_probability']==pytest.approx(np.mean(dd>.35))



def test_fixed_initial_peak_and_bootstrap():
    times=np.array(['2020-01-01','2020-01-02'],dtype='datetime64[D]')
    inputs=MonteCarloInput(weights=[1.],historical_returns=[[-.1],[-.1]],
        timestamps=times,available_at=times,as_of='2020-01-02')
    c=MonteCarloConfig(model='moving_block_bootstrap',n_paths=5,n_steps=3,block_size=1)
    result=MonteCarloRunner(c).run(inputs)
    np.testing.assert_allclose(result.terminal_values,.9**3,rtol=1e-10,atol=1e-12)
    np.testing.assert_allclose(result.maximum_drawdowns,1-.9**3,rtol=1e-10,atol=1e-12)

