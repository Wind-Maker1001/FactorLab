"""Explicit square-root impact scenarios over existing constrained replay fills."""
from dataclasses import dataclass
from decimal import Decimal as D

from factorlab.trading.contracts import decimal_value


@dataclass(frozen=True)
class ImpactModel:
    """Sigma and Q/V share a horizon; Q and V share base or quote units."""
    coefficient: D
    horizon: str
    volume_unit: str
    evidence: str
    calibration_source: str

    def __post_init__(self):
        decimal_value(self.coefficient, 'Y')
        if self.evidence not in {'SCENARIO_ASSUMPTION', 'CALIBRATED'}:
            raise ValueError('impact coefficient evidence required')
        if not self.horizon or not self.calibration_source or self.volume_unit not in {'base_units', 'quote_notional'}:
            raise ValueError('explicit horizon, units and coefficient source required')

    def fraction(self, quantity: D, market_volume: D, volatility: D) -> D:
        decimal_value(quantity, 'Q')
        decimal_value(market_volume, 'V', positive=True)
        decimal_value(volatility, 'sigma')
        return self.coefficient * volatility * (quantity / market_volume).sqrt()


def fixed_fill_impact(result, model: ImpactModel, liquidity):
    """Attribute incremental cash friction, keeping replay fills and funding fixed.

    liquidity(fill) returns Q, V, sigma from a declared historical window. This
    does not rerun margin exits or claim to estimate endogenous market response.
    Capital changes must first be replayed through the original constrained engine.
    """
    impact = fee = embedded_slippage = notional = D(0)
    unfilled = {}
    maximum_participation = D(0)
    for _, fill in result.fills.iterrows():
        q, volume, sigma = liquidity(fill)
        fraction = model.fraction(q, volume, sigma)
        amount = D(str(abs(fill['notional'])))
        impact += amount * fraction
        fee += D(str(fill['fee']))
        embedded_slippage += D(str(fill['slippage_cost']))
        notional += amount
        symbol = fill['symbol']
        unfilled[symbol] = unfilled.get(symbol, D(0)) + D(str(fill['unfilled']))
        maximum_participation = max(maximum_participation, q / volume)
    capital = D(str(result.initial_capital))
    baseline_nav = D(str(result.daily['equity'].iloc[-1]))
    return dict(evidence_class='IMPACT_SCENARIO', coefficient=model.coefficient,
                coefficient_evidence=model.evidence, coefficient_source=model.calibration_source,
                horizon=model.horizon, volume_unit=model.volume_unit,
                capital=capital, replay_fill_rate=result.diagnostics['fill_rate'],
                shortfall_coverage='filled attempts only',
                maximum_fill_participation=maximum_participation, unsubmitted_target_shortfall_by_instrument=unfilled,
                baseline_fees=fee, baseline_embedded_slippage=embedded_slippage,
                baseline_filled_notional=notional, incremental_impact_cash_cost=impact,
                baseline_terminal_nav=baseline_nav, fixed_fill_scenario_terminal_nav=baseline_nav - impact,
                baseline_net_return=baseline_nav / capital - 1,
                fixed_fill_scenario_net_return=(baseline_nav - impact) / capital - 1,
                inventory_and_funding_held_fixed=True,
                volume_is_available_depth=False, calibrated_from_demo=False)
