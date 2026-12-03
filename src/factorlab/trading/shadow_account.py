"""Incremental signed-equity research accounts, isolated from broker inventory."""
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

import numpy as np

from .contracts import Side
from .portfolio_accounting import OwnedPosition, account_fill


@dataclass(frozen=True)
class ShadowPolicy:
    fee: float = .001
    slip: float = .0005
    finance: float = .06
    stock_borrow: float = .03
    qqq_borrow: float = .01
    fill_gross: float = 1.85
    fill_effective: float = 2.10
    maintenance: float = .35
    leveraged_symbol: str = 'TQQQ'


@dataclass
class ShadowAccount:
    """Serializable account projection; one shared transition rule serves all sleeves."""
    symbols: tuple[str, ...]
    cash: float = 300000.
    nav: float = 300000.
    peak: float = 300000.
    quantities: dict[str, float] = field(default_factory=dict)
    basis: dict[str, str] = field(default_factory=dict)
    previous_day: str | None = None
    margin_call: bool = False

    def _admissible(self, quantities, cash, opening, policy):
        values = quantities * opening
        equity = cash + values.sum()
        gross = np.abs(values).sum()
        effective = gross + 2 * abs(values[self.symbols.index(policy.leveraged_symbol)])
        return equity > 0 and gross <= policy.fill_gross * equity and effective <= policy.fill_effective * equity

    def session(self, day, previous, opening, close, orders, policy):
        """Settle a completed session using ordered signed adjusted-share deltas.

        Orders are generated from the preceding signal snapshot by the common
        target conversion contract, including its no-trade band and volume cap.
        """
        if self.previous_day is not None and day <= self.previous_day:
            raise ValueError('shadow settlement dates must increase')
        old = np.array([self.quantities.get(s, 0.) for s in self.symbols])
        prev, op, cl = [np.array([panel[s] for s in self.symbols], dtype=float)
                        for panel in (previous, opening, close)]
        held = old != 0
        if np.any(held & (~np.isfinite(prev) | ~np.isfinite(op) | ~np.isfinite(cl) | (op <= 0) | (cl <= 0))):
            raise ValueError('held quote missing')
        elapsed = 0 if self.previous_day is None else (date.fromisoformat(day) - date.fromisoformat(self.previous_day)).days
        short = np.maximum(-old * np.nan_to_num(prev, nan=0.), 0.)
        debt = max(0., short.sum() - self.cash)
        financing = debt * policy.finance * elapsed / 365
        borrow = sum(short[i] * (policy.qqq_borrow if s == 'QQQ' else policy.stock_borrow)
                     for i, s in enumerate(self.symbols)) * elapsed / 365
        cash = self.cash - financing - borrow
        quantities = old.copy()
        reductions, expansions = [], []
        for symbol, signed in orders:
            k = self.symbols.index(symbol)
            if not np.isfinite(op[k]) or op[k] <= 0:
                continue
            reduction = np.sign(signed) * min(abs(signed), abs(old[k])) if signed * old[k] < 0 else 0.
            if reduction:
                reductions.append((k, reduction))
            if abs(signed - reduction) > 1e-8:
                expansions.append((k, signed - reduction))
        fills = []
        basis = dict(self.basis)
        for opening_leg, legs in ((False, reductions), (True, expansions)):
            for k, signed in legs:
                if abs(signed) <= 1e-12:
                    continue
                price = op[k] * (1 + np.sign(signed) * policy.slip)
                def cash_change(size):
                    return -size * price - abs(size) * price * policy.fee
                if opening_leg:
                    proposal = quantities.copy()
                    proposal[k] += signed
                    if not self._admissible(proposal, cash + cash_change(signed), np.nan_to_num(op, nan=0.), policy):
                        lo, hi = 0., 1.
                        for _ in range(38):
                            mid = (lo + hi) / 2
                            proposal[k] = quantities[k] + signed * mid
                            if self._admissible(proposal, cash + cash_change(signed * mid), np.nan_to_num(op, nan=0.), policy):
                                lo = mid
                            else:
                                hi = mid
                        signed *= lo
                if abs(signed) <= 1e-8:
                    continue
                symbol = self.symbols[k]
                turnover = abs(signed) * price
                fee = turnover * policy.fee
                owned, _ = account_fill(
                    OwnedPosition(Decimal(str(quantities[k])), Decimal(basis.get(symbol, '0'))),
                    Side.BUY if signed > 0 else Side.SELL, Decimal(str(abs(signed))),
                    Decimal(str(turnover)), Decimal(str(fee)), fees_in_basis=False)
                basis[symbol] = str(owned.cost_basis)
                before = quantities[k]
                quantities[k] += signed
                if abs(quantities[k]) < 1e-10:
                    quantities[k] = 0.
                    basis[symbol] = '0'
                cash += cash_change(signed)
                effect = ('buy_long' if signed > 0 else 'open_short') if opening_leg else ('cover_short' if signed > 0 else 'sell_long')
                fills.append(dict(ticker=symbol, qty=float(signed), prior_quantity=float(before),
                                  quantity_after=float(quantities[k]), effect=effect,
                                  raw_open=float(op[k]), price=float(price), turnover=float(turnover),
                                  fee=float(fee), slippage=float(abs(signed) * abs(price - op[k]))))
        if np.any((quantities != 0) & (~np.isfinite(cl) | (cl <= 0))):
            raise ValueError('fill without close')
        values = quantities * np.nan_to_num(cl, nan=0.)
        nav = float(cash + values.sum())
        if nav <= 0:
            raise ValueError('insolvent shadow account')
        gross = np.abs(values).sum()
        effective = gross + 2 * abs(values[self.symbols.index(policy.leveraged_symbol)])
        result = dict(date=day, nav=nav, cash=float(cash), net_daily=nav / self.nav - 1,
                      financing=float(financing), borrow=float(borrow), margin_call=self.margin_call,
                      fee=sum(fill['fee'] for fill in fills), slippage=sum(fill['slippage'] for fill in fills),
                      long=float(values.clip(min=0).sum() / nav),
                      short=float(np.maximum(-values, 0).sum() / nav), net=float(values.sum() / nav),
                      debit=float(max(0., np.maximum(-values, 0).sum() - cash)),
                      gross=float(gross / nav), effective_gross=float(effective / nav), fills=fills)
        self.cash, self.nav, self.peak = float(cash), nav, max(self.peak, nav)
        self.quantities = dict(zip(self.symbols, quantities.tolist()))
        self.basis, self.previous_day = basis, day
        self.margin_call = bool(policy.maintenance * effective > nav)
        return result
