"""Publish a data-minimized snapshot of the existing application health checks."""

import argparse
from datetime import UTC, datetime
from email.utils import formatdate
import json
import os
from pathlib import Path
import re
import subprocess
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


NODES = ('demo-01', 'arm-01')
VALID_FOR_SECONDS = 180
STORE_RESOURCE = 'https://storage.azure.com/'
STATUS_CONTAINER = 'factorlab-app-health'
WATCH_CONTAINER = 'factorlab-app-health-monitor'
SOURCE_DIR = Path('/run/factorlab-app-health-sources')
UNITS = {
    'binance': 'factorlab-demo-execute.service',
    'alpaca': 'factorlab-alpaca-paper.service',
    'tradfi': 'factorlab-demo-tradfi-observer.service',
}


def service_status(state):
    if not state or not state['available']:
        return 'UNKNOWN'
    return {
        'active': 'RUNNING',
        'inactive': 'STOPPED',
        'failed': 'FAILED',
        'activating': 'STARTING',
        'deactivating': 'STOPPING',
    }.get(state['active_state'], 'UNKNOWN')


def component(service, *, market='UNKNOWN', trading='UNKNOWN', reconciliation='UNKNOWN',
              risk='UNKNOWN', faults=(), major=()):
    return dict(service=service, market_freshness=market, trading_connection=trading,
                reconciliation=reconciliation, risk=risk,
                fault_codes=list(faults), major_fault_codes=list(major))


def unavailable(service, code):
    return component(service, faults=(code,), major=(code,))


def binance_protection_exit(state):
    from .binance_futures_trading.demo_cloud_runtime import CONFIG_ERROR

    # The same exit status is used for credential and configuration refusals.
    invocation = state.get('invocation_id')
    if state.get('exec_main_status') != CONFIG_ERROR or not invocation:
        return False
    result = subprocess.run(
        ['journalctl', '--no-pager', '--lines=1', '--output=cat',
         r'--grep="event"\s*:\s*"grid_start_refused"\s*,\s*"reason"\s*:\s*"SAFETY_BLOCKED"|^grid_start_refused: SAFETY_BLOCKED$',
         f'_SYSTEMD_UNIT={UNITS["binance"]}', f'_SYSTEMD_INVOCATION_ID={invocation}'],
        capture_output=True, text=True, timeout=4, check=False,
    )
    return result.returncode == 0 and bool(result.stdout.strip())


def binance_health(root, service, _now):
    from .binance_futures_trading.demo_cloud_runtime import (
        _has_global_execute_budget, evaluate_health,
    )

    sample, healthy = evaluate_health(root, unit=UNITS['binance'], allow_missing=True)
    if sample.get('snapshot_error'):
        return unavailable(service, 'HEARTBEAT_MISSING')
    halted = sample['status'] == 'HALTED' or sample.get('desired') == 'HALTED'
    if halted and (sample.get('systemd_process_matches') is True
                   or sample['systemd']['main_pid'] == sample['pid']):
        return unavailable(service, 'PROTECTION_STOP')
    if not sample['alive']:
        return unavailable(service, 'HEARTBEAT_NOT_CURRENT')

    faults = []
    major = []
    market = 'FRESH' if sample.get('operational_market_fresh', sample['market_fresh']) else 'STALE'
    if market == 'STALE':
        faults.append('MARKET_STALE')
        major.append('MARKET_STALE')

    reconciled = sample.get('operational_account_recovered', sample['account_recovered'])
    trading = 'REST_REACHABLE' if reconciled else 'UNKNOWN'
    reconciliation = 'RECONCILED' if reconciled else 'UNCONFIRMED'
    if not reconciled:
        faults.append('RECONCILIATION_UNCONFIRMED')
        major.append('RECONCILIATION_UNCONFIRMED')

    budget = sample.get('global_budget')
    risk = 'UNKNOWN'
    if budget is not None and sample['mode'] == 'EXECUTE':
        risk = 'BUDGET_PERMITTED' if _has_global_execute_budget(budget) else 'BUDGET_BLOCKED'
    if risk == 'BUDGET_BLOCKED':
        faults.append('RISK_BLOCKED')
        major.append('RISK_BLOCKED')
    if not healthy and not faults:
        faults.append('READINESS_BLOCKED')
        if not sample.get('operational_healthy', False):
            major.append('READINESS_BLOCKED')
    return component(service, market=market, trading=trading, reconciliation=reconciliation,
                     risk=risk, faults=faults, major=major)


