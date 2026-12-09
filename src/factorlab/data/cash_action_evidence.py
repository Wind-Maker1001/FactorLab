from __future__ import annotations
from decimal import Decimal, localcontext

def cash_candidates(previous: str, cash: str) -> dict[str, str]:
    """Candidate relationships, not a vendor algorithm contract."""
    with localcontext() as ctx:
        ctx.prec = 40
        p, d = Decimal(previous), Decimal(cash)
        q = (p - d) / p
        return {'ex_reference': str(p - d), 'forward': str(q),
                'backward': str(1 / q)}
