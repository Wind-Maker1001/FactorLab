"""Centered, labeled covariance estimators and statistical risk operators."""
from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd

from ._contracts import _hash, _invalid, _labels, _timestamp


def _psd(matrix):
    if matrix.ndim != 2 or matrix.shape[0] != matrix.shape[1] or not np.isfinite(matrix).all():
        _invalid("covariance must be a finite square matrix")
    tolerance = 1e-10 * max(float(np.max(np.abs(matrix))), np.finfo(float).tiny)
    if np.max(np.abs(matrix-matrix.T)) > tolerance:
        _invalid("covariance must be symmetric")
    matrix = (matrix+matrix.T)/2
    values, vectors = np.linalg.eigh(matrix)
    if values.min() < -tolerance:
        _invalid("covariance must be positive semidefinite")
    if values.min() < 0:
        matrix = (vectors*np.maximum(values, 0)) @ vectors.T
    return matrix, tolerance


@dataclass(frozen=True)
class RiskMetadata:
    """One-period decimal-return risk, with explicit estimator identity."""

    as_of: object
    return_period: str = "daily"
    method: str = "supplied"
    version: str = "1"
    observations: int | None = None
    training_start: str | None = None
    training_end: str | None = None
    missing: str = "reject"
    dropped_observations: int = 0
    ddof: int | None = None
    shrinkage: float | None = None
    target: str | None = None
    centered: bool = True

    def __post_init__(self):
        object.__setattr__(self, "as_of", str(_timestamp(self.as_of)))
        if not self.return_period or not self.method or not self.version:
            _invalid("risk period, method and version are required")
        if self.training_end is not None and _timestamp(self.training_end) > _timestamp(self.as_of):
            _invalid("risk training end must not exceed as_of")


class DenseRisk:
    """Validated dense covariance; canonical symbols, no inverse or hidden ridge."""

    def __init__(self, covariance: pd.DataFrame, metadata: RiskMetadata):
        if (not isinstance(covariance, pd.DataFrame) or not _labels(covariance.index)
                or not _labels(covariance.columns) or not len(covariance)
                or set(covariance.index) != set(covariance.columns)):
            _invalid("covariance requires matching unique asset labels")
        self.symbols = tuple(sorted(covariance.index))
        try:
            matrix = covariance.loc[list(self.symbols), list(self.symbols)].to_numpy(dtype=float)
        except (ValueError, TypeError):
            _invalid("covariance must be numeric")
        self._matrix, self.roundoff_tolerance = _psd(matrix)
        self._matrix.setflags(write=False)
        self.metadata = metadata

    def matvec(self, vector):
        return self._matrix @ vector

    def variance(self, vector):
        return float(vector @ self.matvec(vector))

    @property
    def diagonal(self):
        return self._matrix.diagonal().copy()

    @property
    def storage_bytes(self):
        return self._matrix.nbytes

    def to_dense(self):
        return pd.DataFrame(self._matrix.copy(), index=self.symbols, columns=self.symbols)

    def record(self):
        return {"symbols": self.symbols, "metadata": asdict(self.metadata),
                "covariance": self._matrix.tolist()}

    @property
    def identity(self):
        return _hash(self.record())


class StatisticalRisk:
    """Σ=B F Bᵀ+diag(D); PCA factors have no economic style interpretation.

    B rows are assets and columns are statistical factors. F uses the same factor
    labels on both axes; D is nonnegative one-period idiosyncratic variance.
    All quadratic operations retain the decomposed representation.
    """

    def __init__(self, loadings: pd.DataFrame, factor_covariance: pd.DataFrame,
                 residual_variance: pd.Series, metadata: RiskMetadata):
        if (not isinstance(loadings, pd.DataFrame) or not len(loadings)
                or not _labels(loadings.index) or not _labels(loadings.columns)
                or not len(loadings.columns)):
            _invalid("statistical loadings require unique asset and factor labels")
        self.symbols = tuple(sorted(loadings.index))
        self.factors = tuple(sorted(loadings.columns))
        if (not isinstance(factor_covariance, pd.DataFrame)
                or not _labels(factor_covariance.index) or not _labels(factor_covariance.columns)
                or set(factor_covariance.index) != set(self.factors)
                or set(factor_covariance.columns) != set(self.factors)):
            _invalid("factor covariance labels must match loadings")
        from ._contracts import _vector
        try:
            self._b = loadings.loc[list(self.symbols), list(self.factors)].to_numpy(dtype=float, copy=True)
            f = factor_covariance.loc[list(self.factors), list(self.factors)].to_numpy(dtype=float)
        except (TypeError, ValueError):
            _invalid("statistical risk inputs must be numeric")
        if not np.isfinite(self._b).all():
            _invalid("loadings must be finite")
        self._f, self.roundoff_tolerance = _psd(f)
        self._d = _vector(residual_variance, self.symbols, "residual variance").copy()
        if (self._d < 0).any():
            _invalid("residual variance must be nonnegative")
        for array in (self._b, self._f, self._d):
            array.setflags(write=False)
        self.metadata = metadata

    def matvec(self, vector):
        return self._b @ (self._f @ (self._b.T @ vector)) + self._d*vector

    def variance(self, vector):
        projected = self._b.T @ vector
        return float(projected @ self._f @ projected + (vector*self._d) @ vector)

    @property
    def diagonal(self):
        return np.einsum("ij,ij->i", self._b @ self._f, self._b) + self._d

    @property
    def storage_bytes(self):
        return self._b.nbytes+self._f.nbytes+self._d.nbytes

    @property
    def loadings(self):
        return pd.DataFrame(self._b.copy(), index=self.symbols, columns=self.factors)

    @property
    def factor_covariance(self):
        return pd.DataFrame(self._f.copy(), index=self.factors, columns=self.factors)

    @property
    def residual_variance(self):
        return pd.Series(self._d.copy(), index=self.symbols)

    def to_dense(self):
        return pd.DataFrame(self._b @ self._f @ self._b.T + np.diag(self._d),
                            index=self.symbols, columns=self.symbols)

    def record(self):
        return {"symbols": self.symbols, "factors": self.factors, "metadata": asdict(self.metadata),
                "loadings": self._b.tolist(), "factor_covariance": self._f.tolist(),
                "residual_variance": self._d.tolist()}

    @property
    def identity(self):
        return _hash(self.record())


