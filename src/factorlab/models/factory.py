"""Explicit, immutable specifications for construction of the four legacy models.

This module constructs original model classes. It has no data, training,
selection, persistence, plugin discovery, or financial admission responsibilities.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from collections import OrderedDict, UserDict, defaultdict
from dataclasses import dataclass, field, replace
from inspect import Parameter, signature
from math import isfinite
from numbers import Real
from types import MappingProxyType

import numpy as np

from factorlab.compute import ComputeConfig

from .base import ModelInputError, ResearchModel
from .factor_score import FactorScoreModel
from .lightgbm import LightGBMResearchModel
from .ridge import RidgeResearchModel
from .xgboost import XGBoostResearchModel


class InvalidModelSpec(ModelInputError):
    """Invalid configuration at the new factory boundary."""


class UnknownModelVersion(InvalidModelSpec):
    """No explicitly registered model identity and implementation version."""


ALIASES = MappingProxyType({
    "FactorScore": "factor_score", "Ridge": "ridge",
    "LightGBM": "lightgbm", "XGBoost": "xgboost",
})
PROFILES = frozenset({"legacy_csi500_v1", "cross_market_fixed_v1", "research_v2"})


def _text(value: object, name: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise InvalidModelSpec(name + " must be a non-empty string")


def _numeric(value: object) -> bool:
    try:
        return not isinstance(value, bool) and isinstance(value, Real) and isfinite(value)
    except (OverflowError, TypeError, ValueError):
        return False


def _snapshot(mapping: Mapping, depth: int = 0) -> Mapping:
    if not isinstance(mapping, Mapping) or depth > 1:
        raise InvalidModelSpec("parameters must be a mapping with scalar values or weights")
    result = {}
    for key, value in mapping.items():
        _text(key, "parameter name")
        if key in result:
            raise InvalidModelSpec("duplicate mapping key: " + key)
        if isinstance(value, Mapping):
            value = _snapshot(value, depth + 1)
        elif isinstance(value, (tuple, list)):
            if key != "hidden_layers" or not value or not all(type(item) is int and item > 0 for item in value):
                raise InvalidModelSpec("Layer widths must be positive integers")
            value = tuple(value)
        elif not isinstance(value, (str, Real, bool, type(None))):
            raise InvalidModelSpec("unsupported parameter value: " + key)
        result[key] = value
    return MappingProxyType(result)


@dataclass(frozen=True)
class FeatureRef:
    column: str
    factor_id: str
    version: str
    definition_hash: str

    def __post_init__(self) -> None:
        for name in ("column", "factor_id", "version", "definition_hash"):
            _text(getattr(self, name), name)

    @classmethod
    def legacy(cls, column: str) -> FeatureRef:
        """A compatibility label only; UNVERIFIED is not a definition digest."""
        return cls(column, column, "legacy-v1", "UNVERIFIED")


@dataclass(frozen=True)
class ModelSpec:
    model_id: str
    implementation_version: str
    parameters: Mapping[str, object]
    features: tuple[FeatureRef, ...]
    seed: int | None
    threads: int
    profile_id: str

    def __post_init__(self) -> None:
        for name in ("model_id", "implementation_version", "profile_id"):
            _text(getattr(self, name), name)
        object.__setattr__(self, "parameters", _snapshot(self.parameters))
        if not isinstance(self.features, (tuple, list)):
            raise InvalidModelSpec("features must be an ordered sequence of FeatureRef")
        features = tuple(self.features)
        if not features or any(type(ref) is not FeatureRef for ref in features):
            raise InvalidModelSpec("features must contain FeatureRef values")
        if len({ref.column for ref in features}) != len(features):
            raise InvalidModelSpec("duplicate feature columns")
        object.__setattr__(self, "features", features)

    def __reduce__(self):
        parameters = {key: dict(value) if isinstance(value, Mapping) else value
                      for key, value in self.parameters.items()}
        return (type(self), (self.model_id, self.implementation_version, parameters,
                            self.features, self.seed, self.threads, self.profile_id))


@dataclass(frozen=True)
class ModelCapabilities:
    same_environment_repeatable: bool = True
    supports_partial_fit: bool = False
    input_representation: str = "tabular"
    supports_sample_weight: bool = False
    supports_validation: bool = False
    supports_early_stopping: bool = False
    supported_losses: tuple[str, ...] = ("mse",)
    prediction_kind: str = "score"


@dataclass(frozen=True)
class FeatureRequirement:
    ordered_columns: tuple[str, ...]
    nan_policy: str
    all_missing_training_column: str
    target_required: bool
    dtype: str = "float64"
    supports_partial_fit: bool = False
    # These are bound by future training services, never guessed by construction.
    frequency: str | None = None
    market: str | None = None
    price_basis: str | None = None
    max_lookback: int | None = None
    target_id: str | None = None
    representation: str = "tabular"
    sequence_length: int = 1
    calendar_id: str | None = None
    mask_policy: str = "FINITE_AVAILABLE"
    history_policy: str = "EXPLICIT_CALENDAR_NO_FILL"
    availability_column: str | None = None

    def __post_init__(self) -> None:
        columns = tuple(self.ordered_columns)
        if not columns or len(set(columns)) != len(columns):
            raise InvalidModelSpec("Unique nonempty ordered feature columns required")
        for column in columns:
            _text(column, "feature column")
        object.__setattr__(self, "ordered_columns", columns)
        if self.representation not in {"tabular", "sequence"}:
            raise InvalidModelSpec("Input representation must be tabular or sequence")
        if type(self.sequence_length) is not int or self.sequence_length < 1:
            raise InvalidModelSpec("Positive integer sequence length required")
        if self.representation == "tabular" and self.sequence_length != 1:
            raise InvalidModelSpec("Tabular inputs have no history axis")
        if self.dtype not in {"float32", "float64"}:
            raise InvalidModelSpec("Model inputs require float32 or float64")
        if self.mask_policy != "FINITE_AVAILABLE" or self.history_policy != "EXPLICIT_CALENDAR_NO_FILL":
            raise InvalidModelSpec("Unsupported mask or history policy")

    @property
    def axes(self) -> tuple[str, ...]:
        return (("batch", "time", "feature") if self.representation == "sequence"
                else ("batch", "feature"))


@dataclass(frozen=True)
class ModelRegistration:
    """A descriptor supplied by trusted Python code, never an import string.

    ``parameter_validator`` receives the expanded specification before construction.
    ``requirement_resolver`` declares sampling and target requirements;
    ``parameter_resolver`` reports constructor identity for checkpoint verification.
    Without overrides, parameters are constructor attributes and inputs are finite
    supervised data in the capability's declared representation.
    """

    model_id: str
    implementation_version: str
    parameter_defaults: Mapping[str, object]
    build: Callable[[ModelSpec], ResearchModel]
    capabilities: ModelCapabilities = ModelCapabilities()
    legacy_constructor: type[ResearchModel] | None = None
    parameter_validator: Callable[[ModelSpec], None] | None = None
    requirement_resolver: Callable[[ModelSpec], FeatureRequirement] | None = None
    parameter_resolver: Callable[[ResearchModel], Mapping[str, object]] | None = None

    def __post_init__(self) -> None:
        _text(self.model_id, "model_id")
        _text(self.implementation_version, "implementation_version")
        if self.model_id in ALIASES or not callable(self.build):
            raise InvalidModelSpec("registration requires canonical identity and callable builder")
        object.__setattr__(self, "parameter_defaults", _snapshot(self.parameter_defaults))
        if self.legacy_constructor is not None and (
            not isinstance(self.legacy_constructor, type)
            or not issubclass(self.legacy_constructor, ResearchModel)
        ):
            raise InvalidModelSpec("legacy_constructor must be a ResearchModel class")

    def requirements(self, spec: ModelSpec) -> FeatureRequirement:
        if self.requirement_resolver is not None:
            return self.requirement_resolver(spec)
        return FeatureRequirement(
            tuple(ref.column for ref in spec.features), "reject", "reject", True,
            representation=self.capabilities.input_representation,
            sequence_length=spec.parameters.get("sequence_length", 1),
            supports_partial_fit=self.capabilities.supports_partial_fit)

    def _standard_requirements(self, spec: ModelSpec) -> FeatureRequirement:
        fixed = self.model_id == "factor_score"
        if self.model_id in {"mlp", "gru"}:
            sequence = self.model_id == "gru"
            return FeatureRequirement(
                tuple(ref.column for ref in spec.features), "train_mean_mask", "reject", True,
                dtype="float32", representation="sequence" if sequence else "tabular",
                sequence_length=spec.parameters["sequence_length"] if sequence else 1)
        return FeatureRequirement(
            tuple(ref.column for ref in spec.features),
            "neutral_zero" if fixed else (
                "reject" if spec.parameters.get("preprocessing") == "external" else "train_median"),
            "allowed" if fixed else "reject", not fixed,
        )

    def effective_parameters(self, model: ResearchModel) -> Mapping[str, object]:
        """Constructor fields only; the estimator's unchanged fit owns native options."""
        if self.parameter_resolver is not None:
            return self.parameter_resolver(model)
        return _snapshot({key: getattr(model, key) for key in self.parameter_defaults})

    def _standard_parameters(self, model: ResearchModel) -> Mapping[str, object]:
        if self.capabilities.prediction_kind == "binary_probability":
            if not model.matches_registration(self.model_id):
                raise InvalidModelSpec('Binary estimator differs from named registration')
            return MappingProxyType(dict(model.options, feature_names=model.feature_names,
                                         model_name=model.model_name))
        keys = tuple(self.parameter_defaults)
        values = {key: getattr(model, key) for key in keys}
        if self.model_id == "factor_score":
            values["weights"] = model.weights
        else:
            values["feature_names"] = model.requested_feature_names
            values["random_seed"] = model.random_seed
            if self.model_id in ("lightgbm", "xgboost"):
                values["n_jobs"] = model.n_jobs
        # Feature order is a tuple, outside the scalar parameter snapshot.
        names = values.pop("feature_names", None)
        frozen = dict(_snapshot(values))
        if names is not None:
            frozen["feature_names"] = names
        return MappingProxyType(frozen)


