"""Bounded event entitlements on immutable saved execution paths, not total return."""
from decimal import Decimal

import numpy as np
import pandas as pd

from factorlab.errors import SchemaError


def candidate_entitlements(nav, events, *, symbol):
    """Measure record-close gross rights only; do not post unverified payments.

    Partial event evidence cannot authorize the complete dividend ledger. This
    adapter deliberately has no cash lifecycle or reinvestment implementation.
    """
    dates = pd.DatetimeIndex(nav.date)
    if dates.has_duplicates or not dates.is_monotonic_increasing:
        raise SchemaError("unique ordered close holdings required")
    if not nav.symbol.eq(symbol).all():
        raise SchemaError("declared security path required")
    quantities = pd.to_numeric(nav.shares)
    if not np.isfinite(quantities).all() or (quantities < 0).any() or (quantities % 1 != 0).any():
        raise SchemaError("nonnegative integer holdings required")
    ids = [event["event_id"] for event in events]
    if len(set(ids)) != len(ids):
        raise SchemaError("resolve duplicate/revised events explicitly")
    rows = []
    for event in events:
        if event["event_type"] != "CASH_DIVIDEND":
            raise SchemaError("unsupported share-change event; total return blocked")
        record, ex = pd.Timestamp(event["record_date"]), pd.Timestamp(event["ex_date"])
        if not record < ex or record not in dates or ex not in dates:
            raise SchemaError("observed record/ex dates and ordered lifecycle required")
        cash = Decimal(event["cash_per_share"])
        if not cash.is_finite() or cash < 0:
            raise SchemaError("finite nonnegative gross dividend required")
        shares = int(quantities.iloc[dates.get_loc(record)])
        rows.append(dict(event_id=event["event_id"], record_date=event["record_date"],
            ex_date=event["ex_date"], scheduled_pay_date=event["scheduled_pay_date"],
            eligible_shares=shares, cash_per_share=str(cash), gross_entitlement=str(cash * shares),
            basis="BOUNDED_VERIFIED_EVENT_TERMS_ON_SAVED_RECORD_CLOSE_HOLDINGS",
            actual_received=None, tax=None, share_adjustment=None,
            payment_status="ACCOUNT_RECEIPT_UNVERIFIED", tax_status="ACCOUNT_TAX_CONTRACT_UNKNOWN"))
    return rows




