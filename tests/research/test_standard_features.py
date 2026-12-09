"""Independent numeric references for the published standard feature presets."""
import numpy as np
import pandas as pd
import pytest
from pandas.testing import assert_frame_equal

from factorlab.factors.standard import WINDOWS, catalog, compute


def test_differential_separates_missing_and_finite_calculation():
    from factorlab.research.model_benchmark.diagnostics import differential

    rows = differential(np.array([[1.], [np.nan], [np.inf], [-np.inf], [4.]]),
                        np.array([[1.], [2.], [np.nan], [np.inf], [5.]]), ["x"])
    assert rows[0]["joint_finite"] == 2
    assert rows[0]["finite_mask_mismatch"] == 1
    assert rows[0]["nan_mask_mismatch"] == 2
    assert rows[0]["positive_inf_mismatch"] == 2
    assert rows[0]["negative_inf_mismatch"] == 1
    assert rows[0]["outside_tolerance"] == 1
    assert rows[0]["max_absolute"] == 1.


def test_sequence_calendar_masks_without_imputation():
    from factorlab.dataset.sampling import HistorySampler
    from factorlab.models.factory import FeatureRequirement

    names = tuple(d.name for d in catalog("Alpha360") if "vwap" not in d.input_fields)
    requirement = FeatureRequirement(names, "train_mean", "reject", True,
        representation="sequence", sequence_length=3)
    dates = pd.bdate_range("2020-01-01", periods=3)
    frame = pd.DataFrame({name: [1., np.inf] for name in names})
    frame["date"] = dates[[0, 2]]
    frame["symbol"] = "A"
    batch = HistorySampler(frame, calendar=dates, requirement=requirement).sample(
        [(dates[2], "A")], role="train")
    assert batch.values.shape == (1, 3, len(names))
    assert batch.mask[0, 0].all()
    assert not batch.mask[0, 1:].any()
    assert np.isnan(batch.values[0, 1:]).all()


@pytest.fixture
def bars():
    rng = np.random.default_rng(2601)
    close = 30 + np.cumsum(rng.normal(0, .6, 85))
    return pd.DataFrame({"date": pd.date_range("2020-01-01", periods=85), "symbol": "a",
                         "open": close + rng.normal(0, .2, 85), "high": close+1,
                         "low": close-1, "close": close, "vwap": close+.1,
                         "volume": rng.integers(1, 1000, 85).astype(float)})


def reference158(frame):
    o,h,l,c,v,w = [frame[k] for k in ("open","high","low","close","volume","vwap")]
    eps = 1e-12
    expected = {}
    for name, values in zip(("KMID","KLEN","KMID2","KUP","KUP2","KLOW","KLOW2","KSFT","KSFT2"),
                           ((c-o)/o,(h-l)/o,(c-o)/(h-l+eps),(h-np.maximum(o,c))/o,
                            (h-np.maximum(o,c))/(h-l+eps),(np.minimum(o,c)-l)/o,
                            (np.minimum(o,c)-l)/(h-l+eps),(2*c-h-l)/o,(2*c-h-l)/(h-l+eps))):
        expected[name] = values
    for name, field in (("OPEN",o),("HIGH",h),("LOW",l),("VWAP",w)): expected[name+"0"] = field/c
    families = ("ROC","MA","STD","BETA","RSQR","RESI","MAX","MIN","QTLU","QTLD","RANK","RSV","IMAX","IMIN","IMXD","CORR","CORD","CNTP","CNTN","CNTD","SUMP","SUMN","SUMD","VMA","VSTD","WVMA","VSUMP","VSUMN","VSUMD")
    rows = {family: {} for family in families}
    for n in WINDOWS:
        cr,hr,lr,vr = [s.rolling(n,min_periods=1) for s in (c,h,l,v)]
        def regression(y, kind):
            x = np.arange(len(y), dtype=float)
            valid = ~np.isnan(y)
            if valid.sum()<2: return np.nan
            coef = np.polyfit(x[valid],y[valid],1)
            if kind=="BETA": return coef[0]
            if kind=="RESI": return y[-1]-np.polyval(coef,x[-1])
            return np.corrcoef(x[valid],y[valid])[0,1]**2
        slope = cr.apply(lambda y: regression(y,"BETA"),raw=True)/c
        residual = cr.apply(lambda y: regression(y,"RESI"),raw=True)/c
        rsq = cr.apply(lambda y: regression(y,"RSQR"),raw=True).mask(np.isclose(cr.std(),0,atol=2e-5))
        logv = np.log(v+1)
        ret, logvr = c/c.shift(1), np.log(v/v.shift(1)+1)
        def corr(a,b):
            ar,br = a.rolling(n,min_periods=1),b.rolling(n,min_periods=1)
            return ar.corr(b).mask(np.isclose(ar.std(),0,atol=2e-5)|np.isclose(br.std(),0,atol=2e-5))
        up = (c>c.shift(1)).rolling(n,min_periods=1).mean()
        dn = (c<c.shift(1)).rolling(n,min_periods=1).mean()
        def directional(s):
            d=s.diff()
            p=d.clip(lower=0).rolling(n,min_periods=1).sum()
            m=(-d).clip(lower=0).rolling(n,min_periods=1).sum()
            den=d.abs().rolling(n,min_periods=1).sum()+eps
            return p/den,m/den,(p-m)/den
        sp,sn,sd = directional(c)
        vp,vn,vd = directional(v)
        weighted = ((ret-1).abs()*v).rolling(n,min_periods=1)
        values = (c.shift(n)/c,cr.mean()/c,cr.std()/c,slope,rsq,residual,hr.max()/c,lr.min()/c,
                  cr.quantile(.8)/c,cr.quantile(.2)/c,cr.rank(pct=True),
                  (c-lr.min())/(hr.max()-lr.min()+eps),
                  hr.apply(lambda x:x.argmax()+1,raw=True)/n,
                  lr.apply(lambda x:x.argmin()+1,raw=True)/n,
                  (hr.apply(lambda x:x.argmax()+1,raw=True)-lr.apply(lambda x:x.argmin()+1,raw=True))/n,
                  corr(c,logv),corr(ret,logvr),up,dn,up-dn,sp,sn,sd,
                  vr.mean()/(v+eps),vr.std()/(v+eps),weighted.std()/(weighted.mean()+eps),vp,vn,vd)
        for family,value in zip(families,values): rows[family][n]=value
    for family in families:
        for n in WINDOWS: expected[family+str(n)]=rows[family][n]
    return pd.DataFrame(expected)


