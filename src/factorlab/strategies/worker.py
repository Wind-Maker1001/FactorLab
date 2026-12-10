"""Private one-shot JSON stdin/stdout worker. Never started with account credentials."""
import ast
import contextlib
import importlib.metadata
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import time
from datetime import datetime, timezone

_ENTRY_MONOTONIC_NS = time.monotonic_ns()
_ENTRY_UTC = datetime.now(timezone.utc).isoformat()
try:
    import resource
except ModuleNotFoundError:
    resource = None
_ENTRY_USAGE = resource.getrusage(resource.RUSAGE_SELF) if resource is not None else None

if sys.platform == 'win32':
    import ctypes
    from ctypes import wintypes

    class _MemoryCounters(ctypes.Structure):
        _fields_ = [('cb', wintypes.DWORD), ('page_fault_count', wintypes.DWORD)] + [
            (name, ctypes.c_size_t) for name in (
                'peak_working_set', 'working_set', 'quota_peak_paged_pool', 'quota_paged_pool',
                'quota_peak_nonpaged_pool', 'quota_nonpaged_pool', 'pagefile', 'peak_pagefile',
                'private_usage',
            )
        ]

    _kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    _kernel.GetCurrentProcess.restype = wintypes.HANDLE
    _memory_api = ctypes.WinDLL('psapi', use_last_error=True).GetProcessMemoryInfo
    _memory_api.argtypes = (wintypes.HANDLE, ctypes.POINTER(_MemoryCounters), wintypes.DWORD)
    _memory_api.restype = wintypes.BOOL
    _process_handle = _kernel.GetCurrentProcess()
    _memory_api_address = ctypes.cast(_memory_api, ctypes.c_void_p).value

_MEMORY_CALL_ACTIVE = False


# Open only this process's fixed read-only accounting file before installing the guard.
_SMAPS = open('/proc/self/smaps_rollup', encoding='ascii') if sys.platform.startswith('linux') else None


def _linux_resident_memory(stream):
    stream.seek(0)
    fields = {parts[0][:-1]: int(parts[1]) * 1024
              for line in stream for parts in [line.split()] if parts[0].endswith(':')}
    # Private hugetlb pages are excluded, matching Private_Clean + Private_Dirty USS.
    return dict(rss_bytes=fields['Rss'], pss_bytes=fields['Pss'],
                uss_bytes=fields['Private_Clean'] + fields['Private_Dirty'])


def _process_memory():
    global _MEMORY_CALL_ACTIVE
    if sys.platform == 'win32':
        counters = _MemoryCounters()
        counters.cb = ctypes.sizeof(counters)
        _MEMORY_CALL_ACTIVE = True
        try:
            measured = _memory_api(_process_handle, ctypes.byref(counters), counters.cb)
        finally:
            _MEMORY_CALL_ACTIVE = False
        if not measured:
            raise ctypes.WinError(ctypes.get_last_error())
        return dict(working_set_bytes=counters.working_set,
                    peak_working_set_bytes=counters.peak_working_set,
                    private_committed_bytes=counters.private_usage,
                    peak_pagefile_bytes=counters.peak_pagefile)
    if resource is not None:
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        memory = dict(peak_rss_bytes=peak if sys.platform == 'darwin' else peak * 1024)
        if _SMAPS is not None:
            memory.update(_linux_resident_memory(_SMAPS))
        return memory
    return None


