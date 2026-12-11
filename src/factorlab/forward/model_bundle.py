"""Leakage-safe fitting and immutable persistence for forward models.

This module deliberately has no model-selection API.  A caller must name one
model and provide one already frozen parameter mapping.  In particular, this
module never reads walk-forward validation or historical Test results.

``model.pkl`` is a pickle and therefore must only be loaded from a trusted
local artifact store.  Hash verification happens before unpickling to catch
accidental corruption or modification; hashes are not a substitute for a
cryptographic signature from a separately trusted authority.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
import hashlib
import io
import tempfile
import zipfile
from dataclasses import asdict, replace
import json
import os
from pathlib import Path
import pickle
import re
import shutil
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple, Type
import uuid

import numpy as np
import pandas as pd
from pandas.api.types import is_bool_dtype, is_numeric_dtype

from factorlab.models.base import ResearchModel
from factorlab.models.factory import (
    DEFAULT_CATALOG, FeatureRef, ModelCatalogSnapshot, ModelSpec, validate_spec,
)
from factorlab.forward.integrity import (
    ForwardIntegrityError,
    assert_no_link_components,
)


MODEL_FILENAME = "model.pkl"
METADATA_FILENAME = "metadata.json"
BUNDLE_FORMAT_VERSION = 2
NEURAL_BUNDLE_FORMAT_VERSION = 3
CATALOG_BUNDLE_FORMAT_VERSION = 4
NEURAL_MODEL_FILENAME = "model.zip"
_NEURAL_NAMES = frozenset(("mlp", "gru"))

_BINARY_NAMES = frozenset(('logistic', 'lightgbm_classifier', 'xgboost_classifier'))
_MODEL_NAMES = frozenset(("factor_score", "ridge", "lightgbm", "xgboost")) | _BINARY_NAMES
_MODEL_TYPES = {
    "factor_score": "factorlab.models.factor_score.FactorScoreModel",
    "ridge": "factorlab.models.ridge.RidgeResearchModel",
    "lightgbm": "factorlab.models.lightgbm.LightGBMResearchModel",
    "xgboost": "factorlab.models.xgboost.XGBoostResearchModel",
    **{name: 'factorlab.models.classification.BinaryProbabilityModel' for name in _BINARY_NAMES},
}
_VERSION_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")

_CORE_METADATA_FIELDS = frozenset(
    {
        "bundle_format_version",
        "model_name",
        "model_version",
        "model_type",
        "feature_names",
        "target",
        "training_asof",
        "max_label_exit_date",
        "source_dataset_sha256",
        "source_sha256",
        "universe_version",
        "research_contract_sha256",
        "git_commit",
        "seed",
        "parameters",
        "training_rows",
        "frozen_at",
    }
)
_INTEGRITY_METADATA_FIELDS = frozenset(
    {"metadata_sha256", "model_sha256", "content_sha256"}
)
_ALL_METADATA_FIELDS = _CORE_METADATA_FIELDS | _INTEGRITY_METADATA_FIELDS

_CANONICAL_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_CANONICAL_UTC_PATTERN = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z$"
)
_FINAL_FIT_AUTHORITY = object()


class ModelBundleError(ValueError):
    """Raised when fitting inputs or a forward bundle violate the contract."""


class BundleIntegrityError(ModelBundleError):
    """Raised when a bundle is incomplete, inconsistent, or modified."""


class BundleExistsError(FileExistsError):
    """Raised when an immutable model version already exists or is being written."""


@dataclass(frozen=True)
class FinalModelFit:
    """One explicitly specified model fitted on labels known by ``training_asof``."""

    model: ResearchModel
    model_name: str
    parameters: Mapping[str, Any]
    feature_names: Tuple[str, ...]
    target: str
    training_asof: str
    max_label_exit_date: str
    seed: int
    training_rows: int
    neural_training: Mapping[str, Any] = field(default_factory=dict)
    training_provenance: Mapping[str, Any] = field(default_factory=dict)
    model_spec: Mapping[str, Any] = field(default_factory=dict)
    feature_requirement: Mapping[str, Any] = field(default_factory=dict)
    _authority: object = field(default=None, init=False, repr=False, compare=False)
    _identity_sha256: str = field(
        default="", init=False, repr=False, compare=False
    )

    def predict(self, frame: pd.DataFrame) -> pd.Series:
        """Delegate prediction to the fitted research model."""

        return self.model.predict(frame)


@dataclass(frozen=True)
class FrozenModelBundle:
    """A verified fitted model and the immutable metadata that identifies it."""

    model: ResearchModel
    metadata: Mapping[str, Any]
    path: Path

    def predict(self, frame: pd.DataFrame) -> pd.Series:
        """Score a frame with the exact feature contract recorded in metadata."""

        return self.model.predict(frame)

    @property
    def model_name(self) -> str:
        return str(self.metadata["model_name"])

    @property
    def model_version(self) -> str:
        return str(self.metadata["model_version"])

    @property
    def feature_names(self) -> Tuple[str, ...]:
        return tuple(self.metadata["feature_names"])

    def __fspath__(self) -> str:
        return os.fspath(self.path)


def _canonical_json_bytes(value: object) -> bytes:
    try:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise ModelBundleError("bundle metadata must be finite JSON data") from exc
    return encoded.encode("utf-8")


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _content_sha256(metadata_sha256: str, model_sha256: str) -> str:
    digest = hashlib.sha256()
    digest.update(b"qbot-forward-model-bundle-v2\0")
    digest.update(metadata_sha256.encode("ascii"))
    digest.update(b"\0")
    digest.update(model_sha256.encode("ascii"))
    return digest.hexdigest()


def _hash_value(name: str, value: object, lengths: Tuple[int, ...]) -> str:
    if not isinstance(value, str):
        raise ModelBundleError("%s must be a hexadecimal hash" % name)
    canonical = value.strip().lower()
    if len(canonical) not in lengths or any(
        character not in "0123456789abcdef" for character in canonical
    ):
        raise ModelBundleError("%s must be a hexadecimal hash" % name)
    return canonical


def _seed(value: object) -> int:
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, np.integer)):
        raise ModelBundleError("seed must be a non-negative integer")
    result = int(value)
    if result < 0:
        raise ModelBundleError("seed must be a non-negative integer")
    return result


def _name(value: object, label: str) -> str:
    if not isinstance(value, str) or not value or value != value.strip():
        raise ModelBundleError("%s must be a non-empty canonical string" % label)
    return value


def _feature_names(values: Sequence[str]) -> Tuple[str, ...]:
    if isinstance(values, (str, bytes)):
        raise ModelBundleError("feature_names must be a sequence of column names")
    try:
        names = tuple(values)
    except TypeError as exc:
        raise ModelBundleError(
            "feature_names must be a sequence of column names"
        ) from exc
    if not names or any(
        not isinstance(name, str) or not name or name != name.strip()
        for name in names
    ):
        raise ModelBundleError("feature_names must contain non-empty strings")
    if len(names) != len(set(names)):
        raise ModelBundleError("feature_names must not contain duplicates")
    return names


def _strict_date_value(
    value: object,
    name: str,
    *,
    allow_missing: bool,
) -> Optional[pd.Timestamp]:
    """Return one tz-naive midnight date without timezone conversion.

    Financial cut-offs are calendar dates in the exchange timezone.  Converting
    an aware timestamp to UTC before normalising can silently move it to the
    previous date, while parsing an integer can silently interpret nanoseconds
    since epoch.  Both behaviours are unsafe at a training boundary.
    """

    missing = (
        value is None
        or value is pd.NaT
        or value is pd.NA
        or isinstance(value, (float, np.floating))
        and np.isnan(value)
        or isinstance(value, np.datetime64)
        and np.isnat(value)
    )
    if missing:
        if allow_missing:
            return None
        raise ModelBundleError("%s must be a valid canonical date" % name)

    if isinstance(value, (bool, np.bool_, int, np.integer, float, np.floating)):
        raise ModelBundleError(
            "%s must be a tz-naive date, not a numeric timestamp" % name
        )

    if isinstance(value, str):
        if not _CANONICAL_DATE_PATTERN.fullmatch(value):
            raise ModelBundleError("%s must use canonical YYYY-MM-DD format" % name)
        try:
            parsed = datetime.strptime(value, "%Y-%m-%d")
        except ValueError as exc:
            raise ModelBundleError("%s must be a valid calendar date" % name) from exc
        return pd.Timestamp(parsed)

    if isinstance(value, datetime):
        timestamp = pd.Timestamp(value)
    elif isinstance(value, date):
        timestamp = pd.Timestamp(value)
    elif isinstance(value, (pd.Timestamp, np.datetime64)):
        try:
            timestamp = pd.Timestamp(value)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ModelBundleError("%s must be a valid calendar date" % name) from exc
    else:
        raise ModelBundleError(
            "%s must be a canonical date or tz-naive midnight datetime" % name
        )

    if pd.isna(timestamp):
        if allow_missing:
            return None
        raise ModelBundleError("%s must be a valid canonical date" % name)
    if timestamp.tz is not None:
        raise ModelBundleError("%s must be timezone-naive" % name)
    if timestamp != timestamp.normalize():
        raise ModelBundleError("%s must be midnight with no time component" % name)
    return timestamp.normalize()


def _asof(value: object, name: str) -> Tuple[pd.Timestamp, str]:
    timestamp = _strict_date_value(value, name, allow_missing=False)
    assert timestamp is not None
    return timestamp, timestamp.date().isoformat()


def _date_series(values: pd.Series, name: str) -> pd.Series:
    if not isinstance(values, pd.Series):
        raise ModelBundleError("%s must be a pandas Series" % name)
    if is_numeric_dtype(values.dtype) or is_bool_dtype(values.dtype):
        raise ModelBundleError(
            "%s must not contain numeric timestamps" % name
        )
    if isinstance(values.dtype, pd.DatetimeTZDtype):
        raise ModelBundleError("%s must be timezone-naive" % name)

    converted = []
    for row_number, value in enumerate(values.tolist()):
        try:
            converted.append(
                _strict_date_value(value, name, allow_missing=True)
            )
        except ModelBundleError as exc:
            raise ModelBundleError(
                "%s contains an invalid value at position %d: %s"
                % (name, row_number, exc)
            ) from exc
    return pd.Series(converted, index=values.index, dtype="datetime64[ns]")


def _utc_now() -> datetime:
    """Clock seam used only to create the non-caller-controlled freeze receipt."""

    return datetime.now(timezone.utc)


def _frozen_at_now() -> str:
    observed = _utc_now()
    if not isinstance(observed, datetime) or observed.tzinfo is None:
        raise ModelBundleError("internal freeze clock must return an aware datetime")
    return observed.astimezone(timezone.utc).isoformat(
        timespec="microseconds"
    ).replace("+00:00", "Z")


def _validate_frozen_at(value: object) -> str:
    if not isinstance(value, str) or not _CANONICAL_UTC_PATTERN.fullmatch(value):
        raise ModelBundleError("frozen_at must be a canonical UTC timestamp")
    try:
        datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%fZ")
    except ValueError as exc:
        raise ModelBundleError("frozen_at must be a valid UTC timestamp") from exc
    return value


def _parameter_mapping(params: Mapping[str, Any]) -> Dict[str, Any]:
    if not isinstance(params, Mapping):
        raise ModelBundleError("params must be one explicit parameter mapping")
    supplied = dict(params)
    if any(not isinstance(key, str) for key in supplied):
        raise ModelBundleError("parameter names must be strings")
    return supplied


def _reject_unknown_parameters(
    model_name: str, supplied: Mapping[str, Any], allowed: Sequence[str]
) -> None:
    unknown = sorted(set(supplied).difference(allowed))
    if unknown:
        raise ModelBundleError(
            "%s has unsupported frozen parameters: %s"
            % (model_name, ", ".join(unknown))
        )


def _model_class(model_name: str) -> Type[ResearchModel]:
    """Import only the selected implementation; native tree libraries stay lazy."""

    if model_name in _BINARY_NAMES:
        from factorlab.models.classification import BinaryProbabilityModel
        return BinaryProbabilityModel
    if model_name in _NEURAL_NAMES:
        from factorlab.models.neural import MLPResearchModel, GRUResearchModel

        return MLPResearchModel if model_name == "mlp" else GRUResearchModel
    if model_name == "factor_score":
        from factorlab.models.factor_score import FactorScoreModel

        return FactorScoreModel
    if model_name == "ridge":
        from factorlab.models.ridge import RidgeResearchModel

        return RidgeResearchModel
    if model_name == "lightgbm":
        from factorlab.models.lightgbm import LightGBMResearchModel

        return LightGBMResearchModel
    if model_name == "xgboost":
        from factorlab.models.xgboost import XGBoostResearchModel

        return XGBoostResearchModel
    raise ModelBundleError(
        "model_name must be one of: factor_score, ridge, lightgbm, xgboost"
    )


def _construct_model(
    model_name: str,
    params: Mapping[str, Any],
    feature_names: Tuple[str, ...],
    seed: int,
) -> Tuple[ResearchModel, Dict[str, Any]]:
    supplied = _parameter_mapping(params)
    if model_name in _BINARY_NAMES:
        from factorlab.models.factory import DEFAULT_CATALOG, FeatureRef, ModelSpec, create_model, validate_spec
        spec = ModelSpec(model_id=model_name, implementation_version='binary-v1',
            parameters=supplied, features=tuple(FeatureRef.legacy(name) for name in feature_names),
            seed=seed, threads=1, profile_id='research_v2')
        model = create_model(validate_spec(spec))
        return model, _resolved_model_parameters(model_name, model)
    if model_name in _NEURAL_NAMES:
        _reject_unknown_parameters(model_name, supplied, (*_NEURAL_PARAMETERS, "random_seed"))
        if "random_seed" in supplied and _seed(supplied.pop("random_seed")) != seed:
            raise ModelBundleError("random_seed must match the explicit final-fit seed")
        model = _model_class(model_name)(feature_names=feature_names, random_seed=seed, **supplied)
        return model, _resolved_model_parameters(model_name, model)

    if model_name == "factor_score":
        allowed = ("weights", "normalize_by_absolute_weight")
        _reject_unknown_parameters(model_name, supplied, allowed)
        if "weights" not in supplied:
            raise ModelBundleError("factor_score params must explicitly contain weights")
        weights = supplied["weights"]
        if not isinstance(weights, Mapping):
            raise ModelBundleError("factor_score weights must be a mapping")
        if set(weights) != set(feature_names):
            raise ModelBundleError(
                "factor_score weight names must exactly match feature_names"
            )
        ordered_weights = {name: weights[name] for name in feature_names}
        normalize = supplied.get("normalize_by_absolute_weight", False)
        model_class = _model_class(model_name)
        model = model_class(
            ordered_weights,
            normalize_by_absolute_weight=normalize,
        )
        resolved = {
            "weights": {name: float(model.weights[name]) for name in feature_names},
            "normalize_by_absolute_weight": bool(
                model.normalize_by_absolute_weight
            ),
        }
        return model, resolved

    if model_name == "ridge":
        allowed = ("alpha", "fit_intercept", "max_iter", "tolerance")
        _reject_unknown_parameters(model_name, supplied, allowed)
        if "alpha" not in supplied:
            raise ModelBundleError("ridge params must explicitly contain alpha")
        values = {
            "alpha": supplied["alpha"],
            "fit_intercept": supplied.get("fit_intercept", True),
            "max_iter": supplied.get("max_iter", 10000),
            "tolerance": supplied.get("tolerance", 0.0001),
        }
        model_class = _model_class(model_name)
        model = model_class(
            feature_names=feature_names,
            random_seed=seed,
            **values,
        )
        resolved = {
            "alpha": float(model.alpha),
            "fit_intercept": bool(model.fit_intercept),
            "max_iter": int(model.max_iter),
            "tolerance": float(model.tolerance),
        }
        return model, resolved

    if model_name == "lightgbm":
        defaults: Dict[str, Any] = {
            "n_estimators": 200,
            "learning_rate": 0.03,
            "num_leaves": 15,
            "max_depth": 5,
            "feature_fraction": 0.8,
            "bagging_fraction": 0.8,
            "bagging_freq": 1,
            "reg_alpha": 0.0,
            "reg_lambda": 1.0,
            "min_child_samples": 20,
            "n_jobs": 1,
        }
    elif model_name == "xgboost":
        defaults = {
            "n_estimators": 200,
            "learning_rate": 0.03,
            "max_depth": 3,
            "min_child_weight": 1.0,
            "subsample": 0.8,
            "colsample_bytree": 0.8,
            "reg_alpha": 0.0,
            "reg_lambda": 1.0,
            "gamma": 0.0,
            "n_jobs": 1,
        }
    else:
        # Keep this check local even though callers validate first; it prevents a
        # future branch from accidentally acquiring an automatic "best" model.
        _model_class(model_name)
        raise AssertionError("unreachable")

    _reject_unknown_parameters(model_name, supplied, tuple(defaults))
    if "n_estimators" not in supplied:
        raise ModelBundleError(
            "%s params must explicitly contain n_estimators" % model_name
        )
    values = dict(defaults)
    values.update(supplied)
    model_class = _model_class(model_name)
    model = model_class(
        feature_names=feature_names,
        random_seed=seed,
        **values,
    )
    resolved = {name: getattr(model, name) for name in defaults}
    # Constructors normalise NumPy and numeric ABC values.  Convert once more
    # so the persisted contract contains only portable JSON scalar types.
    resolved = {
        name: (
            int(value)
            if isinstance(value, (int, np.integer)) and not isinstance(value, bool)
            else float(value)
            if isinstance(value, (float, np.floating))
            else value
        )
        for name, value in resolved.items()
    }
    return model, resolved


def _pickle_model_for_identity(model: ResearchModel) -> bytes:
    try:
        return pickle.dumps(model, protocol=pickle.HIGHEST_PROTOCOL)
    except (pickle.PickleError, TypeError, AttributeError) as exc:
        raise ModelBundleError("could not serialise fitted model identity") from exc


def _json_data(value):
    if isinstance(value, Mapping):
        return {key: _json_data(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json_data(item) for item in value]
    return value


def _spec_data(spec):
    return {"model_id": spec.model_id,
            "implementation_version": spec.implementation_version,
            "parameters": _json_data(spec.parameters),
            "features": [asdict(ref) for ref in spec.features],
            "seed": spec.seed, "threads": spec.threads, "profile_id": spec.profile_id}


def _catalog_model(model_spec, catalog):
    if isinstance(model_spec, Mapping):
        values = dict(model_spec)
        values["features"] = tuple(FeatureRef(**ref) for ref in values["features"])
        model_spec = ModelSpec(**values)
    spec = validate_spec(model_spec, catalog).spec
    descriptor = catalog.resolve(spec.model_id, spec.implementation_version)
    return spec, descriptor, descriptor.build(spec)


def _check_catalog_model(model, spec, descriptor, expected, names, seed, parameters):
    if type(model) is not type(expected) or not model.is_fitted:
        raise ModelBundleError("model must be the registered fitted research model")
    if tuple(ref.column for ref in spec.features) != tuple(names) or _fitted_feature_names(model) != tuple(names):
        raise ModelBundleError("model specification feature identity mismatch")
    if spec.seed is not None and spec.seed != seed:
        raise ModelBundleError("model specification seed mismatch")
    actual = _json_data(descriptor.effective_parameters(model))
    if _canonical_json_bytes(actual) != _canonical_json_bytes(parameters):
        raise ModelBundleError("model parameters do not match registered specification")


def _catalog_payload(model, metadata_hash):
    with tempfile.TemporaryDirectory() as directory:
        artifact = Path(directory) / "model.bin"
        model.save(artifact)
        payload = artifact.read_bytes()
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("metadata.sha256", metadata_hash)
        archive.writestr("model.bin", payload)
    return output.getvalue()


def _restore_catalog_payload(payload, expected_class, metadata_hash):
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        if archive.namelist() != ["metadata.sha256", "model.bin"]:
            raise BundleIntegrityError("invalid registered model artifact layout")
        if archive.read("metadata.sha256").decode("ascii") != metadata_hash:
            raise BundleIntegrityError("registered model artifact is not bound to metadata")
        with tempfile.TemporaryDirectory() as directory:
            artifact = Path(directory) / "model.bin"
            artifact.write_bytes(archive.read("model.bin"))
            return expected_class.load(artifact)


def _final_fit_identity_sha256(fitted: FinalModelFit) -> str:
    """Bind every audit field to the exact in-memory fitted estimator state."""

    if not fitted.model_spec and fitted.model_name in _NEURAL_NAMES:
        return _sha256(_canonical_json_bytes({
            "model": _neural_identity(fitted.model),
            "audit": {name: getattr(fitted, name) for name in (
                "model_name", "parameters", "feature_names", "target", "training_asof",
                "max_label_exit_date", "seed", "training_rows", "neural_training", "training_provenance")},
        }))
    core = {
        "training_provenance": fitted.training_provenance,
        "format": "qbot-final-model-fit-v1",
        "model_sha256": _sha256(_pickle_model_for_identity(fitted.model)),
        "model_name": fitted.model_name,
        "parameters": fitted.parameters,
        "feature_names": list(fitted.feature_names),
        "target": fitted.target,
        "training_asof": fitted.training_asof,
        "max_label_exit_date": fitted.max_label_exit_date,
        "seed": fitted.seed,
        "training_rows": fitted.training_rows,
    }
    if fitted.model_spec:
        core.update(model_spec=fitted.model_spec, feature_requirement=fitted.feature_requirement)
    return _sha256(_canonical_json_bytes(core))


def _authorise_final_fit(fitted: FinalModelFit) -> FinalModelFit:
    object.__setattr__(fitted, "_authority", _FINAL_FIT_AUTHORITY)
    object.__setattr__(fitted, "_identity_sha256", _final_fit_identity_sha256(fitted))
    return fitted


def freeze_trained_model(
    model: ResearchModel,
    *,
    model_name: str,
    params: Mapping[str, Any],
    feature_names: Sequence[str],
    target: str,
    training_asof: object,
    training_window: Sequence[object],
    max_label_exit_date: object,
    training_rows: int,
    seed: int = 42,
    mature_label_boundary: object = None,
    validation_window: Optional[Sequence[object]] = None,
    validation_max_label_exit_date: object = None,
    requirement: object = None,
    model_spec: Optional[ModelSpec] = None,
    catalog: ModelCatalogSnapshot = DEFAULT_CATALOG,
) -> FinalModelFit:
    """Authorise an already trained model without fitting or altering its receipt.

    Missing legacy context can only be recovered from the explicit window,
    maturity and row-count declarations here. Dataset/model identities and
    historical availability cannot be reconstructed. Publication records the
    actual freeze clock through :func:`save_model_bundle`.
    """
    from factorlab.models.base import TrainingResult

    name = _name(model_name, "model_name")
    if model_spec is None and (type(model) is not _model_class(name) or not model.is_fitted):
        raise ModelBundleError("model must be the named fitted research model")
    names = _feature_names(feature_names)
    if names != _fitted_feature_names(model):
        raise ModelBundleError("feature_names do not match trained model order")
    target_name = _name(target, "target")
    if target_name in names:
        raise ModelBundleError("feature_names must not contain target")
    canonical_seed = _seed(seed)
    spec_data = {}
    requirement_data = {}
    if model_spec is not None:
        spec, descriptor, expected = _catalog_model(model_spec, catalog)
        if not _VERSION_PATTERN.fullmatch(name):
            raise ModelBundleError("model_name must be a safe directory name")
        if name != spec.model_id or _json_data(params) != _json_data(model_spec.parameters):
            raise ModelBundleError("parameters and model_name must match model_spec")
        resolved = _json_data(descriptor.effective_parameters(expected))
        _check_catalog_model(model, spec, descriptor, expected, names, canonical_seed, resolved)
        resolved_requirement = descriptor.requirements(spec)
        if tuple(resolved_requirement.ordered_columns) != names:
            raise ModelBundleError("registered requirement feature order mismatch")
        if requirement is not None and _json_data(asdict(requirement)) != _json_data(asdict(resolved_requirement)):
            raise ModelBundleError("requirement differs from registered specification")
        requirement = resolved_requirement
        spec_data = _spec_data(spec)
        requirement_data = _json_data(asdict(requirement))
    else:
        _, resolved = _construct_model(name, params, names, canonical_seed)
        if _canonical_json_bytes(resolved) != _canonical_json_bytes(_resolved_model_parameters(name, model)):
            raise ModelBundleError("parameters do not match trained model")
        if name != "factor_score" and int(model.seed if name in _NEURAL_NAMES else model.random_seed) != canonical_seed:
            raise ModelBundleError("seed does not match trained model")
    cutoff, cutoff_text = _asof(training_asof, "training_asof")
    boundary, boundary_text = _asof(
        training_asof if mature_label_boundary is None else mature_label_boundary,
        "mature_label_boundary")
    maximum, maximum_text = _asof(max_label_exit_date, "max_label_exit_date")
    if maximum > boundary or boundary > cutoff:
        raise ModelBundleError("label maturity exceeds training_asof or mature_label_boundary")
    if isinstance(training_rows, (bool, np.bool_)) or not isinstance(training_rows, (int, np.integer)) or training_rows <= 0:
        raise ModelBundleError("training_rows must be a positive integer")

    def window(values, label):
        if isinstance(values, (str, bytes)) or len(values) != 2:
            raise ModelBundleError(label + " must contain start and end dates")
        start, start_text = _asof(values[0], label)
        end, end_text = _asof(values[1], label)
        if start > end or end > cutoff:
            raise ModelBundleError(label + " must be ordered and no later than training_asof")
        return [start_text, end_text]

    train_window = window(training_window, "training_window")
    valid_window = None if validation_window is None else window(validation_window, "validation_window")
    valid_exit = None
    if validation_max_label_exit_date is not None:
        value, valid_exit = _asof(validation_max_label_exit_date, "validation_max_label_exit_date")
        if valid_window is None or value > boundary:
            raise ModelBundleError("validation label maturity is inconsistent")
    result = getattr(model, "training_result_", None)
    if name != "factor_score" or result is not None:
        if not isinstance(result, TrainingResult) or result.status != "succeeded" or result.failure_reason is not None:
            raise ModelBundleError("model requires a successful TrainingResult")
        timestamps = [pd.Timestamp(value) for value in (
            result.training_started_at, result.training_completed_at, result.available_at)]
        if any(pd.isna(value) or value.tzinfo is None for value in timestamps) or not timestamps[0] <= timestamps[1] <= timestamps[2]:
            raise ModelBundleError("TrainingResult requires ordered observed availability timestamps")
        if result.decision_cutoff is not None and pd.Timestamp(result.decision_cutoff) != cutoff:
            raise ModelBundleError("training_asof differs from original TrainingResult")
    context = dict(getattr(model, "training_context_", {}))
    if context.get("training_rows") is not None and context["training_rows"] != training_rows:
        raise ModelBundleError("training_rows differs from original training context")
    original_features = context.get("feature_identity")
    if original_features and tuple(
        value["column"] if isinstance(value, Mapping) else value
        for value in original_features
    ) != names:
        raise ModelBundleError("feature identity differs from original training context")
    declarations = {
        "decision_cutoff": cutoff_text, "mature_label_boundary": boundary_text,
        "max_label_exit": maximum_text, "training_window": train_window,
        "validation_window": valid_window, "selection_label_exit": valid_exit,
    }
    recovered = [] if context.get("training_rows") is not None else ["training_rows"]
    for key, expected in declarations.items():
        actual = context.get(key)
        if actual is None:
            if expected is not None:
                recovered.append(key)
            continue
        if key.endswith("window"):
            actual = window(actual, key)
        else:
            actual = _asof(pd.Timestamp(actual), key)[1]
        if actual != expected:
            raise ModelBundleError(key + " differs from original training context")
    if context.get("selection_used") and (valid_window is None or valid_exit is None):
        raise ModelBundleError("checkpoint selection requires validation window and label maturity")
    layout = requirement.representation if model_spec is not None else ("sequence" if name == "gru" else "tabular")
    if context.get("input_layout", layout) != layout:
        raise ModelBundleError("input layout differs from original training context")
    if model_spec is None and name == "gru" and (requirement is None or tuple(requirement.ordered_columns) != names
                          or requirement.representation != "sequence"
                          or requirement.sequence_length != model.sequence_length):
        raise ModelBundleError("GRU requirement does not match input geometry")
    provenance = {
        "training_result": None if result is None else asdict(result),
        "original_context": context, "declared_context": declarations,
        "recovered_context_fields": recovered, "training_rows": int(training_rows),
    }
    audit = {}
    if model_spec is None and name in _NEURAL_NAMES:
        audit = _neural_audit(model)
        audit.update({
            "training_result": asdict(result),
            "training_input_sha256": context.get("dataset_identity"),
            "training_window": train_window, "validation_window": valid_window,
            "requirement": None if requirement is None else asdict(requirement),
            "input_geometry": {"features": list(names),
                               "sequence_length": model.sequence_length if name == "gru" else 1,
                               "channels": 2 * len(names)},
        })
    return _authorise_final_fit(FinalModelFit(
        model=model, model_name=name, parameters=json.loads(_canonical_json_bytes(resolved)),
        feature_names=names, target=target_name, training_asof=cutoff_text,
        max_label_exit_date=max(maximum_text, valid_exit or maximum_text),
        seed=canonical_seed, training_rows=int(training_rows),
        neural_training=audit, training_provenance=provenance,
        model_spec=spec_data, feature_requirement=requirement_data))


def fit_final_model(
    data: pd.DataFrame,
    *,
    model_name: str,
    params: Mapping[str, Any],
    feature_names: Sequence[str],
    target: str,
    training_asof: object,
    seed: int = 42,
    date_col: str = "date",
    exit_date_col: str = "exit_date",
    historical_source: object = None,
    calendar: object = None,
    requirement: object = None,
    decision_times: object = None,
) -> FinalModelFit:
    """Fit exactly one pre-specified model without consulting historical Test.

    A row is eligible only when its signal date and label exit date are both no
    later than ``training_asof`` and its target is finite.  This filtering is
    completed before any imputer, scaler, or estimator sees the data.
    """

    if not isinstance(data, pd.DataFrame):
        raise ModelBundleError("data must be a pandas DataFrame")
    if data.empty:
        raise ModelBundleError("data must contain at least one row")
    if data.columns.has_duplicates:
        raise ModelBundleError("data must not contain duplicate column names")
    canonical_model_name = _name(model_name, "model_name")
    if canonical_model_name not in (_MODEL_NAMES - _BINARY_NAMES) | _NEURAL_NAMES:
        raise ModelBundleError(
            "model_name must be one of: factor_score, ridge, lightgbm, xgboost"
        )
    names = _feature_names(feature_names)
    target_name = _name(target, "target")
    signal_column = _name(date_col, "date_col")
    exit_column = _name(exit_date_col, "exit_date_col")
    leakage_columns = {target_name, signal_column, exit_column}
    overlap = [name for name in names if name in leakage_columns]
    if overlap:
        raise ModelBundleError(
            "feature_names must not contain target/date audit columns: %s"
            % ", ".join(overlap)
        )
    required = list(names) + [target_name, signal_column, exit_column]
    missing = [name for name in required if name not in data.columns]
    if missing:
        raise ModelBundleError(
            "data is missing required columns: %s" % ", ".join(dict.fromkeys(missing))
        )
    if not is_numeric_dtype(data[target_name].dtype) or is_bool_dtype(
        data[target_name].dtype
    ):
        raise ModelBundleError("target must be numeric (not bool)")

    cutoff, cutoff_text = _asof(training_asof, "training_asof")
    signal_dates = _date_series(data[signal_column], signal_column)
    exit_dates = _date_series(data[exit_column], exit_column)
    try:
        numeric_target = data[target_name].astype(float)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ModelBundleError("target must be numeric (not bool)") from exc
    finite_target = pd.Series(
        np.isfinite(numeric_target.to_numpy(dtype=float, copy=False)),
        index=data.index,
    )
    eligible = (
        signal_dates.notna()
        & exit_dates.notna()
        & signal_dates.le(cutoff)
        & exit_dates.le(cutoff)
        & finite_target
    )
    training = data.loc[eligible]
    if training.empty:
        raise ModelBundleError(
            "no finite labels with date and exit_date known by training_asof"
        )
    training_exit_dates = exit_dates.loc[eligible]
    max_exit = training_exit_dates.max()
    if pd.isna(max_exit) or max_exit > cutoff:
        raise ModelBundleError("training labels extend beyond training_asof")

    canonical_seed = _seed(seed)
    model, resolved = _construct_model(
        canonical_model_name,
        params,
        names,
        canonical_seed,
    )
    neural_training = {}
    if canonical_model_name in _NEURAL_NAMES:
        neural_training = _fit_neural_final(
            model, training, numeric_target.loc[eligible], signal_dates.loc[eligible],
            historical_source=historical_source, calendar=calendar,
            requirement=requirement, training_asof=cutoff_text,
            label_exit_dates=training_exit_dates,
            decision_times=(None if decision_times is None else
                            pd.Series(list(decision_times), index=data.index).loc[eligible]),
        )
    else:
        model.fit(
            training.loc[:, list(names)],
            numeric_target.loc[eligible],
        )
    return _authorise_final_fit(
        FinalModelFit(
            model=model,
            model_name=canonical_model_name,
            parameters=json.loads(_canonical_json_bytes(resolved).decode("utf-8")),
            feature_names=names,
            target=target_name,
            training_asof=cutoff_text,
            max_label_exit_date=max_exit.date().isoformat(),
            seed=canonical_seed,
            training_rows=int(eligible.sum()),
            neural_training=neural_training,
        )
    )


def _resolved_model_parameters(model_name: str, model: ResearchModel) -> Dict[str, Any]:
    if model_name in _BINARY_NAMES:
        if not model.matches_registration(model_name):
            raise ModelBundleError('Binary estimator differs from named registration')
        return {key: value for key, value in model.options.items() if key not in {'random_state', 'n_jobs'}}
    if model_name in _NEURAL_NAMES:
        return {name: (list(getattr(model, name)) if name == "hidden_layers" else getattr(model, name))
                for name in _NEURAL_PARAMETERS}
    if model_name == "factor_score":
        return {
            "weights": {
                name: float(model.weights[name]) for name in model.feature_names
            },
            "normalize_by_absolute_weight": bool(
                model.normalize_by_absolute_weight
            ),
        }
    if model_name == "ridge":
        return {
            "alpha": float(model.alpha),
            "fit_intercept": bool(model.fit_intercept),
            "max_iter": int(model.max_iter),
            "tolerance": float(model.tolerance),
        }
    names = (
        (
            "n_estimators",
            "learning_rate",
            "num_leaves",
            "max_depth",
            "feature_fraction",
            "bagging_fraction",
            "bagging_freq",
            "reg_alpha",
            "reg_lambda",
            "min_child_samples",
            "n_jobs",
        )
        if model_name == "lightgbm"
        else (
            "n_estimators",
            "learning_rate",
            "max_depth",
            "min_child_weight",
            "subsample",
            "colsample_bytree",
            "reg_alpha",
            "reg_lambda",
            "gamma",
            "n_jobs",
        )
    )
    result: Dict[str, Any] = {}
    for name in names:
        value = getattr(model, name)
        if isinstance(value, (int, np.integer)) and not isinstance(value, bool):
            result[name] = int(value)
        elif isinstance(value, (float, np.floating)):
            result[name] = float(value)
        else:
            result[name] = value
    return result


def _fitted_feature_names(model: ResearchModel) -> Tuple[str, ...]:
    try:
        return tuple(model.feature_names)
    except (AttributeError, TypeError, RuntimeError) as exc:
        raise BundleIntegrityError(
            "model does not expose fitted feature_names"
        ) from exc


def _validate_fit_identity(fitted: FinalModelFit, catalog: ModelCatalogSnapshot = DEFAULT_CATALOG) -> None:
    if not isinstance(fitted, FinalModelFit):
        raise ModelBundleError("fitted must be the result of fit_final_model")
    if fitted._authority is not _FINAL_FIT_AUTHORITY or not fitted._identity_sha256:
        raise ModelBundleError("fitted must be the unmodified result of fit_final_model")
    if fitted._identity_sha256 != _final_fit_identity_sha256(fitted):
        raise ModelBundleError(
            "fitted model or its training audit fields changed after fitting"
        )
    if fitted.model_spec:
        spec, descriptor, expected = _catalog_model(fitted.model_spec, catalog)
        _check_catalog_model(fitted.model, spec, descriptor, expected,
                             fitted.feature_names, fitted.seed, fitted.parameters)
        if _json_data(asdict(descriptor.requirements(spec))) != fitted.feature_requirement:
            raise ModelBundleError("registered feature requirement has changed")
        return
    expected_class = _model_class(fitted.model_name)
    if type(fitted.model) is not expected_class:
        raise ModelBundleError("fitted model type does not match model_name")
    if not fitted.model.is_fitted:
        raise ModelBundleError("fitted model is not fitted")
    if _fitted_feature_names(fitted.model) != tuple(fitted.feature_names):
        raise ModelBundleError("fitted model feature order has changed")
    resolved = _resolved_model_parameters(fitted.model_name, fitted.model)
    if _canonical_json_bytes(resolved) != _canonical_json_bytes(fitted.parameters):
        raise ModelBundleError("fitted model parameters have changed")
    if fitted.model_name != "factor_score" and int(
        fitted.model.seed if fitted.model_name in _NEURAL_NAMES else fitted.model.random_seed
    ) != fitted.seed:
        raise ModelBundleError("fitted model seed has changed")


def _model_version(model_version: Optional[str], version: Optional[str]) -> str:
    if model_version is not None and version is not None:
        raise ModelBundleError("provide model_version or version, not both")
    value = model_version if model_version is not None else version
    if not isinstance(value, str) or not _VERSION_PATTERN.fullmatch(value):
        raise ModelBundleError(
            "model_version must be a safe 1-128 character version name"
        )
    return value


def _write_file(path: Path, payload: bytes) -> None:
    with path.open("xb") as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())


def save_model_bundle(
    fitted: FinalModelFit,
    bundle_root: Path,
    *,
    model_version: Optional[str] = None,
    version: Optional[str] = None,
    source_dataset_sha256: str,
    source_sha256: str,
    universe_version: str,
    research_contract_sha256: str,
    git_commit: str,
    catalog: ModelCatalogSnapshot = DEFAULT_CATALOG,
) -> FrozenModelBundle:
    """Atomically publish one new, never-overwritten model version directory."""

    _validate_fit_identity(fitted, catalog)
    canonical_version = _model_version(model_version, version)
    dataset_hash = _hash_value(
        "source_dataset_sha256", source_dataset_sha256, (64,)
    )
    source_hash = _hash_value("source_sha256", source_sha256, (64,))
    universe_hash = _hash_value("universe_version", universe_version, (64,))
    contract_hash = _hash_value(
        "research_contract_sha256", research_contract_sha256, (64,)
    )
    commit_hash = _hash_value("git_commit", git_commit, (40, 64))

    core: Dict[str, Any] = {
        "bundle_format_version": CATALOG_BUNDLE_FORMAT_VERSION if fitted.model_spec else (NEURAL_BUNDLE_FORMAT_VERSION if fitted.model_name in _NEURAL_NAMES else BUNDLE_FORMAT_VERSION),
        "model_name": fitted.model_name,
        "model_version": canonical_version,
        "model_type": (fitted.model_spec["model_id"] + "/" + fitted.model_spec["implementation_version"] if fitted.model_spec else (_neural_type(fitted.model_name) if fitted.model_name in _NEURAL_NAMES else _MODEL_TYPES[fitted.model_name])),
        "feature_names": list(fitted.feature_names),
        "target": fitted.target,
        "training_asof": fitted.training_asof,
        "max_label_exit_date": fitted.max_label_exit_date,
        "source_dataset_sha256": dataset_hash,
        "source_sha256": source_hash,
        "universe_version": universe_hash,
        "research_contract_sha256": contract_hash,
        "git_commit": commit_hash,
        "seed": fitted.seed,
        "parameters": json.loads(
            _canonical_json_bytes(fitted.parameters).decode("utf-8")
        ),
        "training_rows": fitted.training_rows,
        "frozen_at": _frozen_at_now(),
    }
    if fitted.training_provenance:
        core["training_provenance"] = fitted.training_provenance
    registered = bool(fitted.model_spec)
    if registered:
        core.update(model_spec=fitted.model_spec, feature_requirement=fitted.feature_requirement)
    neural = not registered and fitted.model_name in _NEURAL_NAMES
    if neural:
        core["neural_training"] = fitted.neural_training
    metadata_hash = _sha256(_canonical_json_bytes(core))

    # Never mutate the authorised FinalModelFit after its identity digest was
    # created.  Bind a serialization clone to this bundle's metadata instead.
    # This also ensures a failed/existing publication attempt cannot alter the
    # caller's fitted object.
    try:
        if registered:
            model_payload = _catalog_payload(fitted.model, metadata_hash)
            persisted_model = _restore_catalog_payload(model_payload, type(fitted.model), metadata_hash)
            spec, descriptor, expected = _catalog_model(fitted.model_spec, catalog)
            _check_catalog_model(persisted_model, spec, descriptor, expected,
                                 fitted.feature_names, fitted.seed, fitted.parameters)
        elif neural:
            model_payload = _neural_payload(fitted.model, metadata_hash)
            persisted_model = fitted.model
        else:
            persisted_model = pickle.loads(_pickle_model_for_identity(fitted.model))
            setattr(persisted_model, "_forward_bundle_metadata_sha256", metadata_hash)
            model_payload = pickle.dumps(
                persisted_model, protocol=pickle.HIGHEST_PROTOCOL
            )
    except (pickle.PickleError, TypeError, AttributeError) as exc:
        raise ModelBundleError("could not serialise fitted model") from exc
    model_hash = _sha256(model_payload)
    metadata = dict(core)
    metadata.update(
        {
            "metadata_sha256": metadata_hash,
            "model_sha256": model_hash,
            "content_sha256": _content_sha256(metadata_hash, model_hash),
        }
    )
    metadata_payload = json.dumps(
        metadata,
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
        allow_nan=False,
    ).encode("utf-8") + b"\n"

    try:
        root = assert_no_link_components(Path(bundle_root))
    except ForwardIntegrityError as exc:
        raise ModelBundleError(str(exc)) from exc
    model_parent = root / fitted.model_name
    destination = model_parent / canonical_version
    model_parent.mkdir(parents=True, exist_ok=True)
    try:
        assert_no_link_components(model_parent)
        assert_no_link_components(destination)
    except ForwardIntegrityError as exc:
        raise ModelBundleError(str(exc)) from exc
    if destination.exists() or destination.is_symlink():
        raise BundleExistsError(
            "model version already exists and cannot be overwritten: %s"
            % destination
        )

    lock_path = model_parent / (".%s.lock" % canonical_version)
    try:
        lock_descriptor = os.open(
            str(lock_path),
            os.O_CREAT | os.O_EXCL | os.O_WRONLY,
            0o600,
        )
    except FileExistsError as exc:
        raise BundleExistsError(
            "model version is already being published: %s" % canonical_version
        ) from exc
    staging = model_parent / (
        ".%s.tmp-%s" % (canonical_version, uuid.uuid4().hex)
    )
    try:
        os.write(lock_descriptor, (str(os.getpid()) + "\n").encode("ascii"))
        os.close(lock_descriptor)
        lock_descriptor = -1
        if destination.exists() or destination.is_symlink():
            raise BundleExistsError(
                "model version already exists and cannot be overwritten: %s"
                % destination
            )
        staging.mkdir(exist_ok=False)
        _write_file(staging / (NEURAL_MODEL_FILENAME if neural or registered else MODEL_FILENAME), model_payload)
        _write_file(staging / METADATA_FILENAME, metadata_payload)
        os.rename(str(staging), str(destination))
    except Exception:
        if staging.exists():
            shutil.rmtree(str(staging))
        raise
    finally:
        if lock_descriptor != -1:
            os.close(lock_descriptor)
        try:
            lock_path.unlink()
        except FileNotFoundError:
            pass

    return FrozenModelBundle(
        model=persisted_model,
        metadata=metadata,
        path=destination,
    )


def _unique_object(pairs: Sequence[Tuple[str, Any]]) -> Dict[str, Any]:
    result: Dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise BundleIntegrityError("metadata contains duplicate key: %s" % key)
        result[key] = value
    return result


def _read_metadata(path: Path) -> Dict[str, Any]:
    try:
        payload = path.read_text(encoding="utf-8")
        metadata = json.loads(payload, object_pairs_hook=_unique_object)
    except BundleIntegrityError:
        raise
    except (OSError, UnicodeError, ValueError, TypeError) as exc:
        raise BundleIntegrityError("metadata.json is not valid UTF-8 JSON") from exc
    if not isinstance(metadata, dict):
        raise BundleIntegrityError("metadata.json must contain one object")
    fields = set(metadata)
    expected = _ALL_METADATA_FIELDS | (
        {"neural_training"} if metadata.get("bundle_format_version") == NEURAL_BUNDLE_FORMAT_VERSION else set())
    if metadata.get("bundle_format_version") == CATALOG_BUNDLE_FORMAT_VERSION:
        expected = expected | {"model_spec", "feature_requirement", "training_provenance"}
    if "training_provenance" in fields:
        expected = expected | {"training_provenance"}
    missing = sorted(expected.difference(fields))
    extra = sorted(fields.difference(expected))
    if missing or extra:
        details = []
        if missing:
            details.append("missing: %s" % ", ".join(missing))
        if extra:
            details.append("unexpected: %s" % ", ".join(extra))
        raise BundleIntegrityError(
            "metadata fields do not match bundle schema (%s)" % "; ".join(details)
        )
    return metadata


def _validate_metadata(metadata: Mapping[str, Any], path: Path, catalog: ModelCatalogSnapshot = DEFAULT_CATALOG) -> Dict[str, Any]:
    registered = metadata["bundle_format_version"] == CATALOG_BUNDLE_FORMAT_VERSION
    neural = metadata["bundle_format_version"] == NEURAL_BUNDLE_FORMAT_VERSION
    if metadata["bundle_format_version"] not in (BUNDLE_FORMAT_VERSION, NEURAL_BUNDLE_FORMAT_VERSION, CATALOG_BUNDLE_FORMAT_VERSION):
        raise BundleIntegrityError("unsupported bundle_format_version")
    model_name = metadata["model_name"]
    if not isinstance(model_name, str) or (not registered and model_name not in (_NEURAL_NAMES if neural else _MODEL_NAMES)):
        raise BundleIntegrityError("metadata model_name is invalid")
    version = metadata["model_version"]
    if not isinstance(version, str) or not _VERSION_PATTERN.fullmatch(version):
        raise BundleIntegrityError("metadata model_version is invalid")
    if path.name != version:
        raise BundleIntegrityError("version directory name does not match metadata")
    if registered:
        try:
            spec, descriptor, expected = _catalog_model(metadata["model_spec"], catalog)
            identity_matches = (spec.model_id == model_name
                and metadata["model_type"] == spec.model_id + "/" + spec.implementation_version
                and _spec_data(spec) == metadata["model_spec"]
                and _json_data(asdict(descriptor.requirements(spec))) == metadata["feature_requirement"]
                and tuple(ref.column for ref in spec.features) == tuple(metadata["feature_names"])
                and (spec.seed is None or spec.seed == metadata["seed"])
                and _json_data(descriptor.effective_parameters(expected)) == metadata["parameters"])
            if not identity_matches:
                raise ModelBundleError("registered specification does not match metadata")
        except (ValueError, TypeError, KeyError) as exc:
            raise BundleIntegrityError("invalid registered model specification") from exc
    if not registered and metadata["model_type"] != (_neural_type(model_name) if neural else _MODEL_TYPES[model_name]):
        raise BundleIntegrityError("metadata model_name and model_type do not match")
    try:
        names = _feature_names(metadata["feature_names"])
        target = _name(metadata["target"], "target")
        _, training_asof = _asof(metadata["training_asof"], "training_asof")
        _, max_exit = _asof(
            metadata["max_label_exit_date"], "max_label_exit_date"
        )
        if training_asof != metadata["training_asof"]:
            raise ModelBundleError("training_asof is not canonical")
        if max_exit != metadata["max_label_exit_date"]:
            raise ModelBundleError("max_label_exit_date is not canonical")
        if max_exit > training_asof:
            raise ModelBundleError("max_label_exit_date exceeds training_asof")
        dataset_hash = _hash_value(
            "source_dataset_sha256", metadata["source_dataset_sha256"], (64,)
        )
        source_hash = _hash_value(
            "source_sha256", metadata["source_sha256"], (64,)
        )
        universe_hash = _hash_value(
            "universe_version", metadata["universe_version"], (64,)
        )
        contract_hash = _hash_value(
            "research_contract_sha256",
            metadata["research_contract_sha256"],
            (64,),
        )
        commit_hash = _hash_value("git_commit", metadata["git_commit"], (40, 64))
        frozen_at = _validate_frozen_at(metadata["frozen_at"])
        seed = _seed(metadata["seed"])
        rows = metadata["training_rows"]
        if isinstance(rows, bool) or not isinstance(rows, int) or rows <= 0:
            raise ModelBundleError("training_rows must be a positive integer")
        if not isinstance(metadata["parameters"], dict):
            raise ModelBundleError("parameters must be an object")
        _canonical_json_bytes(metadata["parameters"])
        metadata_hash = _hash_value(
            "metadata_sha256", metadata["metadata_sha256"], (64,)
        )
        model_hash = _hash_value("model_sha256", metadata["model_sha256"], (64,))
        content_hash = _hash_value(
            "content_sha256", metadata["content_sha256"], (64,)
        )
    except ModelBundleError as exc:
        raise BundleIntegrityError(str(exc)) from exc

    canonical = dict(metadata)
    canonical.update(
        {
            "feature_names": list(names),
            "target": target,
            "training_asof": training_asof,
            "max_label_exit_date": max_exit,
            "source_dataset_sha256": dataset_hash,
            "source_sha256": source_hash,
            "universe_version": universe_hash,
            "research_contract_sha256": contract_hash,
            "git_commit": commit_hash,
            "frozen_at": frozen_at,
            "seed": seed,
            "metadata_sha256": metadata_hash,
            "model_sha256": model_hash,
            "content_sha256": content_hash,
        }
    )
    core = {name: canonical[name] for name in _CORE_METADATA_FIELDS}
    if "training_provenance" in canonical:
        core["training_provenance"] = canonical["training_provenance"]
    if neural:
        core["neural_training"] = canonical["neural_training"]
    if registered:
        core.update(model_spec=canonical["model_spec"], feature_requirement=canonical["feature_requirement"])
    actual_metadata_hash = _sha256(_canonical_json_bytes(core))
    if actual_metadata_hash != metadata_hash:
        raise BundleIntegrityError("metadata_sha256 does not match metadata content")
    if _content_sha256(metadata_hash, model_hash) != content_hash:
        raise BundleIntegrityError("content_sha256 does not match bundle digests")
    return canonical


def load_model_bundle(
    bundle_path: Path,
    *,
    expected_model_name: Optional[str] = None,
    expected_feature_names: Optional[Sequence[str]] = None,
    expected_source_sha256: Optional[str] = None,
    catalog: ModelCatalogSnapshot = DEFAULT_CATALOG,
) -> FrozenModelBundle:
    """Load and verify a trusted local forward-model bundle.

    Hashes and the complete two-file layout are checked before unpickling.  The
    loaded class, fitted state, parameter values, seed, and exact feature order
    are then checked against metadata.
    """

    try:
        path = assert_no_link_components(Path(bundle_path))
    except ForwardIntegrityError as exc:
        raise BundleIntegrityError(str(exc)) from exc
    if path.is_symlink() or not path.is_dir():
        raise BundleIntegrityError("bundle_path must be a local directory")
    try:
        entries = list(path.iterdir())
    except OSError as exc:
        raise BundleIntegrityError("bundle directory cannot be read") from exc
    names = {entry.name for entry in entries}
    raw_metadata = _read_metadata(path / METADATA_FILENAME)
    neural = raw_metadata["bundle_format_version"] == NEURAL_BUNDLE_FORMAT_VERSION
    registered = raw_metadata["bundle_format_version"] == CATALOG_BUNDLE_FORMAT_VERSION
    filename = NEURAL_MODEL_FILENAME if neural or registered else MODEL_FILENAME
    expected_files = {filename, METADATA_FILENAME}
    if names != expected_files:
        missing = sorted(expected_files.difference(names))
        extra = sorted(names.difference(expected_files))
        details = []
        if missing:
            details.append("missing files: %s" % ", ".join(missing))
        if extra:
            details.append("unexpected files: %s" % ", ".join(extra))
        raise BundleIntegrityError(
            "bundle must contain exactly model.pkl and metadata.json (%s)"
            % "; ".join(details)
        )
    for entry in entries:
        if entry.is_symlink() or not entry.is_file():
            raise BundleIntegrityError("bundle files must be regular local files")

    metadata = _validate_metadata(
        raw_metadata,
        path,
        catalog,
    )
    if expected_model_name is not None:
        requested_name = _name(expected_model_name, "expected_model_name")
        if requested_name != metadata["model_name"]:
            raise BundleIntegrityError("loaded model_name does not match expectation")
    if expected_feature_names is not None:
        requested_features = _feature_names(expected_feature_names)
        if requested_features != tuple(metadata["feature_names"]):
            raise BundleIntegrityError(
                "loaded feature order does not match expectation"
            )
    if expected_source_sha256 is not None:
        requested_source = _hash_value(
            "expected_source_sha256", expected_source_sha256, (64,)
        )
        if requested_source != metadata["source_sha256"]:
            raise BundleIntegrityError(
                "loaded source digest does not match the current research code"
            )

    try:
        model_payload = (path / filename).read_bytes()
    except OSError as exc:
        raise BundleIntegrityError("model.pkl cannot be read") from exc
    if _sha256(model_payload) != metadata["model_sha256"]:
        raise BundleIntegrityError("model_sha256 does not match model.pkl")

    if registered:
        try:
            spec, descriptor, expected = _catalog_model(metadata["model_spec"], catalog)
            model = _restore_catalog_payload(model_payload, type(expected), metadata["metadata_sha256"])
            _check_catalog_model(model, spec, descriptor, expected, metadata["feature_names"],
                                 metadata["seed"], metadata["parameters"])
        except (ValueError, TypeError, OSError, KeyError, zipfile.BadZipFile) as exc:
            raise BundleIntegrityError("invalid registered model artifact") from exc
        return FrozenModelBundle(model=model, metadata=metadata, path=path)
    if neural:
        return _load_neural_bundle(path, metadata)

    # Do not move this before the file hash check.  Pickle is only appropriate
    # for the trusted local store documented by this module.
    try:
        model = pickle.loads(model_payload)
    except Exception as exc:
        raise BundleIntegrityError("model.pkl could not be deserialised") from exc
    expected_class = _model_class(metadata["model_name"])
    if type(model) is not expected_class:
        raise BundleIntegrityError("model.pkl type does not match model_name")
    if not model.is_fitted:
        raise BundleIntegrityError("model.pkl does not contain a fitted model")
    if getattr(model, "_forward_bundle_metadata_sha256", None) != metadata[
        "metadata_sha256"
    ]:
        raise BundleIntegrityError("model.pkl is not bound to this metadata")
    if _fitted_feature_names(model) != tuple(metadata["feature_names"]):
        raise BundleIntegrityError(
            "model feature order does not match metadata feature_names"
        )
    resolved = _resolved_model_parameters(metadata["model_name"], model)
    if _canonical_json_bytes(resolved) != _canonical_json_bytes(
        metadata["parameters"]
    ):
        raise BundleIntegrityError("model parameters do not match metadata")
    if metadata["model_name"] != "factor_score" and int(model.random_seed) != metadata[
        "seed"
    ]:
        raise BundleIntegrityError("model seed does not match metadata")

    return FrozenModelBundle(model=model, metadata=metadata, path=path)


def fit_and_save_model_bundle(
    data: pd.DataFrame,
    bundle_root: Path,
    *,
    model_name: str,
    params: Mapping[str, Any],
    feature_names: Sequence[str],
    target: str,
    training_asof: object,
    source_dataset_sha256: str,
    source_sha256: str,
    universe_version: str,
    research_contract_sha256: str,
    git_commit: str,
    model_version: Optional[str] = None,
    version: Optional[str] = None,
    seed: int = 42,
    date_col: str = "date",
    exit_date_col: str = "exit_date",
    historical_source: object = None,
    calendar: object = None,
    requirement: object = None,
    decision_times: object = None,
) -> FrozenModelBundle:
    """Fit and atomically publish one explicit forward model specification."""

    fitted = fit_final_model(
        data,
        model_name=model_name,
        params=params,
        feature_names=feature_names,
        target=target,
        training_asof=training_asof,
        seed=seed,
        date_col=date_col,
        exit_date_col=exit_date_col,
        historical_source=historical_source,
        calendar=calendar,
        requirement=requirement,
        decision_times=decision_times,
    )
    return save_model_bundle(
        fitted,
        bundle_root,
        model_version=model_version,
        version=version,
        source_dataset_sha256=source_dataset_sha256,
        source_sha256=source_sha256,
        universe_version=universe_version,
        research_contract_sha256=research_contract_sha256,
        git_commit=git_commit,
    )


_NEURAL_PARAMETERS = (
    "hidden_layers", "hidden_size", "num_layers", "sequence_length", "dropout",
    "learning_rate", "max_epochs", "batch_size", "device", "n_jobs",
)


def _neural_type(name):
    return "factorlab.models.neural." + ("MLPResearchModel" if name == "mlp" else "GRUResearchModel")


def _neural_payload(model, metadata_hash=None):
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / NEURAL_MODEL_FILENAME
        model.save(path)
        payload = path.read_bytes()
    source = zipfile.ZipFile(io.BytesIO(payload))
    output = io.BytesIO()
    with source, zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name in sorted(source.namelist()):
            value = source.read(name)
            if name == "manifest.json":
                manifest = json.loads(value)
                if metadata_hash is not None:
                    manifest["forward_metadata_sha256"] = metadata_hash
                value = _canonical_json_bytes(manifest)
            # Fixed timestamps make authorization independent of serialization time.
            archive.writestr(zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0)), value)
    return output.getvalue()


def _neural_audit(model):
    with zipfile.ZipFile(io.BytesIO(_neural_payload(model))) as archive:
        manifest = json.loads(archive.read("manifest.json"))
    return {name: manifest[name] for name in (
        "config", "dependencies", "preprocessing", "best_epoch", "evals_result")}


def _neural_identity(model):
    digest = hashlib.sha256(_canonical_json_bytes(_neural_audit(model)))
    for name, tensor in sorted(model._model.state_dict().items()):
        value = tensor.detach().cpu().numpy()
        digest.update(_canonical_json_bytes([name, str(value.dtype), list(value.shape)]))
        digest.update(value.tobytes())
    return digest.hexdigest()


def _fit_neural_final(model, training, labels, dates, *, historical_source,
                      calendar, requirement, decision_times, training_asof,
                      label_exit_dates):
    from factorlab.models.base import TrainingRequest

    inputs = training.loc[:, list(model.feature_names)]
    if model._sequence:
        from factorlab.dataset.sampling import HistorySampler
        if historical_source is None or calendar is None or requirement is None:
            raise ModelBundleError("GRU requires historical_source, calendar and requirement")
        if (tuple(requirement.ordered_columns) != tuple(model.feature_names)
                or requirement.representation != "sequence"
                or requirement.sequence_length != model.sequence_length):
            raise ModelBundleError("GRU requirement does not match input geometry")
        keys = pd.MultiIndex.from_arrays([dates, training["symbol"]], names=["date", "symbol"])
        inputs = HistorySampler(historical_source, calendar=calendar, requirement=requirement).sample(
            keys, role="train", decision_times=decision_times)
        labels = pd.Series(labels.to_numpy(), index=keys)
    # The inclusive historical cutoff was enforced before constructing inputs.
    dataset_identity = _sha256(pd.util.hash_pandas_object(training, index=True).to_numpy().tobytes())
    if model._sequence:
        digest = hashlib.sha256(dataset_identity.encode("ascii"))
        digest.update(inputs.values.tobytes())
        digest.update(inputs.mask.tobytes())
        digest.update(inputs.history_dates.tobytes())
        dataset_identity = digest.hexdigest()
    result = model.train(TrainingRequest(
        X=inputs, y=labels, dataset_identity=dataset_identity,
        input_layout="sequence" if model._sequence else "tabular",
        feature_identity=tuple(model.feature_names)))
    result = replace(result, decision_cutoff=training_asof)
    model.training_result_ = result
    model.training_context_.update({
        "decision_cutoff": training_asof,
        "mature_label_boundary": training_asof,
        "max_label_exit": str(label_exit_dates.max()),
        "training_window": [str(dates.min()), str(dates.max())],
        "validation_window": None,
    })
    audit = _neural_audit(model)
    audit.update({
        "training_result": asdict(result),
        "training_input_sha256": dataset_identity,
        "training_window": [dates.min().date().isoformat(), dates.max().date().isoformat()],
        "validation_window": None,
        "requirement": None if requirement is None else asdict(requirement),
        "input_geometry": {"features": list(model.feature_names),
                           "sequence_length": model.sequence_length if model._sequence else 1,
                           "channels": 2 * len(model.feature_names)},
    })
    return audit


def _load_neural_bundle(path, metadata):
    artifact = path / NEURAL_MODEL_FILENAME
    try:
        with zipfile.ZipFile(artifact) as archive:
            manifest = json.loads(archive.read("manifest.json"))
        if manifest.get("forward_metadata_sha256") != metadata["metadata_sha256"]:
            raise BundleIntegrityError("neural artifact is not bound to this metadata")
        audit = metadata["neural_training"]
        for name in ("config", "dependencies", "preprocessing", "best_epoch", "evals_result"):
            if _canonical_json_bytes(manifest[name]) != _canonical_json_bytes(audit[name]):
                raise BundleIntegrityError("neural training state does not match metadata")
        model = _model_class(metadata["model_name"]).load(artifact)
        if tuple(model.feature_names) != tuple(metadata["feature_names"]) or model.seed != metadata["seed"]:
            raise BundleIntegrityError("neural feature or seed identity mismatch")
        parameters = dict(metadata["parameters"])
        actual = _resolved_model_parameters(metadata["model_name"], model)
        # Artifacts restore on CPU independently of the original training device.
        actual["device"] = manifest["config"]["device"]
        if _canonical_json_bytes(actual) != _canonical_json_bytes(parameters):
            raise BundleIntegrityError("neural parameters do not match metadata")
    except BundleIntegrityError:
        raise
    except (KeyError, ValueError, TypeError, OSError, RuntimeError, zipfile.BadZipFile) as exc:
        raise BundleIntegrityError("invalid neural model artifact") from exc
    return FrozenModelBundle(model=model, metadata=metadata, path=path)


__all__ = [
    "BUNDLE_FORMAT_VERSION",
    "BundleExistsError",
    "BundleIntegrityError",
    "FinalModelFit",
    "FrozenModelBundle",
    "METADATA_FILENAME",
    "MODEL_FILENAME",
    "ModelBundleError",
    "fit_and_save_model_bundle",
    "fit_final_model",
    "freeze_trained_model",
    "load_model_bundle",
    "save_model_bundle",
]
