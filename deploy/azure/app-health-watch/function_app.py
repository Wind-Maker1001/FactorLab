"""Managed-identity timer entry point for the FactorLab health watcher."""

import json
import logging
import os
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter
from uuid import UUID

import azure.functions as func

from factorlab.integrations.app_health import (
    BlobStore, STATUS_CONTAINER, STORE_RESOURCE, WATCH_CONTAINER, managed_identity_token,
)
from factorlab.integrations.app_health_watch import DEFAULT_EXPECTED_ROLES, watch_once
from factorlab.integrations.app_health_email import EmailDelivery


from diagnostic import probes_verified, run_storage_probes, token_identity


app = func.FunctionApp()
diagnostic_logger = logging.getLogger('FactorLab.Diagnostic')


class DiagnosticOutbox:
    """Keep diagnostic transitions in memory, never in the production outbox."""

    def __init__(self):
        self.state = None
        self.revision = 0

    def get_versioned(self, name):
        return self.state, self.revision

    def put_versioned(self, name, value, etag):
        self.state = value
        self.revision += 1
        return self.revision


@app.route(route='watcher-diagnostic/{test_id}', methods=['POST'],
           auth_level=func.AuthLevel.ANONYMOUS)
def watcher_diagnostic(req: func.HttpRequest, context: func.Context):
    """Run one isolated watcher evaluation with notification delivery disabled."""
    try:
        test_id = str(UUID(req.route_params['test_id']))
    except ValueError:
        return func.HttpResponse('test_id must be a UUID', status_code=400)
    start = datetime.now(UTC)
    clock = perf_counter()
    identity = json.loads((Path(__file__).parent / 'deployment-identity.json').read_text())
    receipt = dict(test_id=test_id, invocation_id=context.invocation_id,
                   function_name=context.function_name, trigger_type='httpTrigger',
                   timestamp_utc=start.isoformat(), start_time=start.isoformat(),
                   host_instance_id=os.environ.get('WEBSITE_INSTANCE_ID'),
                   package_content_identity=identity,
                   authenticated_principal_id=req.headers['X-MS-CLIENT-PRINCIPAL-ID'],
                   notification_delivery_enabled=False, production_outbox_modified=False)
    diagnostic_logger.warning('watcher_diagnostic_start %s', json.dumps(receipt))
    account = os.environ['FACTORLAB_HEALTH_ACCOUNT']
    try:
        token = managed_identity_token(STORE_RESOURCE)
        claims = token_identity(token)
        receipt['managed_identity_claims'] = claims
        receipt['managed_identity_verified'] = (
            claims['oid'] == os.environ['FACTORLAB_WATCH_PRINCIPAL_ID']
            and claims['aud'].rstrip('/') == STORE_RESOURCE.rstrip('/'))
        receipt['storage_probes'] = run_storage_probes(account, token, test_id)
        status = BlobStore(account, STATUS_CONTAINER, token)
        state = DiagnosticOutbox()
        outcomes = watch_once(status, state, lambda event: False)
        verified = receipt['managed_identity_verified'] and probes_verified(receipt['storage_probes'])
        receipt.update(execution_status='SUCCEEDED' if verified else 'FAILED',
                       diagnostic_events=len(outcomes))
    except Exception as error:
        diagnostic_logger.exception('watcher_diagnostic_failed invocation_id=%s', context.invocation_id)
        receipt.update(execution_status='FAILED', exception_type=type(error).__name__)
    receipt.update(end_time=datetime.now(UTC).isoformat(),
                   elapsed_ms=(perf_counter() - clock) * 1000)
    diagnostic_logger.warning('watcher_diagnostic_complete %s', json.dumps(receipt))
    if 'storage_probes' in receipt:
        store = BlobStore(account, WATCH_CONTAINER, token)
        store.put_versioned(f'diagnostic-{test_id}.json', receipt, None)
    return func.HttpResponse(json.dumps(receipt), mimetype='application/json',
                             status_code=200 if receipt['execution_status'] == 'SUCCEEDED' else 500)


@app.route(route='email-acceptance/{test_id}/{stage}', methods=['POST'],
           auth_level=func.AuthLevel.ANONYMOUS)
def email_acceptance(req: func.HttpRequest, context: func.Context):
    """Exercise a configured fixture only, behind the existing enforced Entra gate."""
    from email_acceptance import run_acceptance

    configured = os.environ.get('FACTORLAB_EMAIL_ACCEPTANCE_ID')
    if configured is None or req.route_params['test_id'] != configured:
        return func.HttpResponse(status_code=404)
    stage = req.route_params['stage']
    if stage not in ('fault', 'healthy'):
        return func.HttpResponse(status_code=400)
    now = datetime.now(UTC)
    store = BlobStore(os.environ.get('FACTORLAB_WATCH_ACCOUNT', os.environ['FACTORLAB_HEALTH_ACCOUNT']),
                      os.environ.get('FACTORLAB_WATCH_CONTAINER', WATCH_CONTAINER),
                      managed_identity_token(STORE_RESOURCE))
    result = run_acceptance(store, configured, stage, now,
                            os.environ['FACTORLAB_ACS_ENDPOINT'],
                            os.environ['FACTORLAB_ACS_SENDER'],
                            os.environ['FACTORLAB_ACS_RECIPIENT'])
    result.update(invocation_id=context.invocation_id, timestamp_utc=now.isoformat())
    store.put_versioned(f'email-acceptance/{configured}/invocations/{context.invocation_id}.json',
                        result, None)
    logging.warning('FactorLab email acceptance %s', json.dumps(result))
    return func.HttpResponse(json.dumps(result), mimetype='application/json')


@app.timer_trigger(schedule='0 * * * * *', arg_name='timer', use_monitor=True)
def check_application_health(timer: func.TimerRequest):
    account = os.environ['FACTORLAB_HEALTH_ACCOUNT']
    state_account = os.environ.get('FACTORLAB_WATCH_ACCOUNT', account)
    configured_roles = os.environ.get('FACTORLAB_HEALTH_EXPECTED_ROLES')
    expected_roles = DEFAULT_EXPECTED_ROLES if configured_roles is None else json.loads(configured_roles)
    storage_token = managed_identity_token(STORE_RESOURCE)
    status = BlobStore(account, os.environ.get('FACTORLAB_HEALTH_CONTAINER', STATUS_CONTAINER), storage_token)
    state = BlobStore(state_account, os.environ.get('FACTORLAB_WATCH_CONTAINER', WATCH_CONTAINER), storage_token)

    deliver = EmailDelivery(state, os.environ['FACTORLAB_ACS_ENDPOINT'],
                            os.environ['FACTORLAB_ACS_SENDER'],
                            os.environ['FACTORLAB_ACS_RECIPIENT'])
    for result in watch_once(status, state, deliver, expected_roles=expected_roles,
                             retain_pending=True):
        logging.info('FactorLab health event %s %s %s %s acknowledged=%s', result['event_id'],
                     result['node'], result['channel'], result['kind'], result['delivered'])
