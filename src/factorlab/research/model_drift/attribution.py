"""Evidence-aligned observations, not causal identification from correlations."""
import math


ALIGNMENT = ('model_id', 'account_id', 'start', 'end', 'currency', 'valuation',
             'benchmark_id', 'fee_convention')


def attribute(*, data_quality=None, covariate=None, performance=None,
              relationship=None, signal=None, account=None, risk=None, allocation=None):
    """Gross/net differences are reconciled only for an identical evidence scope.

    Signal/account objects carry ``alignment`` and ``gross_return``;
    account additionally carries ``net_return``, ``fees`` and ``execution_cost``
    in return units. Missing components remain unknown, never synthetic zeros.
    """
    result = dict(interpretation='EVIDENCE_ASSOCIATION_NOT_CAUSAL_IDENTIFICATION',
                  automatic_actions=False)
    for name, evidence in (('data_quality', data_quality), ('covariate_shift', covariate),
                           ('prediction_degradation', performance), ('concept_drift', relationship)):
        result[name] = dict(status='DATA_LIMITED' if evidence is None else 'OBSERVED',
                            evidence=evidence)
    result['economic'] = dict(status='NOT_COMPUTABLE', qualification='DATA_LIMITED',
                              reason='Aligned signal and account evidence required')
    if signal is not None and account is not None:
        left, right = signal['alignment'], account['alignment']
        if set(left) != set(ALIGNMENT) or set(right) != set(ALIGNMENT):
            raise ValueError('Complete economic alignment contract required')
        if left != right:
            result['economic']['reason'] = 'INCOMPATIBLE_ECONOMIC_SCOPE'
        else:
            keys = ('gross_return', 'net_return', 'fees', 'execution_cost')
            values = {key: account.get(key) for key in keys}
            if (signal.get('gross_return') is None or any(v is None for v in values.values())):
                result['economic']['reason'] = 'INCOMPLETE_COST_RECONCILIATION'
            else:
                if any(isinstance(v, bool) or not math.isfinite(v)
                       for v in [signal['gross_return'], *values.values()]):
                    raise ValueError('Finite return-unit economic evidence required')
                if values['fees'] < 0 or values['execution_cost'] < 0:
                    raise ValueError('Cost evidence must use positive loss convention')
                residual = (values['gross_return'] - values['net_return']
                            - values['fees'] - values['execution_cost'])
                result['economic'] = dict(status='OK', qualification=account['qualification'],
                    alignment=left, signal_gross_return=signal['gross_return'], **values,
                    signal_to_account_gross_difference=signal['gross_return'] - values['gross_return'],
                    unexplained_residual=residual,
                    interpretation='COST_RECONCILIATION_NOT_SLIPPAGE_IDENTIFICATION')
    result['market_risk'] = dict(status='DATA_LIMITED' if risk is None else 'OBSERVED', evidence=risk)
    result['allocation_difference'] = dict(status='DATA_LIMITED' if allocation is None else 'OBSERVED',
                                          evidence=allocation)
    return result