@dataclass(frozen=True)
class ModelCatalogSnapshot:
    registrations: Mapping[tuple[str, str], ModelRegistration]

    def __post_init__(self) -> None:
        copied = dict(self.registrations)
        if any(type(reg) is not ModelRegistration or key != (reg.model_id, reg.implementation_version)
               for key, reg in copied.items()):
            raise InvalidModelSpec("invalid catalog entries")
        object.__setattr__(self, "registrations", MappingProxyType(copied))

    def resolve(self, model_id: str, version: str) -> ModelRegistration:
        _text(model_id, "model_id")
        _text(version, "implementation_version")
        identity = (ALIASES.get(model_id, model_id), version)
        try:
            return self.registrations[identity]
        except KeyError as exc:
            raise UnknownModelVersion("unknown model/version: %s/%s" % identity) from exc


class ModelRegistry:
    def __init__(self) -> None:
        self._registrations = {}
        self._frozen = False

    def register(self, descriptor: ModelRegistration) -> None:
        if self._frozen:
            raise InvalidModelSpec("model registry is frozen")
        if type(descriptor) is not ModelRegistration:
            raise InvalidModelSpec("expected ModelRegistration")
        key = (descriptor.model_id, descriptor.implementation_version)
        if key in self._registrations:
            raise InvalidModelSpec("duplicate model registration: %s/%s" % key)
        self._registrations[key] = descriptor

    def resolve(self, model_id: str, version: str) -> ModelRegistration:
        return ModelCatalogSnapshot(self._registrations).resolve(model_id, version)

    def freeze(self) -> ModelCatalogSnapshot:
        self._frozen = True
        return ModelCatalogSnapshot(self._registrations)


