"""Offline claim cash-flow scenarios, not a price forecast or execution engine."""
from dataclasses import asdict, dataclass, replace
import heapq
import math

import numpy as np


@dataclass(frozen=True)
class Basket:
    """Frozen, explicitly enumerated scenario states; refund excludes fees."""
    leg_ids: tuple[str, ...]
    platforms: tuple[str, ...]
    prices: tuple[float, ...]
    payoffs: tuple[tuple[float, ...], ...]
    refunds: tuple[tuple[float, ...], ...]
    probabilities: tuple[float, ...]
    source: str
    evidence_level: str
    cost_samples: tuple[float, ...] = ()
    signal_cost_ceiling: float | None = None

    @classmethod
    def read(cls, data):
        if data['evidence_level'] not in ('SCENARIO', 'A', 'B', 'C'):
            raise ValueError('explicit evidence level required')
        legs = data['legs']
        states = data['states']
        basket = cls(tuple(x['id'] for x in legs), tuple(x['platform'] for x in legs),
                     tuple(float(x['price']) for x in legs),
                     tuple(tuple(float(x) for x in s['payoffs']) for s in states),
                     tuple(tuple(float(x) for x in s['refunds']) for s in states),
                     tuple(float(s['scenario_probability']) for s in states),
                     data['source'], data['evidence_level'],
                     tuple(float(v) for v in data.get('basket_cost_samples', ())),
                     float(data['signal_cost_ceiling']) if 'signal_cost_ceiling' in data else None)
        n = len(legs)
        if basket.signal_cost_ceiling is not None and (not math.isfinite(basket.signal_cost_ceiling) or basket.signal_cost_ceiling <= 0):
            raise ValueError('positive finite conditional signal cost ceiling required')
        if not n or len(set(basket.leg_ids)) != n or any(not 0 < p <= 1 for p in basket.prices):
            raise ValueError('unique nonempty legs with prices in (0,1] required')
        if not states or not math.isclose(sum(basket.probabilities), 1., abs_tol=1e-12):
            raise ValueError('state probabilities must sum to one')
        if any(p < 0 for p in basket.probabilities):
            raise ValueError('negative state probability')
        if any(not math.isfinite(x) or x <= 0 or max(basket.prices) * x / sum(basket.prices) > 1
               for x in basket.cost_samples):
            raise ValueError('basket cost samples must imply valid claim prices')
        for payout, refund in zip(basket.payoffs, basket.refunds):
            if len(payout) != n or len(refund) != n:
                raise ValueError('complete state-by-leg payoff and refund matrices required')
            if any(not 0 <= x <= 1 for x in (*payout, *refund)):
                raise ValueError('payoff/refund fractions outside [0,1]')
            if any(p + r > 1 for p, r in zip(payout, refund)):
                raise ValueError('payout plus cost refund exceeds claim unit bound')
        return basket


@dataclass(frozen=True)
class Friction:
    name: str = 'baseline'
    latency_ms: float = 0.
    jitter: float = 0.
    liquidity: float = 1.
    partial_probability: float = 0.
    settlement_delay_days: float = 0.
    abnormal_probability: float = 0.
    fx_cost: float = 0.
    mark_bias: float = 0.
    opportunity_rate: float = 1.
    shared_loading: float = .75
    settlement_loading: float = .75
    persistence: float = .7
    resolution_days: float = 2.
    fee_rate: float = .002
    reprice_per_second: float = .02
    opportunity_lifetime_ms: float = 1500.

    def __post_init__(self):
        values = asdict(self)
        if any(not math.isfinite(v) for k, v in values.items() if k != 'name'):
            raise ValueError('finite scenario parameters required')
        if any(getattr(self, k) < 0 for k in ('latency_ms', 'jitter', 'settlement_delay_days',
                                             'resolution_days', 'fee_rate', 'reprice_per_second')):
            raise ValueError('negative friction or duration')
        for k in ('liquidity', 'partial_probability', 'abnormal_probability', 'fx_cost',
                  'opportunity_rate', 'shared_loading', 'settlement_loading', 'persistence'):
            if not 0 <= getattr(self, k) <= 1:
                raise ValueError(k + ' outside [0,1]')
        if not 0 <= self.mark_bias < 1 or self.opportunity_lifetime_ms <= 0:
            raise ValueError('invalid mark bias or opportunity lifetime')


def scenarios():
    joint = Friction(name='joint', latency_ms=250, jitter=.7, liquidity=.65,
                     partial_probability=.12, settlement_delay_days=3,
                     abnormal_probability=.03, fx_cost=.01, mark_bias=.08,
                     opportunity_rate=.5)
    return [Friction(),
            Friction(name='MC-PM01', latency_ms=250, jitter=.7),
            Friction(name='MC-PM02', liquidity=.4),
            Friction(name='MC-PM03', partial_probability=.2),
            Friction(name='MC-PM04', settlement_delay_days=7, abnormal_probability=.05),
            Friction(name='MC-PM05', fx_cost=.02, mark_bias=.15, settlement_delay_days=3),
            Friction(name='MC-PM06', opportunity_rate=.15), joint,
            replace(joint, name='joint_independent', shared_loading=0),
            *[Friction(name=f'liquidity_{depth}', liquidity=depth) for depth in (.25, .5, .75)],
            *[replace(joint, name=f'latency_{ms}', latency_ms=ms, jitter=0)
              for ms in (0, 25, 100, 500, 1000, 5000)]]


