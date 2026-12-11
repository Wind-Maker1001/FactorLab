"""Demo journal writer for retained incremental account snapshots."""
from dataclasses import fields

from factorlab.trading import contracts
from factorlab.trading.paper import PaperState
from factorlab.trading.storage import PaperStore, dumps


class DemoPaperStore(PaperStore):
    def save(self, state):
        if self.db.execute("SELECT type FROM sqlite_master WHERE name='snapshot'").fetchone()[0] != 'view':
            return super().save(state)
        if self.max_orders is not None and len(state.orders) > self.max_orders:
            raise ValueError('paper order storage budget exhausted')
        core = PaperState(**{f.name: getattr(state, f.name) for f in fields(PaperState)})
        core.orders, core.confirmations = {}, {}
        payload = self._dumps_paper_state(core)
        encoded_size = len(payload.encode('utf-8'))
        for kind, values in (('orders', state.orders), ('confirmations', state.confirmations)):
            previous = {key: (ordinal, text) for key, ordinal, text in self.db.execute(
                'SELECT identity,ordinal,payload FROM snapshot_records WHERE kind=?', (kind,))}
            self.db.executemany('DELETE FROM snapshot_records WHERE kind=? AND identity=?',
                ((kind, key) for key in previous.keys() - values.keys()))
            changes = []
            for ordinal, (key, value) in enumerate(values.items()):
                text = dumps([key, value])
                encoded_size += len(text.encode('utf-8'))
                if previous.get(key) != (ordinal, text):
                    changes.append((kind, key, ordinal, text))
            self.db.executemany('INSERT INTO snapshot_records VALUES(?,?,?,?) ON CONFLICT(kind,identity) DO UPDATE SET ordinal=excluded.ordinal,payload=excluded.payload', changes)
        if not self.continuous_capacity and encoded_size > 32 * 1024 * 1024:
            raise ValueError('paper snapshot storage budget exhausted')
        self.db.execute('INSERT INTO snapshot_core VALUES(1,?,?,1) ON CONFLICT(id) DO UPDATE SET version=excluded.version,payload=excluded.payload,revision=revision+1',
            (contracts.CONTRACT_VERSION, payload))
        self._cached_payload = self._cached_state = None