def build_binary(spec: ModelSpec) -> ResearchModel:
    from .classification import BinaryProbabilityModel
    name = spec.model_id.removesuffix("_classifier")
    options = dict(spec.parameters, random_state=spec.seed, n_jobs=spec.threads)
    return BinaryProbabilityModel(tuple(ref.column for ref in spec.features), model=name, options=options)


def build_factor_score(spec: ModelSpec) -> FactorScoreModel:
    return FactorScoreModel(**spec.parameters)


def build_ridge(spec: ModelSpec) -> RidgeResearchModel:
    return RidgeResearchModel(feature_names=tuple(ref.column for ref in spec.features),
                              random_seed=spec.seed, **spec.parameters)


def build_lightgbm(spec: ModelSpec) -> LightGBMResearchModel:
    return LightGBMResearchModel(feature_names=tuple(ref.column for ref in spec.features),
                                 random_seed=spec.seed, n_jobs=spec.threads, **spec.parameters)


def build_xgboost(spec: ModelSpec) -> XGBoostResearchModel:
    return XGBoostResearchModel(feature_names=tuple(ref.column for ref in spec.features),
                                random_seed=spec.seed, n_jobs=spec.threads, **spec.parameters)


def build_mlp(spec: ModelSpec) -> ResearchModel:
    from .neural import MLPResearchModel
    return MLPResearchModel(feature_names=tuple(ref.column for ref in spec.features),
                            random_seed=spec.seed, n_jobs=spec.threads, **spec.parameters)


def build_gru(spec: ModelSpec) -> ResearchModel:
    from .neural import GRUResearchModel
    return GRUResearchModel(feature_names=tuple(ref.column for ref in spec.features),
                            random_seed=spec.seed, n_jobs=spec.threads, **spec.parameters)


