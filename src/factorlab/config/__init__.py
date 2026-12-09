"""Public configuration API for Qbot FactorLab."""

from factorlab.config.models import (
    BacktestConfig,
    CacheConfig,
    DataConfig,
    EvaluationConfig,
    FactorScoreConfig,
    FeesConfig,
    ForwardConfig,
    InferenceConfig,
    LightGBMConfig,
    LightGBMParameters,
    LabelConfig,
    MarketRegimeConfig,
    ModelsConfig,
    NetworkConfig,
    PathsConfig,
    PortfolioConfig,
    PriceLimitPeriod,
    PreprocessingConfig,
    ProjectConfig,
    ResearchConfig,
    RidgeConfig,
    StampDutyPeriod,
    UniverseConfig,
    ValidationConfig,
    XGBoostConfig,
    XGBoostParameters,
)

__all__ = [
    "BacktestConfig",
    "CacheConfig",
    "DataConfig",
    "EvaluationConfig",
    "FactorScoreConfig",
    "FeesConfig",
    "ForwardConfig",
    "InferenceConfig",
    "LightGBMConfig",
    "LightGBMParameters",
    "LabelConfig",
    "MarketRegimeConfig",
    "ModelsConfig",
    "NetworkConfig",
    "PathsConfig",
    "PortfolioConfig",
    "PriceLimitPeriod",
    "PreprocessingConfig",
    "ProjectConfig",
    "ResearchConfig",
    "RidgeConfig",
    "StampDutyPeriod",
    "UniverseConfig",
    "ValidationConfig",
    "XGBoostConfig",
    "XGBoostParameters",
    "discover_repository_root",
    "load_config",
]


def __getattr__(name: str):
    if name in {"load_config", "discover_repository_root"}:
        from factorlab.config import loader

        return getattr(loader, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | set(__all__))
