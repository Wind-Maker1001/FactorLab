"""FactorLab long-table dataset construction."""

__all__ = ["DatasetBuildOptions", "DatasetBuilder"]


def __getattr__(name):
    if name in __all__:
        from . import builder
        return getattr(builder, name)
    raise AttributeError(name)