def simulate(job):
    """One seeded horizon with platform cash, finite claims and settlement runoff.

    Seed identity follows research.regime_jump's [seed, global_path_id] convention.
    Shared latent stress increases delay/repricing and reduces depth/survival.
    Pending assets resolve before they pay; only paid cash can be reinvested.
    """
    basket, friction, seed, path_id, slots, spacing_days, initial_per_platform, size = job
    rng = np.random.Generator(np.random.PCG64(np.random.SeedSequence([seed, path_id])))
    n = len(basket.leg_ids)
    platforms = tuple(dict.fromkeys(basket.platforms))
    cash = dict.fromkeys(platforms, initial_per_platform)
    initial = initial_per_platform * len(platforms)
    claims = {}
    events = []
    peak = initial
    drawdown = integral = 0.
    last_time = now = 0.
    attempts = incomplete = fills = opportunities = 0
    wait_sum = max_wait = 0.
    latent = float(rng.normal())
    local_latent = rng.normal(size=4)
    event_id = 0
    terminal_committed_peak = 0.

    def observe(at):
        nonlocal last_time, integral, peak, drawdown, terminal_committed_peak
        committed = sum(c['basis'] for c in claims.values())
        integral += committed * (at - last_time)
        terminal_committed_peak = max(terminal_committed_peak, committed / initial)
        nav = sum(cash.values()) + sum(c['mark'] for c in claims.values())
        peak = max(peak, nav)
        drawdown = max(drawdown, 1 - nav / peak)
        last_time = at

    def advance(at):
        while events and events[0][0] <= at:
            when, kind, key = heapq.heappop(events)
            observe(when)
            claim = claims[key]
            if kind == 0:
                claim['mark'] = claim['payout']
            else:
                cash[claim['platform']] += claim['payout'] * (1 - friction.fx_cost)
                del claims[key]
            observe(when)
        observe(at)

    for slot in range(slots):
        now = slot * spacing_days
        advance(now)
        latent = (friction.persistence * latent
                  + math.sqrt(1 - friction.persistence ** 2) * rng.normal())
        shared = friction.shared_loading * latent
        local_latent = (friction.persistence * local_latent
                        + math.sqrt(1 - friction.persistence ** 2) * rng.normal(size=4))
        local = math.sqrt(1 - friction.shared_loading ** 2) * local_latent
        delay_z, depth_z, quote_z, survival_z = shared + local
        # A common uniform outcome stream keeps scenario contrasts paired by path.
        opportunity_u, survival_u, state_u, abnormal_u = rng.random(4)
        base_prices = np.array(basket.prices)
        if basket.cost_samples:
            base_prices *= basket.cost_samples[int(rng.integers(len(basket.cost_samples)))] / sum(basket.prices)
        leg_u = rng.random(n)
        fractions = rng.random(n)
        if opportunity_u > friction.opportunity_rate:
            continue
        if (basket.signal_cost_ceiling is not None
                and base_prices.sum() * (1 + friction.fee_rate) >= basket.signal_cost_ceiling):
            continue
        opportunities += 1
        delay = friction.latency_ms * math.exp(friction.jitter * delay_z)
        survival = math.exp(-delay / friction.opportunity_lifetime_ms
                            * math.exp(.3 * survival_z))
        if survival_u > survival:
            continue
        attempts += 1
        depth = min(1., friction.liquidity * math.exp(-.35 * depth_z)) if friction.liquidity < 1 else 1.
        quantity = np.full(n, size * depth)
        quantity *= np.where(leg_u < friction.partial_probability, fractions, 1.)
        prices = np.minimum(1., base_prices
                            + friction.reprice_per_second * delay / 1000 * math.exp(.25 * quote_z))
        for platform in platforms:
            indices = [i for i, p in enumerate(basket.platforms) if p == platform]
            spend = sum(quantity[i] * prices[i] * (1 + friction.fee_rate) for i in indices)
            if spend > cash[platform]:
                quantity[indices] *= cash[platform] / spend
        incomplete += int(np.any(quantity > 0) and np.ptp(quantity) > size * 1e-10)
        state = min(int(np.searchsorted(np.cumsum(basket.probabilities), state_u)), len(basket.payoffs) - 1)
        # Last input state explicitly defines abnormal/refund semantics; no inferred 0/1 payout.
        if abnormal_u < friction.abnormal_probability:
            state = len(basket.payoffs) - 1
        resolve_at = now + friction.resolution_days
        wait = friction.resolution_days + friction.settlement_delay_days * math.exp(.3 * (friction.settlement_loading * latent))
        pay_at = now + wait
        for i, q in enumerate(quantity):
            if q <= 0:
                continue
            fills += 1
            cost = float(q * prices[i] * (1 + friction.fee_rate))
            cash[basket.platforms[i]] -= cost
            payout = float(q * (basket.payoffs[state][i] + basket.refunds[state][i] * prices[i]))
            claims[event_id] = dict(platform=basket.platforms[i], basis=cost,
                                    mark=float(q * prices[i] * (1 - friction.mark_bias)), payout=payout)
            heapq.heappush(events, (resolve_at, 0, event_id))
            heapq.heappush(events, (pay_at, 1, event_id))
            event_id += 1
            wait_sum += wait
            max_wait = max(max_wait, wait)
        observe(now)
    advance(max(now, max((e[0] for e in events), default=now)))
    return dict(path_id=path_id, seed=seed, terminal_return=sum(cash.values()) / initial - 1,
                maximum_drawdown=drawdown, utilization=integral / (last_time * initial) if last_time else 0.,
                peak_utilization=terminal_committed_peak, opportunities=opportunities,
                attempts=attempts, incomplete=incomplete, filled_legs=fills,
                settlement_wait_days=wait_sum / fills if fills else None,
                maximum_settlement_wait_days=max_wait, duration_days=last_time)
