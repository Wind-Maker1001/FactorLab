"""Single V2 research-signal bridge for checkpoint-owned shadow composition."""
import pandas as pd

from .portfolio_runtime import ShadowPortfolio
from .signal_runtime import ResearchSignalStrategy


class PortfolioSignalStrategy(ResearchSignalStrategy):
    """Reuse causal inputs and raw-share conversion from the common signal bridge."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        cfg = self.configuration
        portfolio = cfg['portfolio']
        if (list(portfolio['symbols']) != cfg['trade_symbols']
                or portfolio['variant'].rsplit('_', 1)[1] != portfolio['method']):
            raise ValueError('portfolio symbols or budget method differ from declaration')
        ShadowPortfolio(portfolio, None)

    def calculate_signal(self, close, volume, opening, benchmark, holdings, nav,
                         checkpoint, signal_date, execution):
        from .signal_orders import target_weights_to_orders

        cfg = self.configuration
        composition = cfg['portfolio']
        entry = self._signal()

        def signal(sleeve, account, state, cutoff, day):
            t, d = pd.Timestamp(cutoff), pd.Timestamp(day)
            calculator = entry(sleeve['version'], close.loc[:t], volume.loc[:t], benchmark.loc[:t],
                               **sleeve['signal_parameters'])
            result = calculator.calculate(t, d, account['quantities'], account['nav'],
                                          account['peak'], account['margin_call'], state)
            if pd.Timestamp(result['signal_time']) != t or pd.Timestamp(result['target_execution_time']) != d:
                raise ValueError('sleeve returned different signal or execution dates')
            orders = target_weights_to_orders(
                target_weights=result['target_weights'], symbols=cfg['trade_symbols'],
                close=close.loc[t], volume=volume.loc[t], quantities=account['quantities'],
                nav=account['nav'], **sleeve['order_conversion'])
            return dict(result, orders=[(o['ticker'], o['amount'] * (1 if o['direction'] == 'BUY' else -1))
                                        for o in orders])

        portfolio = ShadowPortfolio(composition, signal)
        state = checkpoint.get('portfolio', {})
        sessions = close.index
        if state:
            last_execution = pd.Timestamp(state['last_execution'])
            steps = list(sessions[(sessions > last_execution) & (sessions <= signal_date)]) + [execution]
        else:
            steps = [execution]
        audit = []
        missed_rebalance = False
        for day in steps:
            t = sessions[sessions < day][-1]
            completed = []
            if state:
                previous = sessions[sessions < t][-1]
                completed.append(dict(date=t.date().isoformat(),
                                      previous=close.loc[previous].to_dict(),
                                      open=opening.loc[t].to_dict(), close=close.loc[t].to_dict()))
            # Past decisions during downtime advance only private research state.
            result = portfolio.transition(state, signal_date=t.date().isoformat(),
                                           execution_date=day.date().isoformat(),
                                           completed_sessions=completed,
                                           actual_margin_call=checkpoint['margin_call'] if day == execution else False)
            state = result['state']
            audit.extend(result['shadow_sessions'])
            if day != execution and result['target_weights'] is not None:
                missed_rebalance = True
        if missed_rebalance and result['target_weights'] is None:
            result['target_weights'] = state['latest_target']
        orders = target_weights_to_orders(
            target_weights=result['target_weights'], symbols=cfg['trade_symbols'],
            close=close.loc[signal_date], volume=volume.loc[signal_date], quantities=holdings,
            nav=nav, **cfg['order_conversion'])
        return dict(target_weights=result['target_weights'], orders=orders,
                    state=dict(checkpoint, portfolio=state),
                    market_state=dict(result['market_state'], shadow_sessions=audit,
                                      missed_rebalance_catchup=missed_rebalance),
                    signal_time=signal_date.date().isoformat(), execution_time=execution.date().isoformat())