def estimate_risk(returns: pd.DataFrame, *, method="sample", as_of=None,
                  return_period="daily", shrinkage=0., factors=5, missing="reject"):
    """Estimate from a caller-selected training window of simple decimal returns.

    Sample/fixed/PCA use n-1; LW/OAS use centered MLE n and μI as target.
    OAS is sklearn's documented large-p approximation (omits 2/p), identified
    separately from Chen et al.'s finite-p formula. NaNs may only be rejected or
    explicitly removed as complete rows; infinity is always invalid.
    """
    if (not isinstance(returns, pd.DataFrame) or not len(returns.columns)
            or not _labels(returns.columns) or not isinstance(returns.index, pd.DatetimeIndex)
            or returns.index.hasnans or not returns.index.is_unique
            or not returns.index.is_monotonic_increasing or len(returns) < 2):
        _invalid("returns require unique assets and at least two ordered timestamps")
    if method not in {"sample", "fixed", "ledoit_wolf", "oas", "pca"}:
        _invalid("unknown risk estimator")
    if missing not in {"reject", "complete_rows"}:
        _invalid("missing policy must be reject or complete_rows")
    cutoff = _timestamp(returns.index[-1] if as_of is None else as_of)
    if _timestamp(returns.index[-1]) > cutoff:
        _invalid("future returns are forbidden")
    names = tuple(sorted(returns.columns))
    try:
        x = returns.loc[:, list(names)].to_numpy(dtype=float, copy=True)
    except (TypeError, ValueError):
        _invalid("returns must be numeric")
    if np.isinf(x).any():
        _invalid("returns must not contain infinity")
    complete = ~np.isnan(x).any(axis=1)
    if not complete.all() and missing == "reject":
        _invalid("returns must be complete and finite")
    dates = returns.index[complete]
    x = x[complete]
    n, p = x.shape
    if n < 2:
        _invalid("at least two complete observations required")
    x -= x.mean(axis=0)
    ddof = 0 if method in {"ledoit_wolf", "oas"} else 1
    alpha, target, version = None, None, "1"
    if method in {"ledoit_wolf", "oas"}:
        import sklearn
        from sklearn.covariance import ledoit_wolf, oas
        estimator = ledoit_wolf if method == "ledoit_wolf" else oas
        matrix, alpha = estimator(x, assume_centered=True)
        alpha = float(alpha)
        target = "mean_variance_identity"
        version = f"sklearn-{sklearn.__version__}" + (":oas-large-p" if method == "oas" else ":lw-2004")
    elif method == "pca":
        if isinstance(factors, bool) or not isinstance(factors, int) or not 1 <= factors <= min(n-1, p):
            _invalid("PCA factors must be between 1 and min(observations-1, assets)")
        _, singular, vt = np.linalg.svd(x, full_matrices=False)
        b = vt[:factors].T.copy()
        # Fix the arbitrary SVD sign for a reproducible input identity.
        pivots = np.argmax(np.abs(b), axis=0)
        b *= np.where(b[pivots, np.arange(factors)] < 0, -1., 1.)
        f = np.diag(singular[:factors]**2/(n-1))
        residual = x-(x @ b) @ b.T
        d = np.sum(residual**2, axis=0)/(n-1)
    else:
        matrix = np.atleast_2d(x.T @ x/(n-1))
        if method == "fixed":
            if not np.isfinite(shrinkage) or not 0 <= shrinkage <= 1:
                _invalid("fixed shrinkage must lie in [0,1]")
            alpha, target = float(shrinkage), "sample_diagonal"
            matrix = (1-alpha)*matrix+alpha*np.diag(np.diag(matrix))
    metadata = RiskMetadata(as_of=str(cutoff), return_period=return_period, method=method,
        version=version, observations=n, training_start=str(_timestamp(dates[0])),
        training_end=str(_timestamp(dates[-1])), missing=missing,
        dropped_observations=int((~complete).sum()), ddof=ddof, shrinkage=alpha, target=target)
    if method == "pca":
        labels = [f"PC{i+1:03d}" for i in range(factors)]
        return StatisticalRisk(pd.DataFrame(b, index=names, columns=labels),
            pd.DataFrame(f, index=labels, columns=labels), pd.Series(d, index=names), metadata)
    return DenseRisk(pd.DataFrame(matrix, index=names, columns=names), metadata)
