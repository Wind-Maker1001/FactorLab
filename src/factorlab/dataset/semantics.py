"""Identity-bound source-field declarations for model datasets."""
from dataclasses import dataclass

from factorlab.errors import ConfigurationError


@dataclass(frozen=True)
class FieldSemantics:
    """A provider declaration, not an inferred equivalence or admission claim.

    VWAP provenance must identify the actual traded-price aggregation. A ratio
    declaration additionally pins matching volume/amount scope and units.
    """

    field: str
    price_basis: str
    unit: str
    statistical_scope: str
    source: str
    available_at: str
    missing_policy: str
    vwap_method: str | None = None
    volume_unit: str | None = None
    amount_unit: str | None = None

    def __post_init__(self):
        for name in ("field", "price_basis", "unit", "statistical_scope", "source",
                     "available_at", "missing_policy"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ConfigurationError("Explicit field semantics required: " + name)
        if self.field.lower() == "vwap":
            if self.vwap_method not in {"PROVIDER_TRADED_VWAP", "VERIFIED_AMOUNT_VOLUME"}:
                raise ConfigurationError("True VWAP provenance required; proxies are not VWAP")
            if self.vwap_method == "VERIFIED_AMOUNT_VOLUME" and not (
                    self.volume_unit and self.amount_unit):
                raise ConfigurationError("Verified VWAP ratio requires amount and volume units")
