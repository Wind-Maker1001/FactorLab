"""Draft Yahoo standard-factor support and numerical differential; not admission."""
from dataclasses import asdict

from .diagnostics import differential

from factorlab.dataset.semantics import FieldSemantics
from factorlab.factors.standard import catalog
from factorlab.models.factory import FeatureRequirement

AUDIT_VERSION = "yahoo-standard-audit-v1"
SUBSETS = {"Alpha158157": "Alpha158", "Alpha360300": "Alpha360"}


def definitions(subset):
    """Exclude every feature transitively depending on unavailable traded VWAP."""
    return tuple(d for d in catalog(SUBSETS[subset]) if "vwap" not in d.input_fields)


def requirement(subset, *, sequence_length=1):
    selected = definitions(subset)
    return FeatureRequirement(
        tuple(d.name for d in selected), "train_mean", "reject", True,
        frequency="day", market="US", price_basis="YAHOO_ADJUSTED_RETRIEVAL_VINTAGE",
        max_lookback=max(d.lookback for d in selected),
        representation="tabular" if sequence_length == 1 else "sequence",
        sequence_length=sequence_length,
    )


def support_metadata(subset):
    selected = definitions(subset)
    fields = [FieldSemantics(
        field=field,
        price_basis="quoted_volume_unchanged_adjustment_basis_unverified" if field == "volume" else "adjclose/close adjusted OHLC",
        unit="quoted shares" if field == "volume" else "USD",
        statistical_scope="Yahoo daily bars",
        source="Yahoo chart raw JSON and source.json retrieval receipt",
        available_at="retrieval vintage; historical point-in-time availability unresolved",
        missing_policy="shared SPY calendar; no fill; nonfinite retained",
    ) for field in ("open", "high", "low", "close", "volume")]
    return {
        "schema": AUDIT_VERSION, "status": "DRAFT", "subset": subset,
        "catalog": SUBSETS[subset], "computationally_available": len(selected),
        "candidate_frozen": False,
        "unknowns": ["Quoted volume unchanged alongside adjusted OHLC; economic comparability unresolved",
                     "Adjusted price retrieval vintage is not point-in-time",
                     "Convenience US23 universe is not point-in-time"],
        "fields": [asdict(f) for f in fields],
        "preprocessing": {"new": "TrainFittedPreprocessor: finite train mean and population std; sealed state",
                          "old": "Legacy model factory uses train_median; not interchangeable",
                          "fit": "Explicit training keys, dataset identity, decision cutoff and mature labels required; not fitted by audit",
                          "future_sequence": "HistorySampler: explicit calendar, no fill, FINITE_AVAILABLE masks before preprocessing"},
        "features": [{"name": d.name, "expression": d.expression,
                      "input_fields": list(d.input_fields), "lookback": d.lookback,
                      "semantics_version": d.semantics_version,
                      "support": "COMPUTATIONAL_ONLY_VOLUME_UNRESOLVED" if "volume" in d.input_fields else "COMPUTATIONAL_ONLY_NON_PIT_PRICE"}
                     for d in selected],
        "excluded": [d.name for d in catalog(SUBSETS[subset]) if "vwap" in d.input_fields],
        "requirement": asdict(requirement(subset)),
    }