def test_all_158_outputs_and_order(bars):
    expected = reference158(bars)
    actual = compute(bars)
    assert actual.shape == (85,158)
    assert_frame_equal(actual,expected,atol=2e-12,rtol=2e-10)
    assert tuple(actual)==tuple(d.name for d in catalog())


def test_all_360_outputs_and_order(bars):
    expected = {}
    for field in ("close","open","high","low","vwap","volume"):
        for lag in range(59,-1,-1):
            expected[field.upper()+str(lag)] = bars[field].shift(lag)/(bars.volume+1e-12 if field=="volume" else bars.close)
    actual = compute(bars,preset="Alpha360")
    assert actual.shape==(85,360)
    assert_frame_equal(actual,pd.DataFrame(expected))


def test_metadata_and_selection(bars):
    defs = {d.name:d for d in catalog()}
    assert defs["CORD60"].lookback==60
    assert defs["MA60"].lookback==59
    assert defs["ROC60"].lookback==60
    assert defs["KMID"].lookback==0
    assert defs["CORR5"].input_fields==("close","volume")
    assert catalog("Alpha360")[0].lookback==59
    names=["STD5","KMID","CORD60"]
    assert_frame_equal(compute(bars,names),compute(bars)[names])
    assert_frame_equal(compute(bars[["close"]],["MA5"]),compute(bars,["MA5"]))
    with pytest.raises(KeyError): compute(bars,["unknown"])
    with pytest.raises(ValueError): compute(bars,["KMID","KMID"])
    with pytest.raises(ValueError): compute(bars.drop(columns="vwap"),["VWAP0"])


@pytest.mark.parametrize("preset",["Alpha158","Alpha360"])
def test_causality_and_instrument_isolation(bars,preset):
    full = compute(bars,preset=preset)
    assert_frame_equal(compute(bars.iloc[:41],preset=preset),full.iloc[:41])
    other=bars.copy()
    other["symbol"]="b"
    other.loc[:,["open","close","high","low","vwap","volume"]]*=2
    mixed=pd.concat([bars,other]).sample(frac=1,random_state=91)
    result=compute(mixed,preset=preset)
    for symbol, group in mixed.groupby("symbol"):
        assert_frame_equal(result.loc[mixed.symbol==symbol],compute(group,preset=preset))


def test_nan_ties_regression_and_partial_windows(bars):
    bars.loc[:6,"close"]=[2,2,np.nan,5,5,5,8]
    bars.loc[:6,"high"]=[3,3,np.nan,6,6,6,9]
    bars.loc[:6,"low"]=[1,1,np.nan,4,4,4,7]
    actual=compute(bars)
    assert_frame_equal(actual,reference158(bars),atol=2e-12,rtol=2e-10)
    assert actual.loc[1,"RANK5"]==.75
    assert actual.loc[1,"IMAX5"]==.2
    # numpy argmax treats the first NaN as the extremum, unlike nanargmax.
    assert actual.loc[3,"IMAX5"]==.6
    assert actual.loc[0,"MA5"]==1
    assert np.isnan(actual.loc[0,"STD5"])
    assert actual.loc[0,"CNTP5"]==0


def test_float32_expression_precision_and_zero_volume_window(bars):
    numeric = ["open", "high", "low", "close", "vwap", "volume"]
    bars[numeric] = bars[numeric].astype(np.float32)
    names = ["KMID", "CORR5", "CORD5", "WVMA5"]
    actual = compute(bars, names)
    expected = reference158(bars)[names]
    assert_frame_equal(actual, expected, check_dtype=False, atol=2e-12, rtol=2e-10)
    # Keep source arithmetic precision: converting fields to float64 changes
    # return ratios before logarithms, correlations, and weighted volatility.
    promoted = bars.copy()
    promoted[numeric] = promoted[numeric].astype(float)
    assert np.max(np.abs(actual.CORD5-compute(promoted, names).CORD5)) > 1e-7
    bars.loc[20:24, "volume"] = 0
    assert compute(bars, ["WVMA5"]).loc[24, "WVMA5"] == 0


def test_zero_denominators_and_near_constant_masks(bars):
    bars.loc[:,"close"]=1+np.arange(len(bars))*1e-7
    bars.loc[:,"volume"]=5+np.arange(len(bars))*1e-7
    out=compute(bars,["RSQR5","CORR5","CORD5","BETA5"])
    assert out[["RSQR5","CORR5","CORD5"]].isna().all().all()
    assert out.BETA5.iloc[1]>0
    bars.loc[3,"open"]=0
    bars.loc[3,"close"]=0
    out=compute(bars,["KMID","OPEN0","MA5"])
    assert np.isnan(out.loc[3,"KMID"])
    assert np.isnan(out.loc[3,"OPEN0"])
    assert np.isposinf(out.loc[3,"MA5"])
