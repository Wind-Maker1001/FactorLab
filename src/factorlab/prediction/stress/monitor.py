"""Lightweight frozen-relation monitor for isolated research, not trade decisions."""
from array import array
from dataclasses import dataclass
import math


class LatencyHistogram:
    """Bounded log histogram; reported quantiles are bucket upper bounds (<=1.1% width)."""
    def __init__(self):
        self.bins = array('Q', [0]) * 4096
        self.n = 0
        self.maximum = 0

    def add(self, ns):
        index = int(math.log2(max(1, ns)) * 64)
        self.bins[index] += 1
        self.n += 1
        self.maximum = max(self.maximum, ns)

    def report(self):
        result = dict(n=self.n, maximum_ms=self.maximum / 1e6,
                      quantile_method='log2 histogram bucket upper bound; <=1.1% relative bucket width')
        for q in (.5, .95, .99):
            target = math.ceil(q * self.n)
            count = 0
            value = None
            if self.n:
                for i, frequency in enumerate(self.bins):
                    count += frequency
                    if count >= target:
                        value = 2 ** ((i + 1) / 64) / 1e6
                        break
            result[f'p{int(q * 100)}_ms'] = value
        return result


@dataclass(frozen=True, slots=True)
class Relation:
    """A frozen feasible-state matrix; proofs and semantic confirmation are upstream."""
    legs: tuple[int, ...]
    quantities: tuple[float, ...]
    payoffs: tuple[tuple[float, ...], ...]
    refunds: tuple[tuple[float, ...], ...]

    def edge(self, prices):
        cost = sum(q * prices[leg] for leg, q in zip(self.legs, self.quantities))
        payout = min(sum(q * (p + r * prices[leg]) for leg, q, p, r in
                         zip(self.legs, self.quantities, payout, refund))
                     for payout, refund in zip(self.payoffs, self.refunds))
        return payout - cost


class Monitor:
    def __init__(self, contracts, relations, *, incremental=True):
        self.contracts = contracts
        self.relations = relations
        self.incremental = incremental
        self.books = [{'ask': {4600: 100., 4700: 100., 4800: 100., 4900: 100.},
                       'bid': {4400: 100., 4300: 100., 4200: 100., 4100: 100.}}
                      for _ in range(contracts)]
        self.prices = [.46] * contracts
        self.index = [[] for _ in range(contracts)]
        for i, relation in enumerate(relations):
            for leg in relation.legs:
                self.index[leg].append(i)
        self.edges = [r.edge(self.prices) for r in relations]
        self.recomputed = 0

    def update(self, message):
        """Normalized absolute-size level delta; zero deletes, tick size is 1e-4."""
        contract, side, price, quantity = (message[k] for k in ('contract', 'side', 'price', 'quantity'))
        if not 0 <= contract < self.contracts or side not in ('ask', 'bid'):
            raise ValueError('unknown contract or side')
        if not 0 < price <= 10000 or quantity < 0:
            raise ValueError('invalid tick price or absolute level quantity')
        levels = self.books[contract][side]
        if quantity:
            levels[price] = quantity
        else:
            levels.pop(price, None)
        if side == 'bid':
            return ()
        best = min(levels) / 10000 if levels else None
        if self.prices[contract] == best:
            return ()
        self.prices[contract] = best
        return self.index[contract] if self.incremental else range(len(self.relations))

    def compute(self, affected):
        for i in affected:
            relation = self.relations[i]
            self.edges[i] = (relation.edge(self.prices)
                             if all(self.prices[leg] is not None for leg in relation.legs) else None)
            self.recomputed += 1


def synthetic_relations(contracts, degree, matrix):
    """Replicate a frozen PM-02 two-leg matrix, not its proof or LP solver."""
    if matrix['schema_version'] != 1 or not matrix['complete'] or len(matrix['legs']) != 2:
        raise ValueError('complete schema-v1 two-leg benchmark template required')
    payoffs = tuple(tuple(float(v) for v in row) for row in matrix['payoffs'])
    refunds = tuple(tuple(float(v) for v in row) for row in matrix['refund_cost_fraction'])
    if not payoffs or len(payoffs) != len(refunds) or len(payoffs) != len(matrix['states']):
        raise ValueError('matrix row mismatch')
    if any(len(row) != 2 or any(not math.isfinite(v) or v < 0 for v in row) for row in (*payoffs, *refunds)):
        raise ValueError('invalid matrix values')
    if any(v > 1 for row in refunds for v in row):
        raise ValueError('invalid cost-refund fraction')
    return [Relation((i, (i + offset) % contracts), (1., 1.), payoffs, refunds)
            for i in range(contracts) for offset in range(1, degree + 1)]
