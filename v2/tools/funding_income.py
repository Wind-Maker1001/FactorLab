"""Convert injected USD-M income pages for funding_attribution.attribute."""
from decimal import Decimal, InvalidOperation


def _id(value):
    if type(value) is int and value > 0:
        return str(value)
    if isinstance(value, str) and 0 < len(value) <= 128 and value.strip() == value:
        return value
    raise ValueError('invalid income tranId')


def convert(account, symbol, pages, *, start_ms, end_ms, coverage=None):
    """Consume one account's symbol-filtered FUNDING_FEE pages, inclusive UTC ms.

    Coverage requires source window evidence bound to the account plus an independent
    tran_ids inventory for the requested symbol and interval, not IDs from these pages.
    It says nothing about fill coverage or execution order.
    """
    if (not all(isinstance(x, str) and x.strip() for x in (account, symbol))
            or type(start_ms) is not int or type(end_ms) is not int or not 0 <= start_ms <= end_ms):
        raise ValueError('invalid income scope')
    seen = {}
    for page in pages:
        for r in page:
            t = r.get('time')
            if (r.get('incomeType') != 'FUNDING_FEE' or r.get('symbol') != symbol
                    or r.get('account', account) != account or r.get('asset') != 'USDT'
                    or type(t) is not int or not start_ms <= t <= end_ms):
                raise ValueError('income outside requested scope')
            key = _id(r.get('tranId'))
            trade = r.get('tradeId')
            if trade is not None and type(trade) not in (str, int):
                raise ValueError('invalid income tradeId')
            raw = r.get('income')
            if type(raw) not in (str, int, Decimal):
                raise ValueError('exact income required')
            try:
                amount = Decimal(raw)
            except InvalidOperation as exc:
                raise ValueError('invalid income') from exc
            if not amount.is_finite():
                raise ValueError('invalid income')
            if key in seen:
                time, previous = seen[key]
                if t != time or previous != amount:
                    raise ValueError('conflicting funding income identity')
                if previous.as_tuple().exponent <= amount.as_tuple().exponent:
                    continue
            seen[key] = t, amount
    payments = [dict(account=account, symbol=symbol, asset='USDT', time=t,
                     id='funding:FUNDING_FEE:'+key, amount=str(amount))
                for key, (t, amount) in sorted(seen.items(), key=lambda item: (item[1][0], item[0]))]
    c = coverage or {}
    lo, hi = c.get('covered_from_ms'), c.get('covered_through_ms')
    window = (c.get('account') == account and c.get('symbol') == symbol
              and c.get('scope') == 'FUNDING_FEE' and c.get('complete') is True
              and type(lo) is int and type(hi) is int and 0 <= lo <= start_ms <= end_ms <= hi)
    ids = c.get('tran_ids')
    if not window:
        evidence = dict(complete=False, reason='unverified source window')
    elif not isinstance(ids, (list, tuple)):
        evidence = dict(complete=False, reason='unverified export membership')
    else:
        expected = {_id(k) for k in ids}
        evidence = dict(complete=expected == seen.keys(), missing=sorted(expected-seen.keys()),
                        extra=sorted(seen.keys()-expected))
    return dict(payments=payments, coverage=evidence)
