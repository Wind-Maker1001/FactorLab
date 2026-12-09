"""Explicit regression-only evidence grants; never runtime policy defaults."""
from factorlab.data.market_evidence_sidecar import EvidenceScope
SUSPENSION_DATES = ("2051-04-26", "2051-04-27", "2051-04-28", "2051-05-04")
ALLOWED = frozenset(
    [("009992.SZ", d, f) for d in SUSPENSION_DATES
     for f in ("suspension_confirmed", "valuation_mark")]
    + [("009991.SZ", "2051-05-08", f)
       for f in ("is_st", "trading_observed", "execution_price_available")]
    + [("009991.SZ", "2051-05-04", "valuation_mark")]
)
# Exact source sessions, not a calendar range or a vendor-wide status mapping.
SCOPED_SUSPENSIONS = {
    "009993.SZ": ("2053-09-24", "2053-09-25", "2053-10-17", (
        "2053-09-25", "2053-09-26", "2053-09-29", "2053-09-30", "2053-10-09",
        "2053-10-10", "2053-10-13", "2053-10-14", "2053-10-15", "2053-10-16")),
    "609994.SH": ("2053-03-14", "2053-03-17", "2053-03-31", (
        "2053-03-17", "2053-03-18", "2053-03-19", "2053-03-20", "2053-03-21",
        "2053-03-24", "2053-03-25", "2053-03-26", "2053-03-27", "2053-03-28")),
    "609995.SH": ("2054-01-12", "2054-01-13", "2054-01-23", (
        "2054-01-13", "2054-01-14", "2054-01-15", "2054-01-16",
        "2054-01-19", "2054-01-20", "2054-01-21", "2054-01-22")),
}
ALLOWED = ALLOWED | frozenset((security, day, "valuation_mark")
    for security, (_, _, _, days) in SCOPED_SUSPENSIONS.items() for day in days)
OBSERVATION_DATES = {"009992.SZ": "2051-04-25", "009991.SZ": "2051-04-28",
                     **{security: window[0] for security, window in SCOPED_SUSPENSIONS.items()}}

# The 2051-36 designation took effect on May 5. This grant covers only
# the continuation after D04 and ends before the May 19 suspension.
ST_EXECUTION_SECURITY = "009991.SZ"
ST_EXECUTION_DATES = ("2051-05-15", "2051-05-16", "2051-05-17", "2051-05-18")
ST_EXECUTION_NOTICE_SHA256 = "197ce9a51bcc1879dc81f5c5e4d871ceeef0f00259b242e5adc90f88d114f611"
ST_EXECUTION_PUBLICATION_DATE = "2051-04-29"
ST_EXECUTION_KNOWN = "EXECUTION_TIME_STATE_KNOWN"
_EXECUTION_ST_KEYS = frozenset((ST_EXECUTION_SECURITY, day, "is_st") for day in ST_EXECUTION_DATES)
BOUNDED_ST_DATES = (
    '2051-05-22', '2051-05-23', '2051-05-24', '2051-05-25', '2051-05-26',
    '2051-05-29', '2051-05-30', '2051-05-31', '2051-06-01', '2051-06-02',
    '2051-06-05', '2051-06-06', '2051-06-07', '2051-06-08', '2051-06-09',
    '2051-06-12', '2051-06-13', '2051-06-14',
)
BOUNDED_SUSPENSION_SHA256 = '4cbad5f0433e81dfcabafab294d1a7a7879ff8f3b2d7d665a64b6808a0d14574'
_BOUNDED_ST_KEYS = frozenset((ST_EXECUTION_SECURITY, day, 'is_st') for day in BOUNDED_ST_DATES)
_CANDIDATE_KEYS = ALLOWED | _EXECUTION_ST_KEYS | _BOUNDED_ST_KEYS

SCOPE = EvidenceScope(ALLOWED, SCOPED_SUSPENSIONS, OBSERVATION_DATES,
    ST_EXECUTION_SECURITY, ST_EXECUTION_NOTICE_SHA256, ST_EXECUTION_PUBLICATION_DATE,
    _EXECUTION_ST_KEYS, _BOUNDED_ST_KEYS, _CANDIDATE_KEYS, BOUNDED_SUSPENSION_SHA256,
    '2051-05-19', '2051-06-15', '2051-05-19T23:59:59.999999+08:00',
    '2051-05-05T15:00:00+08:00', ('009991.SZ', '2051-05-04', 'valuation_mark'),
    ('2051-05-04', '2051-05-05'))