def alpaca_health(root, service, now):
    from .alpaca.cloud_runtime import health

    try:
        sample = health(root, at=now)
    except FileNotFoundError:
        return unavailable(service, 'HEARTBEAT_MISSING')
    if not 0 <= sample['heartbeat_age_seconds'] <= 90:
        return unavailable(service, 'HEARTBEAT_NOT_CURRENT')

    faults = []
    major = []
    stream = sample['trade_stream']
    trading = {'CONNECTED': 'CONNECTED', 'RECONNECTING': 'DISCONNECTED',
               'STOPPED': 'DISCONNECTED', 'STARTING': 'CONNECTING'}.get(stream, 'UNKNOWN')
    if trading != 'CONNECTED':
        faults.append('TRADE_STREAM_UNAVAILABLE')
        major.append('TRADE_STREAM_UNAVAILABLE')
    reconciliation = 'RECONCILED' if sample['account_recovered'] else 'UNCONFIRMED'
    if reconciliation == 'UNCONFIRMED':
        faults.append('RECONCILIATION_UNCONFIRMED')
        major.append('RECONCILIATION_UNCONFIRMED')

    strategy = sample.get('strategy', {})
    execution = sample.get('execution', {})
    strategy_states = {'NOT_ENABLED', 'STARTING', 'RECOVERING', 'RUNNING', 'SWITCHING',
                       'PREPARATION_INCOMPLETE', 'PREVIOUS_TASK_RECONCILIATION_REQUIRED',
                       'WAITING_NEXT_WEEK', 'WEEK_COMPLETE', 'BLOCKED_INSTANCES'}
    execution_states = {'WAITING_E03_HANDOVER', 'RECOVERING', 'RECONCILING', 'IDLE',
                        'BLOCKED_INPUTS', 'COMPLETE', 'RUNNING', 'BLOCKED_INSTANCES',
                        'REDUCE', 'INCREASE', 'WAITING', 'BLOCKED', 'ABANDONED'}
    strategy_state = strategy.get('state')
    execution_state = execution.get('state')
    task_required = (
        execution_state == 'RECONCILING'
        or strategy_state == 'PREVIOUS_TASK_RECONCILIATION_REQUIRED'
        or any(instance.get('state') == 'PREVIOUS_TASK_RECONCILIATION_REQUIRED'
               for instance in strategy.get('instances', {}).values())
        or 'RECONCILE_REQUIRED' in execution.get('reasons', {}).values()
    )
    task_reconciliation = 'UNKNOWN'
    if task_required:
        task_reconciliation = 'RECONCILE_REQUIRED'
        faults.append('RECONCILE_REQUIRED')
        major.append('RECONCILE_REQUIRED')
    elif execution.get('enabled') is False:
        task_reconciliation = 'NOT_APPLICABLE'
    elif execution_state == 'COMPLETE':
        task_reconciliation = 'RECONCILED'

    schedule = sample.get('schedule', {}).get('market_open')
    market = 'UNKNOWN'
    if schedule is False:
        market = 'CLOSED'
    elif schedule is True:
        market = 'FRESH' if sample['market_available'] else 'STALE'
    if market == 'STALE':
        faults.append('MARKET_STALE')
        major.append('MARKET_STALE')
    if sample['market']['state'] != 'CONNECTED' and market != 'CLOSED':
        faults.append('MARKET_STREAM_UNAVAILABLE')
        major.append('MARKET_STREAM_UNAVAILABLE')
    if not sample['healthy'] and not faults:
        faults.append('READINESS_BLOCKED')
        if market != 'CLOSED' or sample['error'] is not None:
            major.append('READINESS_BLOCKED')
    published = component(service, market=market, trading=trading, reconciliation=reconciliation,
                          faults=faults, major=major)
    published.update(
        task_reconciliation=task_reconciliation,
        strategy_state=strategy_state if strategy_state in strategy_states else 'UNKNOWN',
        execution_state=execution_state if execution_state in execution_states else 'UNKNOWN',
    )
    return published


def tradfi_health(root, service, now):
    from .binance_futures_trading.tradfi_cloud import health

    sample = health(root, now)
    if sample.get('reason') == 'NO_HEARTBEAT':
        return unavailable(service, 'HEARTBEAT_MISSING')
    if not 0 <= sample['heartbeat_age_seconds'] <= 90:
        return unavailable(service, 'HEARTBEAT_NOT_CURRENT')
    # The observer's quote check can fail outside exchange hours. Publish the
    # original result and reserve a wake-up for a failed service or heartbeat.
    faults = () if sample['healthy'] else ('OBSERVATION_UNHEALTHY',)
    return component(service, market='FRESH' if sample['market_fresh'] else 'STALE',
                     trading='NOT_APPLICABLE', reconciliation='NOT_APPLICABLE',
                     risk='NOT_APPLICABLE', faults=faults)