def _validate_standard_parameters(spec: ModelSpec) -> None:
    for key, value in spec.parameters.items():
        if key == "weights":
            continue
        if key in ("preprocessing", "solver", "device", "penalty"):
            _text(value, key)
        elif key == "hidden_layers":
            if not value or any(type(width) is not int or width < 1 for width in value):
                raise InvalidModelSpec("hidden_layers requires positive widths")
        elif key in ("deterministic", "force_col_wise"):
            if value is not None and type(value) is not bool:
                raise InvalidModelSpec(key + " must be boolean or None")
        elif key in ("normalize_by_absolute_weight", "fit_intercept"):
            if type(value) is not bool:
                raise InvalidModelSpec(key + " must be boolean")
        elif not _numeric(value):
            raise InvalidModelSpec(key + " must be a finite number, not bool")


def _legacy_catalog() -> ModelCatalogSnapshot:
    registry = ModelRegistry()
    definitions = (
        ("factor_score", {"normalize_by_absolute_weight": False}, build_factor_score),
        ("ridge", {"alpha": 1.0, "fit_intercept": True, "max_iter": 10000,
                   "tolerance": 0.0001}, build_ridge),
        ("lightgbm", {"n_estimators": 200, "learning_rate": 0.03, "num_leaves": 15,
                      "max_depth": 5, "feature_fraction": 0.8, "bagging_fraction": 0.8,
                      "bagging_freq": 1, "reg_alpha": 0.0, "reg_lambda": 1.0,
                      "min_child_samples": 20}, build_lightgbm),
        ("xgboost", {"n_estimators": 200, "learning_rate": 0.03, "max_depth": 3,
                     "min_child_weight": 1.0, "subsample": 0.8, "colsample_bytree": 0.8,
                     "reg_alpha": 0.0, "reg_lambda": 1.0, "gamma": 0.0}, build_xgboost),
    )
    for model_id, defaults, builder in definitions:
        registry.register(ModelRegistration(model_id, "legacy-v1", defaults, builder,
                                            legacy_constructor=_LEGACY_CLASSES[model_id]))
    # New identities include expanded training options without rewriting legacy receipts.
    for model_id, defaults, builder in definitions:
        if model_id == "factor_score":
            continue
        parameters = dict(defaults)
        parameters["preprocessing"] = "median_standard" if model_id == "ridge" else "median"
        if model_id == "ridge":
            parameters["solver"] = "auto"
        if model_id == "lightgbm":
            parameters.update(deterministic=None, force_col_wise=None)
        registry.register(ModelRegistration(
            model_id, "training-v1", parameters, builder,
            ModelCapabilities(supports_sample_weight=True, supports_validation=True,
                              supports_early_stopping=model_id != "ridge")))
    neural = dict(dropout=0.1, learning_rate=0.001, max_epochs=30,
                  batch_size=256, device="cpu")
    registry.register(ModelRegistration("mlp", "neural-v1",
        dict(neural, hidden_layers=(32, 16)), build_mlp,
        ModelCapabilities(supports_sample_weight=True, supports_validation=True,
                          supports_early_stopping=True)))
    registry.register(ModelRegistration("gru", "neural-v1",
        dict(neural, hidden_size=16, num_layers=1, sequence_length=20), build_gru,
        ModelCapabilities(input_representation="sequence", supports_sample_weight=True,
                          supports_validation=True, supports_early_stopping=True)))
    for identity, defaults in (("logistic", {"penalty": "none", "C": 1.0, "max_iter": 1000}),
                               ("lightgbm_classifier", {"n_estimators": 100}),
                               ("xgboost_classifier", {"n_estimators": 100})):
        registry.register(ModelRegistration(identity, "binary-v1", defaults, build_binary,
            ModelCapabilities(supports_sample_weight=True, supported_losses=("binary_log_loss",),
                              prediction_kind="binary_probability")))
    return ModelCatalogSnapshot({key: replace(registration,
        parameter_validator=_validate_standard_parameters,
        requirement_resolver=registration._standard_requirements,
        parameter_resolver=registration._standard_parameters)
        for key, registration in registry.freeze().registrations.items()})


_LEGACY_CLASSES = MappingProxyType({
    "factor_score": FactorScoreModel, "ridge": RidgeResearchModel,
    "lightgbm": LightGBMResearchModel, "xgboost": XGBoostResearchModel,
})
DEFAULT_CATALOG = _legacy_catalog()