class _ResourceReceipt:
    def __init__(self):
        self.stages = []
        self.failure = None

    def record_failure(self, error):
        frames = []
        trace = error.__traceback__
        while trace is not None:
            code = trace.tb_frame.f_code
            frames.append(dict(file=code.co_filename, line=trace.tb_lineno, function=code.co_name))
            trace = trace.tb_next
        self.failure = dict(type=type(error).__name__, message=str(error), frames=frames)
        if hasattr(error, 'audit_denial'):
            self.failure['audit_denial'] = error.audit_denial

    @contextlib.contextmanager
    def stage(self, name):
        start_ns = time.monotonic_ns()
        start_utc = datetime.now(timezone.utc).isoformat()
        start_usage = resource.getrusage(resource.RUSAGE_SELF) if resource is not None else None
        start_memory = _process_memory()
        try:
            yield
        finally:
            end_ns = time.monotonic_ns()
            end_usage = resource.getrusage(resource.RUSAGE_SELF) if resource is not None else None
            self.stages.append(dict(
                name=name, start_utc=start_utc,
                end_utc=datetime.now(timezone.utc).isoformat(),
                start_monotonic_ns=start_ns, end_monotonic_ns=end_ns,
                duration_ns=end_ns - start_ns,
                process_memory_before=start_memory,
                process_memory_after=_process_memory(),
                process_high_water_rss_before=start_usage.ru_maxrss if start_usage is not None else None,
                process_high_water_rss_after=end_usage.ru_maxrss if end_usage is not None else None,
                cpu_user_seconds=(end_usage.ru_utime - start_usage.ru_utime)
                if end_usage is not None else None,
                cpu_system_seconds=(end_usage.ru_stime - start_usage.ru_stime)
                if end_usage is not None else None,
            ))

    def payload(self):
        usage = resource.getrusage(resource.RUSAGE_SELF) if resource is not None else None
        return dict(
            schema_version=1,
            failure=self.failure,
            entry=dict(label='python_worker_after_stdlib_imports', timestamp_utc=_ENTRY_UTC,
                       monotonic_ns=_ENTRY_MONOTONIC_NS,
                       cpu_user_seconds=_ENTRY_USAGE.ru_utime if _ENTRY_USAGE is not None else None,
                       cpu_system_seconds=_ENTRY_USAGE.ru_stime if _ENTRY_USAGE is not None else None),
            stages=self.stages,
            resources=dict(
                scope='child_process_self_since_process_start',
                cpu_total_seconds=time.process_time(),
                resource_available=usage is not None,
                cpu_user_seconds=usage.ru_utime if usage is not None else None,
                cpu_system_seconds=usage.ru_stime if usage is not None else None,
                minor_faults=usage.ru_minflt if usage is not None else None,
                major_faults=usage.ru_majflt if usage is not None else None,
                max_rss=usage.ru_maxrss if usage is not None else None,
                max_rss_unit=('bytes' if sys.platform == 'darwin' else 'KiB'
                              if sys.platform.startswith(('linux', 'freebsd')) else 'platform_native')
                if usage is not None else None,
            ),
        )


def _write_response(response, dumps, receipt, *, newline=False):
    # This stage measures payload serialization, not the self-containing envelope.
    with receipt.stage('response_payload_serialization'):
        encoded = dumps(response)
        if len(encoded) > _MAX_MESSAGE_BYTES:
            response = dict(error='ValueError: strategy response exceeds size limit')
            encoded = dumps(response)
    telemetry = dumps(dict(telemetry=receipt.payload()))
    # storage.dumps encodes dictionaries as {"map": [[key, value], ...]}.
    # Splice the independent map entries without encoding the payload again.
    encoded = encoded[:-2] + ',' + telemetry[len('{"map":['):]
    if len(encoded) > _MAX_MESSAGE_BYTES:
        error = dumps(dict(error='ValueError: strategy response exceeds size limit'))
        encoded = error[:-2] + ',' + telemetry[len('{"map":['):]
    if newline:
        sys.stdout.write(encoded + '\n')
        sys.stdout.flush()
    else:
        sys.stdout.write(encoded)


_MAX_MESSAGE_BYTES = 4 * 1024 * 1024
_NUMERIC_TRIGGER_PREFIXES = (
    'numpy',
    'pandas',
    'pyarrow',
    'factorlab.strategies.v69',
    'factorlab.strategies.v179_v182_runtime',
    'factorlab.research.',
    'factorlab.factors.',
    'factorlab.strategies.dual_ma',
    'factorlab.strategies.adaptive_grid_v2',
    'factorlab.strategies.grid_restore',
    'factorlab.strategies.signal_runtime',
    'factorlab.experiments',
    'factorlab.integrations.alpaca',
    'factorlab.cross_market.calendar',
)
_NUMERIC_SYMBOL_NAMES = frozenset({'DualMAAdapter', 'DualMAStrategy'})


