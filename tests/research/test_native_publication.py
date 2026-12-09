"""Publication races use distinct spawned processes and completed private builds."""
from concurrent.futures import ProcessPoolExecutor
from importlib import import_module
from multiprocessing import get_context
from pathlib import Path
import os
import subprocess
from unittest.mock import patch

import pytest

from factorlab.compute.native_publication import publish_native


ADAPTERS = [
    ('factorlab.compute.covariance_native', 'library', 'covariance'),
    ('factorlab.research.grid_simulation.native', '_library', 'grid'),
    ('factorlab.research.external_validation.tier2_native', 'library', 'tier2'),
]


class _Function:
    pass


class _Library:
    def __init__(self, path):
        self._name = path
        self.rolling_covariance = _Function()
        self.grid_cpu = _Function()
        self.tier2_accounts = _Function()


def _adapter_worker(arguments):
    module_name, function_name, root, barrier, failure = arguments
    module = import_module(module_name)
    function = getattr(module, function_name)
    function.cache_clear()
    compilations = 0
    loader = module.ctypes.CDLL if failure == 'corrupt' else _Library

    def compile_output(command, *, check):
        nonlocal compilations
        assert check is True
        compilations += 1
        output = Path(command[command.index('-o') + 1])
        output.write_bytes(b'complete native artifact')
        barrier.wait(timeout=30)
        if failure is True:
            raise subprocess.CalledProcessError(1, command)

    with patch.object(module.tempfile, 'gettempdir', return_value=root), \
         patch.object(module, 'version', return_value='test-compiler'), \
         patch.object(module.subprocess, 'run', compile_output), \
         patch.object(module.ctypes, 'CDLL', loader):
        try:
            loaded = function()
        except subprocess.CalledProcessError:
            return os.getpid(), compilations, 'failed'
        except OSError:
            if failure != 'corrupt':
                raise
            return os.getpid(), compilations, 'corrupt'
    return os.getpid(), compilations, loaded._name


@pytest.mark.parametrize('module_name,function_name,stem', ADAPTERS)
@pytest.mark.parametrize('failure', [False, True, 'corrupt'])
def test_two_process_adapter_publication(tmp_path, module_name, function_name, stem, failure):
    context = get_context('spawn')
    with context.Manager() as manager:
        barrier = manager.Barrier(2)
        arguments = (module_name, function_name, str(tmp_path), barrier, failure)
        with ProcessPoolExecutor(2, mp_context=context) as pool:
            results = list(pool.map(_adapter_worker, [arguments, arguments]))
    assert results[0][0] != results[1][0]
    assert [result[1] for result in results] == [1, 1]
    cache_roots = list((tmp_path / f'factorlab-{stem}-native').iterdir())
    assert len(cache_roots) == 1
    if failure == 'corrupt':
        assert [result[2] for result in results] == ['corrupt', 'corrupt']
        targets = list(cache_roots[0].iterdir())
        assert len(targets) == 1
        assert targets[0].read_bytes() == b'complete native artifact'
    elif failure:
        assert [result[2] for result in results] == ['failed', 'failed']
        assert list(cache_roots[0].iterdir()) == []
    else:
        assert results[0][2] == results[1][2]
        target = Path(results[0][2])
        assert target.read_bytes() == b'complete native artifact'
        assert list(cache_roots[0].iterdir()) == [target]


@pytest.mark.parametrize('module_name,function_name,stem', ADAPTERS)
def test_corrupt_cache_propagates_load_failure(tmp_path, monkeypatch, module_name, function_name, stem):
    module = import_module(module_name)
    function = getattr(module, function_name)
    function.cache_clear()
    monkeypatch.setattr(module.tempfile, 'gettempdir', lambda: str(tmp_path))
    monkeypatch.setattr(module, 'version', lambda _: 'test-compiler')
    targets = []

    def corrupt_publication(target, build):
        target.parent.mkdir(parents=True)
        target.write_bytes(b'corrupt library')
        targets.append(target)
        publish_native(target, build)

    def unexpected_compile(*args, **kwargs):
        pytest.fail('existing corrupt cache must not be silently rebuilt')

    monkeypatch.setattr(module, 'publish_native', corrupt_publication)
    monkeypatch.setattr(module.subprocess, 'run', unexpected_compile)
    try:
        with pytest.raises(OSError):
            function()
        assert targets[0].read_bytes() == b'corrupt library'
    finally:
        function.cache_clear()


def test_publication_error_propagates_and_cleans_private_output(tmp_path, monkeypatch):
    target = tmp_path / 'kernel.so'

    def deny_link(*args):
        raise PermissionError('publication denied')

    monkeypatch.setattr(Path, 'hardlink_to', deny_link)
    with pytest.raises(PermissionError, match='publication denied'):
        publish_native(target, lambda output: output.write_bytes(b'complete'))
    assert list(tmp_path.iterdir()) == []
