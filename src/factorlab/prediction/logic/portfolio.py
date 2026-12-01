"""Bounded continuous maximin research model, without execution assumptions."""
from decimal import Decimal
from .payoffs import decimal, resolved_payoffs, evaluate_portfolio


def optimize_portfolio(matrix, entry_costs, *, budget, maximum_quantities,
                       minimum_quantities=None, quantity_constraints=(), tolerance='0.0000001'):
    import numpy as np
    from scipy.optimize import linprog
    costs, rows = resolved_payoffs(matrix, entry_costs)
    n = len(costs)
    budget, tolerance = decimal(budget), decimal(tolerance)
    maxima = tuple(decimal(x) for x in maximum_quantities)
    minima = tuple(decimal(x) for x in (minimum_quantities if minimum_quantities is not None else [0]*n))
    if budget < 0 or tolerance <= 0 or len(maxima) != n or len(minima) != n:
        raise ValueError('invalid budget, tolerance or quantity dimensions')
    if any(lo < 0 or hi < lo for lo, hi in zip(minima, maxima)):
        raise ValueError('quantity bounds require 0 <= minimum <= maximum')
    constraints = [(tuple(costs), budget)]
    for item in quantity_constraints:
        coefficients = tuple(decimal(x) for x in item['coefficients'])
        if len(coefficients) != n:
            raise ValueError('quantity constraint dimension mismatch')
        constraints.append((coefficients, decimal(item['upper_bound'])))
    a = [[float(c-p) for c, p in zip(costs, row)] + [1.] for row in rows]
    b = [0.]*len(rows)
    for coefficients, upper in constraints:
        a.append([float(x) for x in coefficients] + [0.])
        b.append(float(upper))
    objective = [0.]*n + [-1.]
    result = linprog(objective, A_ub=np.array(a), b_ub=np.array(b),
                     bounds=[(float(lo), float(hi)) for lo, hi in zip(minima, maxima)] + [(None, None)],
                     method='highs')
    status = {0: 'OPTIMAL', 1: 'LIMIT', 2: 'INFEASIBLE', 3: 'UNBOUNDED', 4: 'NUMERICAL_FAILURE'}[result.status]
    metadata = dict(status=status, budget=str(budget), maximum_quantities=[str(x) for x in maxima],
                    minimum_quantities=[str(x) for x in minima], tolerance=str(tolerance), message=result.message)
    if not result.success:
        return metadata
    quantities = tuple(Decimal(str(x)) for x in result.x[:n])
    evaluation = evaluate_portfolio(matrix, entry_costs, quantities)
    violations = [abs(Decimal(str(result.x[-1])) - Decimal(evaluation['minimum_profit'])) > tolerance]
    violations.extend(q < lo-tolerance or q > hi+tolerance for q, lo, hi in zip(quantities, minima, maxima))
    violations.extend(sum((c*q for c, q in zip(coefficients, quantities)), Decimal(0)) > upper+tolerance
                      for coefficients, upper in constraints)
    if any(violations):
        return dict(metadata, status='NUMERICAL_FAILURE', reason='independent decimal verification failed')
    return dict(metadata, quantities=[str(x) for x in quantities], **evaluation,
                positive_theoretical_profit=Decimal(evaluation['minimum_profit']) > tolerance)
