"""Index committed terminal observations without retaining strategy history in memory."""
import json

from factorlab.trading.contracts import TERMINAL
from factorlab.trading.realtime import PersistenceConflict
from factorlab.trading.storage import decode, dumps
from .deployment_receipts import decode_receipt


def terminal_confirmation(event):
    if event['data_type'] != 'order_event':
        return None
    symbol, = event['symbols']
    report = event['symbols'][symbol]['observations']['order_event']['payload']
    if report['status'] not in TERMINAL:
        return None
    return symbol, {key: value for key, value in report.items()
                    if key not in {'source', 'event_id'}}


class ConfirmationReplayIndex:
    def __init__(self, store):
        self.store = store
        store.db.execute('CREATE TABLE IF NOT EXISTS demo_terminal_confirmations ('
            'instance_id TEXT NOT NULL, package_id TEXT NOT NULL, client_id TEXT NOT NULL, '
            'payload TEXT NOT NULL, event_id TEXT NOT NULL, input_identity TEXT NOT NULL, '
            'PRIMARY KEY(instance_id,package_id,client_id))')
        store.db.execute('CREATE TABLE IF NOT EXISTS demo_confirmation_cursors ('
            'instance_id TEXT NOT NULL, package_id TEXT NOT NULL, cursor INTEGER NOT NULL, '
            'PRIMARY KEY(instance_id,package_id))')

    def replay_of(self, view, package_id, event):
        confirmation = terminal_confirmation(event)
        if confirmation is None:
            return None
        key = view.instance_id, package_id
        with self.store.transaction():
            saved = self.store.db.execute('SELECT cursor FROM demo_confirmation_cursors '
                'WHERE instance_id=? AND package_id=?', key).fetchone()
            cursor = saved[0] if saved else 0
            for position, raw in view.db.execute('SELECT rowid,result FROM instance_decisions '
                    'WHERE instance_id=? AND version=? AND rowid>? ORDER BY rowid', (*key, cursor)):
                receipt = decode_receipt(view.db, raw)
                prior = terminal_confirmation(receipt['event'])
                if prior is not None:
                    symbol, report = prior
                    self.store.db.execute('INSERT INTO demo_terminal_confirmations VALUES(?,?,?,?,?,?) '
                        'ON CONFLICT(instance_id,package_id,client_id) DO UPDATE SET '
                        'payload=excluded.payload,event_id=excluded.event_id,input_identity=excluded.input_identity',
                        (*key, report['client_order_id'], dumps((symbol, report)),
                         receipt['event_id'], receipt['input_identity']))
                cursor = position
            self.store.db.execute('INSERT INTO demo_confirmation_cursors VALUES(?,?,?) '
                'ON CONFLICT(instance_id,package_id) DO UPDATE SET cursor=excluded.cursor', (*key, cursor))
        row = self.store.db.execute('SELECT payload,event_id,input_identity FROM demo_terminal_confirmations '
            'WHERE instance_id=? AND package_id=? AND client_id=?',
            (*key, confirmation[1]['client_order_id'])).fetchone()
        if row is None:
            return None
        if row[0] != dumps(confirmation):
            raise PersistenceConflict('terminal order confirmation changed')
        return view.decision(package_id, row[1], row[2])