@dataclass(frozen=True)
class ValidatedModelSpec:
    spec: ModelSpec

    @property
    def seed_status(self) -> str:
        return "NOT_APPLICABLE" if self.spec.model_id == "factor_score" else "EXPLICIT"


def validate_spec(spec: ModelSpec, catalog: ModelCatalogSnapshot = DEFAULT_CATALOG) -> ValidatedModelSpec:
    """Expand original defaults, enforce the V2 contract, then use original validators.

    The temporary constructor is deliberately unfitted and has no I/O. No
    dependency import or training validation is attempted here.
    """
    if type(spec) is not ModelSpec or type(catalog) is not ModelCatalogSnapshot:
        raise InvalidModelSpec("expected ModelSpec and frozen ModelCatalogSnapshot")
    descriptor = catalog.resolve(spec.model_id, spec.implementation_version)
    model_id = descriptor.model_id
    if spec.profile_id not in PROFILES:
        raise InvalidModelSpec("unknown profile: " + spec.profile_id)
    fixed = model_id == "factor_score"
    if fixed:
        if spec.seed is not None:
            raise InvalidModelSpec("FactorScore seed must be None (NOT_APPLICABLE)")
    elif type(spec.seed) is not int or spec.seed < 0:
        raise InvalidModelSpec("seed must be a non-negative int, not bool")
    if type(spec.threads) is not int or spec.threads < 1:
        raise InvalidModelSpec("threads must be a positive int, not bool")
    if model_id in ("factor_score", "ridge") and spec.threads != 1:
        raise InvalidModelSpec("FactorScore/Ridge require threads=1; no n_jobs parameter")
    allowed = set(descriptor.parameter_defaults) | ({"weights"} if fixed else set())
    unknown = set(spec.parameters) - allowed
    if unknown:
        raise InvalidModelSpec("unknown parameters: " + ", ".join(sorted(unknown)))
    parameters = dict(descriptor.parameter_defaults)
    parameters.update(spec.parameters)
    if fixed:
        weights = parameters.get("weights")
        columns = tuple(ref.column for ref in spec.features)
        if not isinstance(weights, Mapping) or set(weights) != set(columns):
            raise InvalidModelSpec("weights must exactly match feature columns")
        if any(not _numeric(w) for w in weights.values()):
            raise InvalidModelSpec("weights must be finite numbers, not bool")
        parameters["weights"] = {name: weights[name] for name in columns}
    expanded = replace(spec, model_id=model_id, parameters=parameters)
    try:
        if descriptor.parameter_validator is not None:
            descriptor.parameter_validator(expanded)
        descriptor.build(expanded)
    except (ModelInputError, TypeError, ValueError, OverflowError) as exc:
        raise InvalidModelSpec(str(exc)) from exc
    return ValidatedModelSpec(expanded)


def create_model(spec: ValidatedModelSpec, catalog: ModelCatalogSnapshot = DEFAULT_CATALOG) -> ResearchModel:
    """Return a fresh original class; revalidate even manually assembled handles."""
    if type(spec) is not ValidatedModelSpec:
        raise InvalidModelSpec("create_model requires validate_spec output")
    validated = validate_spec(spec.spec, catalog)
    descriptor = catalog.resolve(validated.spec.model_id, validated.spec.implementation_version)
    return descriptor.build(validated.spec)


@dataclass(frozen=True, eq=False)
class TrustedLegacyReference:
    """Explicitly borrow FactorScore weights from a trusted Python caller.

    Only exact dict/OrderedDict roots are supported. The original constructor
    can observe or mutate the borrowed graph. This is not a security boundary
    against code in the same process, and is not a configuration value.
    """

    value: object = field(repr=False)

    def __post_init__(self) -> None:
        if type(self.value) is not dict and type(self.value) is not OrderedDict:
            raise InvalidModelSpec("trusted weights require an exact dict or OrderedDict")


