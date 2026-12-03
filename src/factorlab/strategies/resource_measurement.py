"""Optional nested resource stages within the current isolated worker receipt."""
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar


_observer = ContextVar('strategy_resource_observer', default=None)


def stage(name):
    """Measure a named stage when a worker observer is active, otherwise do nothing."""
    observer = _observer.get()
    return nullcontext() if observer is None else observer.stage(name)


@contextmanager
def observe(observer):
    """Bind the worker receipt for this execution context and restore its predecessor."""
    token = _observer.set(observer)
    try:
        yield
    finally:
        _observer.reset(token)
