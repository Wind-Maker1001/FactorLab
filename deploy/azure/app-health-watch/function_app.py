"""Managed-identity timer entry point for the FactorLab health watcher."""

import json
import logging
import os
from functools import cache

import azure.functions as func

from factorlab.integrations.app_health import (
    BlobStore, STATUS_CONTAINER, STORE_RESOURCE, WATCH_CONTAINER, direct_https, managed_identity_token,
)
from factorlab.integrations.app_health_watch import DEFAULT_EXPECTED_ROLES, watch_once
from factorlab.integrations.binance_futures_trading.demo_cloud_monitor import (
    AlertDeliveryConfig, post_webhook,
)


app = func.FunctionApp()


@app.timer_trigger(schedule='0 * * * * *', arg_name='timer', use_monitor=True)
def check_application_health(timer: func.TimerRequest):
    account = os.environ['FACTORLAB_HEALTH_ACCOUNT']
    state_account = os.environ.get('FACTORLAB_WATCH_ACCOUNT', account)
    configured_roles = os.environ.get('FACTORLAB_HEALTH_EXPECTED_ROLES')
    expected_roles = DEFAULT_EXPECTED_ROLES if configured_roles is None else json.loads(configured_roles)
    storage_token = managed_identity_token(STORE_RESOURCE)
    status = BlobStore(account, os.environ.get('FACTORLAB_HEALTH_CONTAINER', STATUS_CONTAINER), storage_token)
    state = BlobStore(state_account, os.environ.get('FACTORLAB_WATCH_CONTAINER', WATCH_CONTAINER), storage_token)

    @cache
    def mail_config():
        audience = os.environ['FACTORLAB_MAIL_AUDIENCE']
        return AlertDeliveryConfig(
            webhook_url=os.environ['FACTORLAB_MAIL_WEBHOOK_URL'],
            bearer_token=managed_identity_token(audience),
            timeout_seconds=15,
        )

    def deliver(event):
        outcome = post_webhook(event, mail_config(), open_url=direct_https)
        return outcome['delivered']

    for result in watch_once(status, state, deliver, expected_roles=expected_roles):
        logging.info('FactorLab health event %s %s %s %s acknowledged=%s', result['event_id'],
                     result['node'], result['channel'], result['kind'], result['delivered'])