def _legacy_reference_memo(weights):
    """Retain the borrowed graph and its aliases, without copy/reduce hooks."""
    memo = {}

    def retain(value):
        if id(value) in memo:
            return
        kind = type(value)
        if issubclass(kind, TrustedLegacyReference):
            raise InvalidModelSpec("reference markers must be direct weights arguments")
        if kind is MappingProxyType:
            # A proxy can hide an arbitrary user-defined Mapping; traversing
            # it could execute caller code. Ordinary snapshots are unchanged.
            raise InvalidModelSpec("borrowed weights graphs cannot contain mapping proxies")
        if kind is UserDict:
            if type(value.data) is not dict and type(value.data) is not OrderedDict:
                raise InvalidModelSpec("borrowed UserDict requires an exact dict or OrderedDict backing")
            memo[id(value)] = (value, value)
            retain(value.data)
        elif any(kind is allowed for allowed in (dict, OrderedDict, defaultdict)):
            memo[id(value)] = (value, value)
            items = OrderedDict.items(value) if kind is OrderedDict else dict.items(value)
            for key, item in items:
                retain(key)
                retain(item)
        elif kind is tuple or kind is list:
            memo[id(value)] = (value, value)
            for item in value:
                retain(item)
        elif kind is np.ndarray:
            memo[id(value)] = (value, value)
            if value.dtype.names:
                for name in value.dtype.names:
                    if value.dtype.fields[name][0].hasobject:
                        retain(value[name])
            elif value.dtype.hasobject:
                for index in np.ndindex(value.shape):
                    retain(value[index])

    for value in weights:
        retain(value)
    return memo


def _legacy_copy(value, memo=None):
    """Copy inert containers without coercion or invoking user copy protocols.

    Opaque Python objects (including one-shot iterators and custom numeric
    objects) retain their original semantics and identity. They are trusted
    caller-owned values, not serializable configuration or executable plugins.
    """
    if memo is None:
        memo = {}
    if id(value) in memo:
        return memo[id(value)][1]
    kind = type(value)
    if issubclass(kind, TrustedLegacyReference):
        raise InvalidModelSpec("reference markers must be direct weights arguments")
    if kind in (dict, OrderedDict, UserDict, defaultdict):
        copied = defaultdict(value.default_factory) if kind is defaultdict else kind()
        memo[id(value)] = (value, copied)
        for key, item in value.items():
            copied[_legacy_copy(key, memo)] = _legacy_copy(item, memo)
        return copied
    if kind is MappingProxyType:
        contents = {}
        copied = MappingProxyType(contents)
        memo[id(value)] = (value, copied)
        for key, item in value.items():
            contents[_legacy_copy(key, memo)] = _legacy_copy(item, memo)
        return copied
    if kind is list:
        copied = []
        memo[id(value)] = (value, copied)
        copied.extend(_legacy_copy(item, memo) for item in value)
        return copied
    if kind is tuple:
        items = [_legacy_copy(item, memo) for item in value]
        # A tuple -> mutable container -> tuple cycle can complete this tuple
        # in a recursive visit. Reuse that result to close the same graph.
        if id(value) in memo:
            return memo[id(value)][1]
        copied = tuple(items)
        memo[id(value)] = (value, copied)
        return copied
    if kind is np.ndarray:
        copied = value.copy()
        memo[id(value)] = (value, copied)
        if value.dtype.names:
            for name in value.dtype.names:
                if value.dtype.fields[name][0].hasobject:
                    copied[name] = _legacy_copy(value[name], memo)
        elif value.dtype.hasobject:
            for index in np.ndindex(value.shape):
                copied[index] = _legacy_copy(value[index], memo)
        return copied
    return value