def _needs_numeric_preimport(
    package: Path, manifest: dict, *,
    dependencies=frozenset({'numpy', 'pandas', 'pyarrow'}),
    prefixes=_NUMERIC_TRIGGER_PREFIXES, symbols=_NUMERIC_SYMBOL_NAMES,
) -> bool:
    for req in manifest.get('dependencies', ()):
        name = req.split('==', 1)[0].strip().lower()
        if name in dependencies:
            return True
    if manifest.get('class') in symbols:
        return True
    for py_file in sorted(package.rglob('*.py')):
        try:
            tree = ast.parse(py_file.read_text(encoding='utf-8-sig'))
        except (OSError, SyntaxError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith(prefixes):
                        return True
            elif isinstance(node, ast.ImportFrom):
                if node.module and node.module.startswith(prefixes):
                    return True
                for alias in node.names:
                    if alias.name in symbols:
                        return True
    return False


def _warm_timezones(manifest: dict, *, pandas_module=None):
    from zoneinfo import ZoneInfo

    tz_names = ['UTC', 'America/New_York']
    calendar_tz = manifest.get('calendar_timezone')
    if isinstance(calendar_tz, str) and calendar_tz and calendar_tz not in tz_names:
        tz_names.append(calendar_tz)
    for tz_name in tz_names:
        try:
            ZoneInfo(tz_name)
        except Exception:
            pass
    if pandas_module is not None:
        for tz_name in tz_names:
            if tz_name == 'UTC':
                continue
            try:
                pandas_module.Timestamp(2000, 1, 1).tz_localize(tz_name)
            except Exception:
                pass


def _install_guard(allowed):
    def deny(message, event, resource):
        error = PermissionError(message)
        error.audit_denial = dict(
            event=event, resource=resource, pid=os.getpid(), cwd=os.getcwd(),
            argv=list(sys.argv), allowed_roots=[str(root) for root in allowed],
        )
        raise error

    def guard(event, args):
        # Python 3.14 audits native calls, including this worker's memory query.
        if (event == 'ctypes.call_function' and _MEMORY_CALL_ACTIVE
                and args[0] == _memory_api_address):
            return
        if event == 'open':
            path, mode, flags = args
            if isinstance(path, int):
                deny('strategy file descriptor access denied', event, str(path))
            resolved = Path(os.fsdecode(path)).resolve()
            if (not any(resolved.is_relative_to(root) for root in allowed)
                    or (isinstance(mode, str) and any(c in mode for c in 'wax+'))
                    or flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC)):
                deny('strategy filesystem access denied', event, str(resolved))
        if (event.startswith(('socket.', 'subprocess.', 'ctypes.', 'winreg.'))
                or event in {'os.system', 'os.exec', 'os.posix_spawn', 'os.spawn', 'os.fork',
                             'os.remove', 'os.rename', 'os.mkdir', 'os.rmdir', 'os.putenv'}):
            deny('strategy external IO denied', event, repr(args))

    sys.addaudithook(guard)


def _check_dependencies(manifest):
    for requirement in manifest.get('dependencies', ()):
        name, version = requirement.split('==')
        if importlib.metadata.version(name) != version:
            raise ValueError('strategy dependency mismatch')


def _prepare_runtime(source_root: Path, package: Path, manifest: dict):
    # Lightweight and frozen-model packages use audited imports directly.
    lightweight = 'model' in manifest or manifest.get('runtime_profile') == 'lightweight'
    if not lightweight:
        import factorlab.strategies.adapters  # noqa: F401
        if _needs_numeric_preimport(package, manifest):
            try:
                import numpy  # noqa: F401
                import pandas as pd
                if _needs_numeric_preimport(
                    package, manifest, dependencies=frozenset({'scipy'}),
                    prefixes=('scipy', 'factorlab.research.', 'factorlab.experiments.'),
                    symbols=(),
                ):
                    import scipy.optimize  # noqa: F401
                _warm_timezones(manifest, pandas_module=pd)
            except ModuleNotFoundError:
                _warm_timezones(manifest, pandas_module=None)
        else:
            _warm_timezones(manifest, pandas_module=None)
    else:
        _warm_timezones(manifest, pandas_module=None)
    _check_dependencies(manifest)
    allowed = (package, source_root, Path(sys.base_prefix).resolve(), Path(sys.prefix).resolve())
    _install_guard(allowed)


def _load_strategy_module(package: Path, manifest: dict):
    entry = package / manifest['file']
    # A package entrypoint supports ordinary relative imports.
    module_spec = importlib.util.spec_from_file_location(
        'factorlab_selected_strategy',
        entry,
        submodule_search_locations=[str(entry.parent)] if manifest.get('package') else None,
    )
    module = importlib.util.module_from_spec(module_spec)
    sys.modules[module_spec.name] = module
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        module_spec.loader.exec_module(module)
    return module


def _execute_request(
    module, package: Path, manifest: dict, request: dict, *,
    protocol_types, validate_event, strategy_event, LinearModel,
):
    Decision, StrategySpec, DecisionV2, StrategySpecV2, decision_payload, spec_payload, json_value = protocol_types
    parameters = manifest['parameters']
    if 'model' in manifest:
        declaration = manifest['model']
        model = LinearModel.read(declaration, (package / declaration['file']).read_bytes())
        if request['operation'] == 'decide':
            model.require_event_time(request['event']['event_time'])
        parameters = dict(parameters, model=model)
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        strategy = getattr(module, manifest['class'])(**parameters)
        spec = strategy.describe()
        if not isinstance(spec, (StrategySpec, StrategySpecV2)):
            raise ValueError('describe must return a versioned StrategySpec')
        if request['operation'] == 'describe':
            value = spec_payload(spec)
        elif request['operation'] == 'migrate':
            if not isinstance(spec, StrategySpecV2):
                raise ValueError('migration requires V2')
            value = strategy.migrate_state(request['state'], request['event']['from_version'])
            if not isinstance(value, dict):
                raise ValueError('migrated state must be a JSON object')
            value = json_value(value)
        elif request['operation'] == 'decide':
            v2 = isinstance(spec, StrategySpecV2)
            if v2:
                validate_event(request['event'], spec)
            event = strategy_event(request['event'], spec) if v2 else request['event']
            decision = strategy.decide(event, request['state'])
            if not isinstance(decision, DecisionV2 if v2 else Decision):
                raise ValueError('decide must return a matching versioned Decision')
            value = decision_payload(decision.validate(spec, None if v2 else request['event']['symbol']))
        else:
            raise ValueError('unknown strategy operation')
    return dict(value=value)