def sample_node(node, role, root, now):
    from .binance_futures_trading.demo_cloud_runtime import systemd_unit_state

    checks = {'binance': binance_health, 'alpaca': alpaca_health, 'tradfi': tradfi_health}
    applications = {}
    for app, unit in UNITS.items():
        state = systemd_unit_state(unit)
        service = service_status(state)
        if role == 'STANDBY':
            if service == 'STOPPED' and state['load_state'] == 'masked':
                applications[app] = component(service, market='NOT_APPLICABLE', trading='NOT_APPLICABLE',
                                              reconciliation='NOT_APPLICABLE', risk='NOT_APPLICABLE')
            else:
                applications[app] = unavailable(service, 'STANDBY_STATE_UNEXPECTED')
            continue
        if service != 'RUNNING':
            reason = 'SERVICE_UNAVAILABLE'
            if app == 'binance' and service == 'FAILED':
                try:
                    if binance_protection_exit(state):
                        reason = 'PROTECTION_STOP'
                except (OSError, subprocess.TimeoutExpired):
                    # The failed unit still establishes an outage if its journal is unavailable.
                    pass
            applications[app] = unavailable(service, reason)
            continue
        try:
            applications[app] = checks[app](root, service, now)
        except (OSError, ValueError, KeyError, TypeError):
            # The producer can be absent or on a different runtime revision.
            # No raw snapshot or exception text crosses the publication boundary.
            applications[app] = unavailable(service, 'HEALTH_RECEIPT_UNREADABLE')

    return dict(schema_version=1, node=node, role=role,
                sampled_at_utc=now.isoformat(), valid_for_seconds=VALID_FOR_SECONDS,
                applications=applications)


class RejectRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


direct_https = build_opener(ProxyHandler({}), RejectRedirects()).open


def managed_identity_token(resource):
    endpoint = os.environ.get('IDENTITY_ENDPOINT')
    if endpoint:
        headers = {'X-IDENTITY-HEADER': os.environ['IDENTITY_HEADER']}
        version = '2019-08-01'
    else:
        endpoint = 'http://169.254.169.254/metadata/identity/oauth2/token'
        headers = {'Metadata': 'true'}
        version = '2018-02-01'
    query = urlencode({'api-version': version, 'resource': resource})
    request = Request(f'{endpoint}?{query}', headers=headers)
    with direct_https(request, timeout=4) as response:
        return json.load(response)['access_token']


class BlobStore:
    def __init__(self, account, container, token):
        if not re.fullmatch(r'[a-z0-9]{3,24}', account):
            raise ValueError('invalid Azure storage account name')
        if not re.fullmatch(r'[a-z0-9][a-z0-9-]{1,61}[a-z0-9]', container):
            raise ValueError('invalid Azure blob container name')
        self.base_url = f'https://{account}.blob.core.windows.net/{container}'
        self.token = token

    def get(self, name):
        try:
            with self._request(name, 'GET') as response:
                return json.load(response)
        except HTTPError as error:
            if error.code == 404 and error.headers.get('x-ms-error-code') == 'BlobNotFound':
                return None
            raise

    def get_versioned(self, name):
        try:
            with self._request(name, 'GET') as response:
                return json.load(response), response.headers['ETag']
        except HTTPError as error:
            if error.code == 404 and error.headers.get('x-ms-error-code') == 'BlobNotFound':
                return None, None
            raise

    def put(self, name, value):
        with self._request(name, 'PUT', value) as response:
            return response.status

    def put_versioned(self, name, value, etag):
        condition = {'If-None-Match': '*'} if etag is None else {'If-Match': etag}
        with self._request(name, 'PUT', value, condition=condition) as response:
            return response.headers['ETag']

    def _request(self, name, method, value=None, *, condition=None):
        headers = {'Authorization': f'Bearer {self.token}', 'x-ms-version': '2023-11-03',
                   'x-ms-date': formatdate(usegmt=True)}
        if condition is not None:
            headers.update(condition)
        body = None
        if method == 'PUT':
            headers.update({'Content-Type': 'application/json', 'x-ms-blob-type': 'BlockBlob',
                            'x-ms-blob-cache-control': 'no-cache'})
            body = json.dumps(value, allow_nan=False, separators=(',', ':')).encode()
        request = Request(f'{self.base_url}/{name}', data=body, headers=headers, method=method)
        return direct_https(request, timeout=5)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--node', required=True, choices=NODES)
    parser.add_argument('--role', required=True, choices=('PRIMARY', 'STANDBY'))
    parser.add_argument('--account', required=True)
    parser.add_argument('--container', default=STATUS_CONTAINER)
    args = parser.parse_args(argv)
    try:
        receipt = sample_node(args.node, args.role, SOURCE_DIR, datetime.now(UTC))
        blobs = BlobStore(args.account, args.container, managed_identity_token(STORE_RESOURCE))
        blobs.put(f'{args.node}.json', receipt)
    except (HTTPError, URLError, TimeoutError, ValueError) as error:
        reason = f'HTTP_{error.code}' if isinstance(error, HTTPError) else type(error).__name__
        print(json.dumps(dict(node=args.node, status='PUBLISH_FAILED', reason=reason)), flush=True)
        return 1
    print(json.dumps(dict(node=args.node, status='PUBLISHED', sampled_at_utc=receipt['sampled_at_utc'])),
          flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