@dataclass(frozen=True, init=False, eq=False)
class LegacyModelRequest:
    """Original call arguments; no V2 coercion, expansion or value checks.

    feature_names, random_seed and n_jobs remain in constructor_arguments.
    Omission is distinct from explicit None. Injection is a call-time keyword
    of create_legacy_model, never serialized into this request.
    TrustedLegacyReference explicitly borrows only approved FactorScore weights;
    all ordinary arguments retain the defensive joint snapshot contract.
    """

    model_id: str
    implementation_version: str
    profile_id: str
    _call_arguments: tuple = field(repr=False, compare=False)
    _borrowed_weights: tuple = field(repr=False, compare=False)

    def __init__(self, model_id: str, implementation_version: str, profile_id: str,
                 constructor_arguments: Mapping[str, object],
                 positional_arguments: tuple | list = ()) -> None:
        for name, value in (("model_id", model_id), ("implementation_version", implementation_version),
                            ("profile_id", profile_id)):
            _text(value, name)
            object.__setattr__(self, name, value)
        if not isinstance(constructor_arguments, Mapping):
            raise InvalidModelSpec("constructor_arguments must be a mapping")
        if type(positional_arguments) not in (tuple, list):
            raise InvalidModelSpec("positional_arguments must be a tuple or list")
        kwargs = dict(constructor_arguments)
        args = positional_arguments
        borrowed = []
        for position, value in enumerate(args):
            if issubclass(type(value), TrustedLegacyReference):
                if type(value) is not TrustedLegacyReference or position != 0:
                    raise InvalidModelSpec("only direct weights arguments may borrow references")
                borrowed.append(value.value)
        for name, value in kwargs.items():
            if issubclass(type(value), TrustedLegacyReference):
                if type(value) is not TrustedLegacyReference or name != "weights":
                    raise InvalidModelSpec("only direct weights arguments may borrow references")
                borrowed.append(value.value)
        if borrowed:
            if (model_id not in ("factor_score", "FactorScore")
                    or implementation_version != "legacy-v1"
                    or profile_id not in ("legacy_csi500_v1", "cross_market_fixed_v1")):
                raise InvalidModelSpec("trusted references require FactorScore legacy-v1 and an approved legacy profile")
            # Unwrap only the two sanctioned call slots; duplicate arguments
            # remain duplicates and are rejected by Python at construction.
            args = type(args)(v.value if type(v) is TrustedLegacyReference else v for v in args)
            kwargs = {k: v.value if type(v) is TrustedLegacyReference else v for k, v in kwargs.items()}
        object.__setattr__(self, "_borrowed_weights", tuple(borrowed))
        # Python ** expansion makes a separate outer dict, whose values can
        # still refer to the original mapping. Copy that entire call graph
        # jointly so such references keep their own type and shared identity.
        arguments = _legacy_copy((args, kwargs), _legacy_reference_memo(borrowed))
        object.__setattr__(self, "_call_arguments", arguments)

    def _construction_arguments(self) -> tuple:
        """Fresh ordinary arguments plus explicitly borrowed weights/aliases."""
        return _legacy_copy(self._call_arguments, _legacy_reference_memo(self._borrowed_weights))

    @property
    def constructor_arguments(self) -> Mapping[str, object]:
        """Defensive outer copy; explicitly borrowed weights remain live."""
        return MappingProxyType(self._construction_arguments()[1])

    @property
    def positional_arguments(self) -> tuple | list:
        """Defensive outer sequence; explicitly borrowed weights remain live."""
        return self._construction_arguments()[0]


def _legacy_registration(model_id, implementation_version, profile_id, catalog):
    if type(catalog) is not ModelCatalogSnapshot:
        raise InvalidModelSpec("expected frozen ModelCatalogSnapshot")
    descriptor = catalog.resolve(model_id, implementation_version)
    if profile_id not in PROFILES:
        raise InvalidModelSpec("unknown profile: " + str(profile_id))
    if (descriptor.implementation_version != "legacy-v1"
            or descriptor.model_id not in _LEGACY_CLASSES
            or descriptor.legacy_constructor is not _LEGACY_CLASSES[descriptor.model_id]):
        raise InvalidModelSpec("legacy construction requires a registered original model class")
    return descriptor


def create_legacy_model(request: LegacyModelRequest, *,
                        constructor_type: type[ResearchModel] | None = None,
                        catalog: ModelCatalogSnapshot = DEFAULT_CATALOG,
                        compute: ComputeConfig | None = None) -> ResearchModel:
    """One original construction, original errors; no strict validation or fit.

    A trusted Python caller may supply its current module-level original class
    or subclass (including a Spy). Arbitrary callables and import strings fail.
    ``compute`` is tree-only execution policy, outside legacy call provenance and
    model hyperparameters. Omission preserves the original constructor call.
    """
    if type(request) is not LegacyModelRequest:
        raise InvalidModelSpec("expected LegacyModelRequest")
    descriptor = _legacy_registration(request.model_id, request.implementation_version,
                                      request.profile_id, catalog)
    original = descriptor.legacy_constructor
    constructor = original if constructor_type is None else constructor_type
    if not isinstance(constructor, type) or not issubclass(constructor, original):
        raise InvalidModelSpec("constructor_type must be the registered original class or its subclass")
    args, kwargs = request._construction_arguments()
    if "compute" in kwargs:
        raise InvalidModelSpec("compute belongs to the factory execution argument")
    if compute is not None:
        if not isinstance(compute, ComputeConfig):
            raise InvalidModelSpec("compute must be ComputeConfig")
        if descriptor.model_id not in ("xgboost", "lightgbm"):
            raise InvalidModelSpec("compute is supported only by native tree models")
        kwargs["compute"] = compute
    model = constructor(*args, **kwargs)
    if not isinstance(model, original):
        raise InvalidModelSpec("legacy constructor did not return an original model instance")
    return model


