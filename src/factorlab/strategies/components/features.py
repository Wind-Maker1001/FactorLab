"""Numerical adapters for bounded V2 observations, never full research panels."""


def factor_scores(event, symbols, factor, *, price_field='close'):
    """Evaluate an existing Factor on bounded bars; omit immature/nonfinite scores.

    ``price_field`` must identify the caller's declared price basis. Values are
    passed to the factor's ``adj_close`` mathematical input without adjustment;
    selecting raw ``close`` does not certify corporate-action-adjusted features.
    """
    import math
    import pandas as pd
    rows = [dict(date=row['effective_at'], symbol=symbol,
                 adj_close=float(row['payload'][price_field]))
            for symbol in symbols
            for row in event['symbols'][symbol]['history']['closed_bar']]
    if not rows:
        return {}
    frame = pd.DataFrame(rows)
    values = factor.compute(frame)
    last = frame.assign(score=values).groupby('symbol', sort=False).tail(1)
    return {row.symbol: float(row.score) for row in last.itertuples()
            if math.isfinite(row.score)}


def prediction_scores(event, symbols, *, reference_symbols=None):
    """Read exact-session predictions already admitted by V2 reference admission.

    The strategy must declare these streams; receipt provenance and knowledge
    clocks remain owned by the existing model/reference admission contract.
    """
    references = dict(zip(symbols, symbols)) if reference_symbols is None else reference_symbols
    return {symbol: float(event['references'][references[symbol]]['history']['prediction'][-1]['payload']['score'])
            for symbol in symbols}