def _run_persistent(
    source_root: Path, package: Path, initial_receipt: _ResourceReceipt, *,
    decode, dumps, MAX_REQUEST_BYTES, protocol_types, validate_event, strategy_event, LinearModel, observe,
):
    """Research-only persistent NDJSON loop; one isolated process per pinned package."""
    pinned_manifest = None
    module = None
    first = True
    while True:
        raw_line = sys.stdin.buffer.readline(MAX_REQUEST_BYTES + 2)
        if not raw_line:
            return
        receipt = initial_receipt if first else _ResourceReceipt()
        first = False
        try:
            with receipt.stage('request_decode'):
                if len(raw_line) > MAX_REQUEST_BYTES + 1 or not raw_line.endswith(b'\n'):
                    raise ValueError('strategy request exceeds size limit')
                request = decode(json.loads(raw_line))
                manifest = request['manifest']
            if pinned_manifest is None:
                with receipt.stage('prepare_runtime_dependencies'):
                    _prepare_runtime(source_root, package, manifest)
                with receipt.stage('package_module_load'):
                    module = _load_strategy_module(package, manifest)
                pinned_manifest = manifest
            elif manifest != pinned_manifest:
                raise ValueError('persistent worker manifest mismatch')
            with observe(receipt), receipt.stage('execute_decision'):
                response = _execute_request(
                    module, package, manifest, request,
                    protocol_types=protocol_types,
                    validate_event=validate_event,
                    strategy_event=strategy_event,
                    LinearModel=LinearModel,
                )
        except Exception as error:
            receipt.record_failure(error)
            response = dict(error=type(error).__name__ + ': ' + str(error))
            _write_response(response, dumps, receipt, newline=True)
            if pinned_manifest is None or len(raw_line) > MAX_REQUEST_BYTES + 1 or not raw_line.endswith(b'\n'):
                return
            continue
        _write_response(response, dumps, receipt, newline=True)


def main():
    receipt = _ResourceReceipt()
    source_root, package = (Path(p).resolve() for p in sys.argv[1:3])
    persistent = '--persistent' in sys.argv[3:]
    sys.path.insert(0, str(source_root))
    with receipt.stage('framework_imports'):
        from factorlab.trading.storage import decode, dumps
        from factorlab.strategies.protocol import (
            Decision, StrategySpec, DecisionV2, StrategySpecV2,
            decision_payload, spec_payload, json_value, MAX_REQUEST_BYTES,
        )
        from factorlab.strategies.events import strategy_event, validate_event
        from factorlab.strategies.model import LinearModel
        from factorlab.strategies.resource_measurement import observe
    protocol_types = (
        Decision, StrategySpec, DecisionV2, StrategySpecV2,
        decision_payload, spec_payload, json_value,
    )
    if persistent:
        _run_persistent(
            source_root, package, receipt,
            decode=decode, dumps=dumps, MAX_REQUEST_BYTES=MAX_REQUEST_BYTES,
            protocol_types=protocol_types, validate_event=validate_event,
            strategy_event=strategy_event, LinearModel=LinearModel, observe=observe,
        )
        return

    try:
        with receipt.stage('request_decode'):
            raw_request = sys.stdin.buffer.read(MAX_REQUEST_BYTES + 1)
            if len(raw_request) > MAX_REQUEST_BYTES:
                raise ValueError('strategy request exceeds size limit')
            request = decode(json.loads(raw_request))
            manifest = request['manifest']
        with receipt.stage('prepare_runtime_dependencies'):
            _prepare_runtime(source_root, package, manifest)
    except Exception as error:
        receipt.record_failure(error)
        _write_response(dict(error=type(error).__name__ + ': ' + str(error)), dumps, receipt)
        return
    try:
        with receipt.stage('package_module_load'):
            module = _load_strategy_module(package, manifest)
        with observe(receipt), receipt.stage('execute_decision'):
            response = _execute_request(
                module, package, manifest, request,
                protocol_types=protocol_types,
                validate_event=validate_event,
                strategy_event=strategy_event,
                LinearModel=LinearModel,
            )
    except Exception as error:
        receipt.record_failure(error)
        response = dict(error=type(error).__name__ + ': ' + str(error))
    _write_response(response, dumps, receipt)


if __name__ == '__main__':
    main()