@dataclass(frozen=True)
class LegacyEffectiveSpec:
    """Observed effective state and optional caller-supplied request provenance.

    explicit_arguments/defaults_used are None when provenance was not supplied;
    model state cannot reveal which values were explicitly passed. strict_spec
    is absent when the old successful input cannot be expressed faithfully.
    defaults_used records constructor defaults omitted by the request, including
    compute; these names do not enter parameter identity or describe a separately
    supplied factory execution policy.
    """

    original_model_id: str
    model_id: str
    implementation_version: str
    profile_id: str
    parameters: Mapping[str, object]
    feature_names: tuple[str, ...] | None
    seed: int | None
    threads: int
    explicit_arguments: tuple[str, ...] | None
    defaults_used: tuple[str, ...] | None
    strict_spec: ModelSpec | None
    status: str
    reason: str | None
    positional_argument_names: tuple[str | None, ...] | None = None
    explicit_keyword_arguments: tuple[str, ...] | None = None


def effective_spec_from_legacy(model: ResearchModel, *, model_id: str,
                               implementation_version: str, profile_id: str,
                               catalog: ModelCatalogSnapshot = DEFAULT_CATALOG,
                               request: LegacyModelRequest | None = None) -> LegacyEffectiveSpec:
    """Describe an existing model without constructing, fitting or changing it.

    request, when supplied, must be the original creation request. Its explicit
    argument keys are caller provenance, not an inferred or authenticated fact.
    This inspection is optional and never a gate on legacy construction.
    """
    descriptor = _legacy_registration(model_id, implementation_version, profile_id, catalog)
    if not isinstance(model, descriptor.legacy_constructor):
        raise InvalidModelSpec("model does not match the registered legacy constructor")
    explicit = defaults = positional_names = keyword_names = None
    if request is not None:
        if type(request) is not LegacyModelRequest:
            raise InvalidModelSpec("expected LegacyModelRequest provenance")
        requested = _legacy_registration(request.model_id, request.implementation_version,
                                          request.profile_id, catalog)
        if requested is not descriptor or request.profile_id != profile_id:
            raise InvalidModelSpec("request provenance does not match model identity/profile")
        args, kwargs = request._construction_arguments()
        keyword_names = tuple(kwargs)
        # Observe names only after construction; never bind, validate, consume
        # opaque values or infer raw inputs from effective model attributes.
        positional_parameters = tuple(
            name for name, p in signature(type(model)).parameters.items()
            if p.kind in (Parameter.POSITIONAL_ONLY, Parameter.POSITIONAL_OR_KEYWORD)
        ) if args else ()
        positional_names = tuple(positional_parameters[i] if i < len(positional_parameters) else None
                                 for i in range(len(args)))
        explicit = tuple(name for name in positional_names if name is not None) + keyword_names
        defaults = tuple(name for name, p in signature(descriptor.legacy_constructor).parameters.items()
                         if p.default is not Parameter.empty and name not in explicit)
    parameters = {name: getattr(model, name) for name in descriptor.parameter_defaults}
    fixed = descriptor.model_id == "factor_score"
    if fixed:
        parameters["weights"] = model.weights
        names, seed, threads = tuple(model.feature_names), None, 1
    else:
        names = model.requested_feature_names
        seed = model.random_seed
        threads = model.n_jobs if descriptor.model_id in ("lightgbm", "xgboost") else 1
    parameters = MappingProxyType({name: MappingProxyType(dict(value))
                                   if isinstance(value, Mapping) else value
                                   for name, value in parameters.items()})
    strict = reason = None
    try:
        if not fixed and type(seed) is not int:
            raise InvalidModelSpec("legacy random_seed is not the exact Python int required by strict V2")
        if names is None:
            raise InvalidModelSpec("legacy feature_names=None is resolved by fit, not construction")
        for name, value in parameters.items():
            if name == "weights":
                numeric = all(_numeric(weight) for weight in value.values())
            elif name in ("normalize_by_absolute_weight", "fit_intercept"):
                numeric = type(value) is bool
            else:
                numeric = _numeric(value)
            if not numeric:
                raise InvalidModelSpec(name + " cannot be represented by strict V2 numeric checks")
        strict = ModelSpec(descriptor.model_id, implementation_version, parameters,
                           tuple(FeatureRef.legacy(name) for name in names), seed, threads, profile_id)
    except InvalidModelSpec as exc:
        reason = str(exc)
    return LegacyEffectiveSpec(model_id, descriptor.model_id, implementation_version, profile_id,
                               parameters, names, seed, threads, explicit, defaults, strict,
                               "STRICT_REPRESENTABLE" if strict is not None else "LEGACY_ONLY_UNREPRESENTABLE",
                               reason, positional_names, keyword_names)
