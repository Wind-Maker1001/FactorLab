"""Alpaca official Paper Trading integration."""
from importlib import import_module
from typing import TYPE_CHECKING

from .models import AlpacaAccount

if TYPE_CHECKING:
    from .adapter import AlpacaAdapter, OrderNotFound
    from .http import (
        AlpacaConfig, AlpacaError, AuthenticationError, OutcomeUnknown, PaperHTTP,
        PermissionDenied, RateLimited, ServiceError,
    )
    from .storage import AlpacaStore

__all__ = ["AlpacaAdapter", "AlpacaAccount", "AlpacaConfig", "AlpacaStore", "PaperHTTP",
           "AlpacaError", "AuthenticationError", "PermissionDenied", "RateLimited",
           "ServiceError", "OutcomeUnknown", "OrderNotFound"]


def __getattr__(name: str):
    if name in ('AlpacaAdapter', 'OrderNotFound'):
        module = '.adapter'
    elif name == 'AlpacaStore':
        module = '.storage'
    elif name in __all__:
        module = '.http'
    else:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(module, __name__), name)
    globals()[name] = value
    return value


def __dir__():
    return sorted(set(globals()).union(__all__))
